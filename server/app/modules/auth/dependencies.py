"""身份认证守卫与统一策略执行点（PEP）。

调用方通过 Casdoor 签发的 `Authorization: Bearer <access token>` 或管理台服务端
会话 Cookie 表明身份。认证只解析身份；角色、权限与设备范围从项目 SQLite 读取，
所有授权判定统一发送给 OPA，默认拒绝。

- `caller`：要求已认证并加载项目主体事实，不单独做权限判定。
- `require_global`：全局资源端点 PEP 守卫。
- `require_fleet`：全队设备资源端点 PEP 守卫。
- `require_device`：单台设备资源端点 PEP 守卫，从路径参数读取 `device_id`。
- `device_query_filter`：带 `device_id` 过滤参数的端点 PEP 守卫。
- `optional_caller`：带凭据时解析，无凭据时匿名。
- `require_trusted_online_device`：设备面写路径要求设备存在、已信任且在线。
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Query, Request
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute
from fastapi.security import OAuth2
from sqlalchemy.orm import Session
from starlette.routing import BaseRoute

from app.contracts import Authentication, AuthMethod, Caller, DeviceRecord, SubjectType
from app.core.config import settings
from app.core.connections import manager
from app.core.problems import (
    AUTH_UNAVAILABLE,
    DEVICE_NOT_FOUND,
    DEVICE_OFFLINE,
    INSUFFICIENT_SCOPE,
    INVALID_TOKEN,
    UNAUTHENTICATED,
    UNTRUSTED_DEVICE,
    ApiProblemError,
)
from app.core.tokens import credential_hash, extract_bearer
from app.db.deps import get_db
from app.modules.auth import access, crud, oidc
from app.modules.auth.authorizer import AuthorizationUnavailableError, get_opa_client
from app.modules.auth.crud import SessionInfo
from app.modules.auth.permissions import (
    Permission,
    get_definition,
    parse_permission,
)
from app.modules.device import crud as devices_crud

_ISSUER = settings.oidc_issuer.rstrip("/")
_OAUTH_SCOPES: dict[str, str] = {
    "openid": "OpenID Connect 身份认证",
    "profile": "基础资料",
}

#: OpenAPI 安全方案：身份服务签发的 OAuth 2.0 access token（Bearer）。
#: OAuth scope 只表达标准 OIDC 客户端范围；业务权限由项目角色与 OPA 决定。
oauth2_scheme = OAuth2(
    flows={
        "clientCredentials": {
            "tokenUrl": f"{_ISSUER}/api/login/oauth/access_token",
            "scopes": _OAUTH_SCOPES,
        },
        "authorizationCode": {
            "authorizationUrl": f"{_ISSUER}/login/oauth/authorize",
            "tokenUrl": f"{_ISSUER}/api/login/oauth/access_token",
            "refreshUrl": f"{_ISSUER}/api/login/oauth/refresh_token",
            "scopes": _OAUTH_SCOPES,
        },
    },
    scheme_name="ntu-shower-auth",
    description=(
        "身份服务签发的 OAuth 2.0 access token。请求令牌时以 RFC 8707 resource 参数指定 "
        "`PUBLIC_BASE_URL` 作为 API 受众；业务权限来自项目成员角色与设备范围，不放在 scope 中。"
    ),
    auto_error=False,
)


#: ASGI scope 中的统一认证结果键；认证层只写一次，审计与调用方构造读取同一对象。
AUTHENTICATION_SCOPE_KEY = "authentication"


def set_authentication(request: Request, authentication: Authentication) -> None:
    """把本次请求的认证结果写入 ASGI scope，供审计中间件与后续依赖读取。"""
    request.scope[AUTHENTICATION_SCOPE_KEY] = authentication


def _session_authentication(
    info: SessionInfo | None,
    credential_digest: str,
) -> Authentication:
    if info is None:
        return Authentication(
            auth_method=AuthMethod.SESSION,
            credential_hash=credential_digest,
        )
    return Authentication(
        auth_method=AuthMethod.SESSION,
        credential_hash=credential_digest,
        subject_type=SubjectType.USER,
        subject_id=info.subject,
        username=info.username,
        name=info.name or info.username,
        client_id=info.client_id,
    )


def current_session(request: Request, session: Session = Depends(get_db)) -> SessionInfo | None:
    """解析管理台服务端会话；无 Cookie 返回 None，无效或过期会话记录尝试结果后返回 None。"""
    cookie = request.cookies.get(oidc.SESSION_COOKIE_NAME)
    if cookie is None:
        return None
    info = crud.resolve_session(session, cookie)
    set_authentication(request, _session_authentication(info, credential_hash(cookie)))
    return info


def _build_caller(
    session: Session,
    *,
    subject: str,
    subject_type: SubjectType,
    username: str,
    name: str,
    client_id: str | None,
) -> Caller:
    facts = access.load_subject_facts(session, subject_type, subject)
    return {
        "subject": facts.subject_id,
        "subject_type": facts.subject_type,
        "username": username,
        "name": name or username,
        "roles": list(facts.roles),
        "permissions": [permission.value for permission in facts.permissions],
        "device_scope": {
            "all_devices": facts.all_devices,
            "device_ids": list(facts.device_ids),
        },
        "client_id": client_id,
    }


def _resolve(
    request: Request,
    session: Session,
    info: SessionInfo | None,
    authorization: str | None = None,
) -> Caller | None:
    """按唯一凭据来源解析调用方：会话 Cookie 存在时只走会话，否则解析 Bearer。

    无效会话不降级尝试 Bearer；无效 Bearer 保留尝试摘要并返回 401。无凭据时
    写入 `none` 认证结果并返回 None。
    """
    if info is not None:
        return _build_caller(
            session,
            subject=info.subject,
            subject_type=SubjectType.USER,
            username=info.username,
            name=info.name,
            client_id=info.client_id,
        )
    if request.cookies.get(oidc.SESSION_COOKIE_NAME) is not None:
        return None
    header = authorization if authorization is not None else request.headers.get("authorization")
    token = extract_bearer(header)
    if token is None:
        set_authentication(request, Authentication(auth_method=AuthMethod.NONE))
        return None
    digest = credential_hash(token)
    set_authentication(request, Authentication(auth_method=AuthMethod.BEARER, credential_hash=digest))
    try:
        identity = oidc.verify_access_token(token)
    except oidc.InvalidTokenError as exc:
        raise ApiProblemError(INVALID_TOKEN) from exc
    except oidc.VerificationUnavailableError as exc:
        raise ApiProblemError(AUTH_UNAVAILABLE) from exc
    set_authentication(
        request,
        Authentication(
            auth_method=AuthMethod.BEARER,
            credential_hash=digest,
            subject_type=identity.subject_type,
            subject_id=identity.subject,
            username=identity.username,
            name=identity.name,
            client_id=identity.client_id,
        ),
    )
    return _build_caller(
        session,
        subject=identity.subject,
        subject_type=identity.subject_type,
        username=identity.username,
        name=identity.name,
        client_id=identity.client_id,
    )


def optional_caller(
    request: Request,
    info: SessionInfo | None = Depends(current_session),
    session: Session = Depends(get_db),
) -> Caller | None:
    """带凭据时解析（无效返回 401），无凭据时匿名。

    不挂 oauth2_scheme，公开端点在 OpenAPI 中不声明 security 要求。
    """
    return _resolve(request, session, info)


def caller(
    request: Request,
    info: SessionInfo | None = Depends(current_session),
    token: str | None = Depends(oauth2_scheme),
    session: Session = Depends(get_db),
) -> Caller:
    """要求已认证并加载项目主体事实（角色、权限、设备范围）。"""
    identity = _resolve(request, session, info, token)
    if identity is None:
        raise ApiProblemError(UNAUTHENTICATED)
    return identity


def _subject_input(caller_info: Caller) -> dict[str, Any]:
    scope = caller_info["device_scope"]
    permissions: list[dict[str, str]] = []
    for key in caller_info["permissions"]:
        parsed = parse_permission(key)
        if parsed is None:
            continue
        resource_type, action = parsed
        permissions.append({"resource_type": resource_type, "action": action})
    return {
        "id": caller_info["subject"],
        "type": caller_info["subject_type"],
        "roles": list(caller_info["roles"]),
        "permissions": permissions,
        "device_scope": {
            "all_devices": scope["all_devices"],
            "device_ids": list(scope["device_ids"]),
        },
    }


def _authorize(
    caller_info: Caller,
    *,
    resource: dict[str, Any],
    action: str,
    permission: Permission,
) -> Caller:
    input_doc = {
        "subject": _subject_input(caller_info),
        "resource": resource,
        "action": action,
    }
    try:
        allowed = get_opa_client().allow(input_doc)
    except AuthorizationUnavailableError as exc:
        raise ApiProblemError(AUTH_UNAVAILABLE, "OPA 授权决策服务暂不可用") from exc
    if not allowed:
        raise ApiProblemError(INSUFFICIENT_SCOPE, f"需要权限：{permission.value}")
    return caller_info


def _device_resource(resource_type: str, device_id: str) -> dict[str, Any]:
    return {"type": resource_type, "scope": "device", "device_id": device_id}


def authorize_device(
    caller_info: Caller,
    permission: Permission,
    device_id: str,
) -> Caller:
    """对请求体或业务参数指定的设备执行一次设备范围相关的 OPA 判定。"""
    definition = get_definition(permission)
    return _authorize(
        caller_info,
        resource=_device_resource(definition.resource_type, device_id),
        action=definition.action,
        permission=permission,
    )


def _guard(permission: Permission, scope: str) -> Callable[..., Caller]:
    definition = get_definition(permission)

    def guard(caller_info: Caller = Depends(caller)) -> Caller:
        return _authorize(
            caller_info,
            resource={"type": definition.resource_type, "scope": scope},
            action=definition.action,
            permission=permission,
        )

    guard._required_permission = permission  # type: ignore[attr-defined]
    guard._required_scope = scope  # type: ignore[attr-defined]
    return guard


def require_global(permission: Permission) -> Callable[..., Caller]:
    """构造全局资源 PEP 守卫。"""
    return _guard(permission, "global")


def require_fleet(permission: Permission) -> Callable[..., Caller]:
    """构造全队设备资源 PEP 守卫。"""
    return _guard(permission, "fleet")


def require_device(permission: Permission) -> Callable[..., Caller]:
    """构造单台设备资源 PEP 守卫，从路径参数读取 `device_id`。"""
    definition = get_definition(permission)

    def guard(
        request: Request,
        caller_info: Caller = Depends(caller),
    ) -> Caller:
        path_device_id = request.path_params.get("device_id")
        if not isinstance(path_device_id, str) or not path_device_id:
            msg = "require_device 只能用于包含 device_id 路径参数的路由"
            raise RuntimeError(msg)
        return _authorize(
            caller_info,
            resource=_device_resource(definition.resource_type, path_device_id),
            action=definition.action,
            permission=permission,
        )

    guard._required_permission = permission  # type: ignore[attr-defined]
    guard._required_scope = "device"  # type: ignore[attr-defined]
    return guard


def device_query_filter(permission: Permission) -> Callable[..., str | None]:
    """构造带 `device_id` 过滤参数的端点 PEP 守卫。"""
    definition = get_definition(permission)

    def guard(
        device_id: Annotated[str | None, Query(description="按设备过滤")] = None,
        caller_info: Caller = Depends(caller),
    ) -> str | None:
        normalized = device_id or None
        resource: dict[str, Any] = (
            {"type": definition.resource_type, "scope": "fleet"}
            if normalized is None
            else _device_resource(definition.resource_type, normalized)
        )
        _authorize(
            caller_info,
            resource=resource,
            action=definition.action,
            permission=permission,
        )
        return normalized

    guard._required_permission = permission  # type: ignore[attr-defined]
    guard._required_scope = "device-filter"  # type: ignore[attr-defined]
    return guard


def _iter_dependencies(dependant: Dependant) -> Iterator[Dependant]:
    for child in dependant.dependencies:
        yield child
        yield from _iter_dependencies(child)


def _iter_api_routes(routes: Sequence[BaseRoute], prefix: str = "") -> Iterator[tuple[str, APIRoute]]:
    """递归遍历应用与懒加载 _IncludedRouter 中的 APIRoute，返回完整路径与路由。"""
    for route in routes:
        if isinstance(route, APIRoute):
            path = f"{prefix.rstrip('/')}{route.path}" if prefix else route.path
            yield path, route
            continue
        original_router = getattr(route, "original_router", None)
        if original_router is not None:
            include_context = getattr(route, "include_context", None)
            include_prefix = getattr(include_context, "prefix", "") or ""
            next_prefix = f"{prefix.rstrip('/')}/{include_prefix.strip('/')}" if include_prefix else prefix
            yield from _iter_api_routes(original_router.routes, next_prefix)


def install_route_permission_metadata(app: FastAPI) -> None:
    """把 PEP 守卫声明的权限与资源范围写入 OpenAPI 扩展字段。

    `x-required-permission` 表示操作所需权限；`x-resource-scope` 表示资源范围：
    `global`、`fleet`、`device` 或 `device-filter`（按查询参数选择 fleet/device）。
    """
    permission_mapping: dict[tuple[str, str], str | list[str]] = {}
    scope_mapping: dict[tuple[str, str], str | list[str]] = {}
    for path, route in _iter_api_routes(app.routes):
        required: list[str] = []
        scopes: list[str] = []
        for dependency in _iter_dependencies(route.dependant):
            permission = getattr(dependency.call, "_required_permission", None)
            if isinstance(permission, Permission) and permission.value not in required:
                required.append(permission.value)
            scope = getattr(dependency.call, "_required_scope", None)
            if isinstance(scope, str) and scope not in scopes:
                scopes.append(scope)
        if not required:
            continue
        permission_value: str | list[str] = required[0] if len(required) == 1 else required
        scope_value: str | list[str] = scopes[0] if len(scopes) == 1 else scopes
        extra = dict(route.openapi_extra or {})
        extra["x-required-permission"] = permission_value
        extra["x-resource-scope"] = scope_value
        route.openapi_extra = extra
        for method in route.methods or ():
            key = (path, method.lower())
            permission_mapping[key] = permission_value
            scope_mapping[key] = scope_value

    original_openapi = app.openapi

    def openapi_with_permissions() -> dict[str, Any]:
        schema = original_openapi()
        paths = schema.get("paths")
        if isinstance(paths, dict):
            for (path, method), value in permission_mapping.items():
                operation = paths.get(path, {}).get(method)
                if isinstance(operation, dict):
                    operation["x-required-permission"] = value
                    operation["x-resource-scope"] = scope_mapping[(path, method)]
        return schema

    app.openapi = openapi_with_permissions  # type: ignore[method-assign]


def require_trusted_online_device(device_id: str, session: Session) -> DeviceRecord:
    """设备面守卫：设备必须存在、已信任且在线。

    位于守卫层，供 config、bridge、sessions 的写路径复用；设备存在性与信任位
    经持久化层读取，在线状态读取连接表，避免业务模块之间相互引用。
    """
    record = devices_crud.get(session, device_id)
    if record is None:
        raise ApiProblemError(DEVICE_NOT_FOUND, f"设备 {device_id} 不在档案里")
    if not record["trusted"]:
        raise ApiProblemError(UNTRUSTED_DEVICE, f"设备 {device_id} 尚未被信任")
    if not manager.is_online(device_id):
        raise ApiProblemError(DEVICE_OFFLINE, f"设备 {device_id} 没有活跃连接")
    return record


__all__: list[str] = [
    "authorize_device",
    "caller",
    "current_session",
    "device_query_filter",
    "install_route_permission_metadata",
    "oauth2_scheme",
    "optional_caller",
    "require_device",
    "require_fleet",
    "require_global",
    "require_trusted_online_device",
]
