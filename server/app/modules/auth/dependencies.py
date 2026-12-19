"""认证守卫：凭据解析与 scope 判定。

调用方通过 Casdoor 签发的 `Authorization: Bearer <access token>` 或管理台服务端
会话 Cookie 表明身份。守卫产出统一的 Caller 形状，并按 SecurityScopes 聚合的
所需 scope 判定权限。

- `caller`：要求已认证并校验动作 scope；失败返回 RFC 6750 定义的 invalid-token（401）
  或 insufficient-scope（403）。
- `optional_caller`：带凭据时解析，无凭据时匿名。
- `device_scope_guard`：校验路径中的设备位于调用方设备作用域内。
- `require_trusted_online_device`：设备面写路径要求设备存在、已信任且在线。

管理台会话通道按 Casdoor Roles + Permissions 通过 `/api/enforce` 判定项目权限，
不读取或快照 OIDC `groups`；令牌通道取自 access token 的 scope 声明。群组仅用于
用户集合，不参与业务授权。
"""

from typing import Annotated

from fastapi import Depends, Query, Request
from fastapi.security import OAuth2, SecurityScopes
from sqlalchemy.orm import Session

from app.contracts import Caller, DeviceRecord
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
from app.core.tokens import extract_bearer
from app.db.deps import get_db
from app.modules.auth import crud, oidc
from app.modules.auth.authorizer import AuthorizationUnavailableError, get_authorizer
from app.modules.auth.crud import SessionInfo
from app.modules.auth.permissions import SCOPE_LABELS, Scope, scopes_satisfied
from app.modules.device import crud as devices_crud

_ISSUER = settings.oidc_issuer.rstrip("/")
_OAUTH_SCOPES: dict[str, str] = {scope.value: SCOPE_LABELS[scope.value] for scope in Scope}

#: OpenAPI 安全方案：Casdoor 签发的 OAuth 2.0 access token（Bearer）。
#: clientCredentials 用于机器调用方，authorizationCode + PKCE 用于交互式客户端；
#: 令牌 scope 决定动作权限与设备作用域（`device:*` 或 `device:<device_id>`）。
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
        "Casdoor 签发的 OAuth 2.0 access token。请求令牌时以 RFC 8707 resource 参数指定 "
        "`PUBLIC_BASE_URL` 作为 API 受众；scope 另可携带 `device:*` 或 `device:<device_id>`。"
    ),
    auto_error=False,
)


def current_session(request: Request, session: Session = Depends(get_db)) -> SessionInfo | None:
    """解析管理台服务端会话；无 Cookie、令牌无效或已过期均返回 None。

    有效会话将操作者用户名写入 ASGI scope 的 `auth_actor`，供审计中间件记录。
    """
    info = crud.resolve_session(session, request.cookies.get(oidc.SESSION_COOKIE_NAME))
    if info is not None:
        request.scope["auth_actor"] = info.username
    return info


def _from_session(info: SessionInfo, required_scopes: list[str]) -> Caller:
    checker = get_authorizer()
    try:
        if required_scopes:
            denied = [scope for scope in required_scopes if not checker.is_allowed(info.subject, scope)]
            if denied:
                raise ApiProblemError(INSUFFICIENT_SCOPE, f"需要权限：{required_scopes}")
            scopes = list(dict.fromkeys(required_scopes))
            device_scope = [Scope.WILDCARD.value]
        else:
            scopes, device_scope = checker.allowed_scopes(info.subject)
    except AuthorizationUnavailableError as exc:
        raise ApiProblemError(AUTH_UNAVAILABLE, "Casdoor 权限服务暂不可用") from exc
    return {
        "username": info.username,
        "name": info.name or info.username,
        "scopes": scopes,
        "device_scope": device_scope,
        "client_id": None,
    }


def _from_token(identity: oidc.TokenIdentity) -> Caller:
    return {
        "username": identity.username,
        "name": identity.name,
        "scopes": identity.scopes,
        "device_scope": identity.device_scope,
        "client_id": identity.client_id or None,
    }


def _resolve(
    request: Request,
    info: SessionInfo | None,
    authorization: str | None = None,
    *,
    required_scopes: list[str] | None = None,
) -> Caller | None:
    """会话 Cookie 优先，其次 Bearer access token；均缺省时返回 None。"""
    if info is not None:
        return _from_session(info, required_scopes or [])
    header = authorization if authorization is not None else request.headers.get("authorization")
    token = extract_bearer(header)
    if token is None:
        return None
    try:
        identity = oidc.verify_access_token(token)
    except oidc.InvalidTokenError as exc:
        raise ApiProblemError(INVALID_TOKEN) from exc
    except oidc.VerificationUnavailableError as exc:
        raise ApiProblemError(AUTH_UNAVAILABLE) from exc
    return _from_token(identity)


def optional_caller(
    request: Request,
    info: SessionInfo | None = Depends(current_session),
) -> Caller | None:
    """带凭据时解析（无效返回 401），无凭据时匿名。

    不挂 oauth2_scheme，公开端点在 OpenAPI 中不声明 security 要求。
    """
    return _resolve(request, info)


def caller(
    security_scopes: SecurityScopes,
    request: Request,
    info: SessionInfo | None = Depends(current_session),
    token: str | None = Depends(oauth2_scheme),
) -> Caller:
    """要求已认证，并校验依赖树聚合出的所需 scopes。

    所需 scopes 由 `Security(caller, scopes=[...])` 声明；oauth2_scheme 子依赖
    用于在 OpenAPI 中渲染 security 要求与聚合 scopes。会话通道按所需 scope
    逐个向 Casdoor 查询，避免每次请求解析全部动作。
    """
    identity = _resolve(request, info, token, required_scopes=security_scopes.scopes)
    if identity is None:
        raise ApiProblemError(UNAUTHENTICATED)
    if not scopes_satisfied(identity["scopes"], security_scopes.scopes):
        raise ApiProblemError(INSUFFICIENT_SCOPE, f"需要权限：{security_scopes.scopes}")
    return identity


def device_scope_guard(device_id: str, caller: Caller = Depends(caller)) -> Caller:
    """目标设备必须位于调用方 device_scope 内；否则返回 403 insufficient-scope。"""
    scope = caller["device_scope"]
    if Scope.WILDCARD not in scope and device_id not in scope:
        raise ApiProblemError(INSUFFICIENT_SCOPE, f"作用域不含设备：{device_id}")
    return caller


def device_scope_filter(
    device_id: Annotated[str | None, Query(description="按设备过滤")] = None,
    caller: Caller = Depends(caller),
) -> str | None:
    """可选设备过滤的对象级检查。

    指定设备时必须位于调用方 device_scope 内；未指定时要求通配设备作用域。
    空串与缺省同义，归一为 None。
    """
    scope = caller["device_scope"]
    if Scope.WILDCARD in scope:
        return device_id or None
    if not device_id:
        raise ApiProblemError(INSUFFICIENT_SCOPE, "全队读取需要通配设备作用域")
    if device_id not in scope:
        raise ApiProblemError(INSUFFICIENT_SCOPE, f"作用域不含设备：{device_id}")
    return device_id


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
    "caller",
    "current_session",
    "device_scope_filter",
    "device_scope_guard",
    "oauth2_scheme",
    "optional_caller",
    "require_trusted_online_device",
]
