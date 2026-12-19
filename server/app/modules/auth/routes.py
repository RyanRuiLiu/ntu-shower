"""认证路由：Casdoor OIDC 登录、回调、注销、后端注销通知与当前调用方身份视图。

管理台使用 Authorization Code + PKCE（S256）登录 Casdoor，成功后由服务端创建
不透明会话 Cookie（`__Host-ntu-shower-session`），库内保存令牌摘要。退出登录删除本地会话并通过
RP-Initiated Logout 跳转 Casdoor；Casdoor 通过 OIDC Back-Channel Logout 通知撤销本地会话。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast
from urllib.parse import urlsplit

import httpx2
from authlib.common.errors import AuthlibBaseError
from fastapi import APIRouter, Depends, Form, Query, Request, Response, Security
from fastapi.responses import RedirectResponse
from joserfc.errors import JoseError
from sqlalchemy.orm import Session

from app.contracts import Authentication, AuthMethod, Caller, SubjectType
from app.core.config import settings
from app.core.errors import problem_responses
from app.core.logging import log_event
from app.core.problems import (
    AUTH_UNAVAILABLE,
    INVALID_LOGOUT_TOKEN,
    INVALID_TOKEN,
    MEMBER_EXISTS,
    MEMBER_NOT_FOUND,
    ROLE_IN_USE,
    ROLE_NAME_TAKEN,
    ROLE_NOT_FOUND,
    UNKNOWN_DEVICE,
    UNKNOWN_PERMISSION,
    VALIDATION_FAILED,
    ApiProblemError,
)
from app.core.tokens import credential_hash
from app.db.deps import get_db
from app.db.session import run_with_session
from app.modules.auth import access, crud, oidc
from app.modules.auth.dependencies import caller as caller_guard
from app.modules.auth.dependencies import require_global, set_authentication
from app.modules.auth.directory import DirectoryUnavailableError, get_casdoor_directory
from app.modules.auth.permissions import PERMISSION_DEFINITIONS, Permission
from app.modules.auth.schemas import (
    BackchannelLogoutResult,
    DeviceScopeView,
    DirectoryUserView,
    MemberCreateInput,
    MemberUpdateInput,
    MemberView,
    MeView,
    PermissionView,
    RoleInput,
    RoleView,
)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

_REDIRECT_302: dict[int | str, dict[str, Any]] = {302: {"description": "重定向"}}


def _safe_next(value: str | None) -> str:
    """校验站内回跳路径；非法值返回 "/"。"""
    if not value or not value.startswith("/") or value.startswith("//") or "\\" in value:
        return "/"
    if any(ord(char) < 0x20 for char in value):
        return "/"
    parts = urlsplit(value)
    if parts.scheme or parts.netloc:
        return "/"
    return value


def _claims_options() -> dict[str, dict[str, Any]]:
    """ID Token 声明校验选项：iss 与 aud 必须精确匹配本客户端。"""
    return {
        "iss": {"essential": True, "value": settings.oidc_issuer.strip().rstrip("/")},
        "aud": {"essential": True, "value": settings.oidc_client_id},
        "azp": {"essential": True, "value": settings.oidc_client_id},
        "sub": {"essential": True},
        "exp": {"essential": True},
    }


def _claim_str(userinfo: Mapping[str, Any], name: str) -> str:
    value = userinfo.get(name)
    return value if isinstance(value, str) else ""


@router.get(
    "/login",
    status_code=302,
    response_class=RedirectResponse,
    summary="跳转至身份服务登录",
    responses={**_REDIRECT_302, **problem_responses(422, 503)},
)
async def login(
    request: Request,
    next_path: str | None = Query(default=None, alias="next", description="登录成功后的站内回跳路径"),
) -> RedirectResponse:
    """生成 state、nonce 与 PKCE（S256）后重定向至身份服务授权端点。"""
    request.session["next"] = _safe_next(next_path)
    try:
        return cast(RedirectResponse, await oidc.oauth.casdoor.authorize_redirect(request, settings.oidc_redirect_uri))
    except (AuthlibBaseError, httpx2.HTTPError) as exc:
        raise ApiProblemError(AUTH_UNAVAILABLE) from exc


@router.get(
    "/callback",
    status_code=302,
    response_class=RedirectResponse,
    summary="OIDC 授权回调",
    responses={**_REDIRECT_302, **problem_responses(401, 503)},
)
async def callback(request: Request) -> RedirectResponse:
    """校验 state 与 ID Token，建立服务端会话并回到站内路径。"""
    next_path = _safe_next(request.session.pop("next", None))
    code = request.query_params.get("code")
    code_digest = credential_hash(code) if code else None
    set_authentication(
        request,
        Authentication(auth_method=AuthMethod.AUTHORIZATION_CODE, credential_hash=code_digest),
    )
    try:
        token = await oidc.oauth.casdoor.authorize_access_token(request, claims_options=_claims_options())
    except (AuthlibBaseError, JoseError) as exc:
        raise ApiProblemError(INVALID_TOKEN, "OIDC 授权回调无效") from exc
    except httpx2.HTTPError as exc:
        raise ApiProblemError(AUTH_UNAVAILABLE) from exc
    userinfo = token.get("userinfo")
    id_token = token.get("id_token")
    if not isinstance(userinfo, Mapping) or not isinstance(id_token, str) or not id_token:
        raise ApiProblemError(INVALID_TOKEN, "OIDC 授权响应缺少 ID Token")
    subject = _claim_str(userinfo, "sub")
    client_id = _claim_str(userinfo, "azp")
    if not subject:
        raise ApiProblemError(INVALID_TOKEN, "ID Token 缺少主体标识")
    if client_id != settings.oidc_client_id:
        raise ApiProblemError(INVALID_TOKEN, "ID Token 的 azp 与管理台客户端不一致")
    try:
        username, name = oidc.profile_from_claims(userinfo, fallback_username=subject.rsplit("/", 1)[-1])
    except oidc.InvalidTokenError as exc:
        raise ApiProblemError(INVALID_TOKEN, "ID Token 声明无效") from exc
    if not username:
        raise ApiProblemError(INVALID_TOKEN, "ID Token 缺少主体标识")
    sid = _claim_str(userinfo, "sid")
    await run_with_session(access.sync_member_identity, SubjectType.USER, subject, username, name)
    cookie_token = await run_with_session(
        crud.create_session,
        subject=subject,
        client_id=client_id,
        username=username,
        name=name,
        sid=sid,
        id_token=id_token,
    )
    set_authentication(
        request,
        Authentication(
            auth_method=AuthMethod.AUTHORIZATION_CODE,
            credential_hash=code_digest,
            subject_type=SubjectType.USER,
            subject_id=subject,
            username=username,
            name=name,
            client_id=client_id,
        ),
    )
    response = RedirectResponse(url=next_path, status_code=302)
    response.set_cookie(
        oidc.SESSION_COOKIE_NAME,
        cookie_token,
        max_age=settings.session_absolute_s,
        httponly=True,
        secure=True,
        samesite="lax",
        path="/",
    )
    return response


def _logout_session(session: Session, request: Request, cookie_token: str | None) -> str | None:
    """线程池内解析待注销会话并写入会话认证结果，再删除会话返回 id_token_hint。"""
    if cookie_token is None:
        return None
    digest = credential_hash(cookie_token)
    set_authentication(
        request,
        Authentication(
            auth_method=AuthMethod.SESSION,
            credential_hash=digest,
        ),
    )
    info = crud.resolve_session(session, cookie_token)
    if info is not None:
        set_authentication(
            request,
            Authentication(
                auth_method=AuthMethod.SESSION,
                credential_hash=digest,
                subject_type=SubjectType.USER,
                subject_id=info.subject,
                username=info.username,
                name=info.name or info.username,
                client_id=info.client_id,
            ),
        )
    return crud.pop_session(session, cookie_token)


@router.get(
    "/logout",
    status_code=302,
    response_class=RedirectResponse,
    summary="退出登录并跳转至身份服务注销",
    responses={**_REDIRECT_302, **problem_responses(503)},
)
async def logout(request: Request) -> RedirectResponse:
    """删除本地会话并携带 id_token_hint 重定向至身份服务注销端点。"""
    id_token = await run_with_session(_logout_session, request, request.cookies.get(oidc.SESSION_COOKIE_NAME))
    try:
        response = cast(
            RedirectResponse,
            await oidc.oauth.casdoor.logout_redirect(
                request,
                post_logout_redirect_uri=settings.oidc_post_logout_redirect_uri,
                id_token_hint=id_token,
                client_id=settings.oidc_client_id,
            ),
        )
    except (AuthlibBaseError, httpx2.HTTPError) as exc:
        raise ApiProblemError(AUTH_UNAVAILABLE) from exc
    response.delete_cookie(
        oidc.SESSION_COOKIE_NAME,
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )
    return response


@router.post(
    "/backchannel-logout",
    response_model=BackchannelLogoutResult,
    summary="接收 OIDC 后端注销通知",
    responses=problem_responses(400, 422, 503),
)
def backchannel_logout(
    request: Request,
    response: Response,
    logout_token: str | None = Form(default=None, description="身份服务签发的 OIDC logout_token"),
    session: Session = Depends(get_db),
) -> BackchannelLogoutResult:
    """按 OIDC Back-Channel Logout 1.0 校验注销令牌并撤销匹配的本地会话。"""
    digest = credential_hash(logout_token) if logout_token else None
    set_authentication(
        request,
        Authentication(auth_method=AuthMethod.LOGOUT_TOKEN, credential_hash=digest),
    )
    if not logout_token:
        raise ApiProblemError(INVALID_LOGOUT_TOKEN, "缺少 logout_token")
    try:
        claims = oidc.verify_logout_token(logout_token)
    except oidc.InvalidTokenError as exc:
        raise ApiProblemError(INVALID_LOGOUT_TOKEN, "logout_token 无效") from exc
    except oidc.VerificationUnavailableError as exc:
        raise ApiProblemError(AUTH_UNAVAILABLE) from exc
    set_authentication(
        request,
        Authentication(
            auth_method=AuthMethod.LOGOUT_TOKEN,
            credential_hash=digest,
            client_id=settings.oidc_client_id,
        ),
    )
    if not crud.consume_logout_jti(session, claims.jti, claims.expires_at):
        raise ApiProblemError(INVALID_LOGOUT_TOKEN, "logout_token 重复使用")
    crud.revoke_sessions(session, subject=claims.subject, sid=claims.session_id)
    response.headers["Cache-Control"] = "no-store"
    return BackchannelLogoutResult(status="ok")


@router.get(
    "/me",
    response_model=MeView,
    summary="当前调用方身份",
    responses=problem_responses(401),
)
def me(current: Caller = Security(caller_guard)) -> MeView:
    """返回当前调用方的身份、项目角色、权限集合与设备范围。"""
    return MeView(
        subject=current["subject"],
        subject_type=current["subject_type"],
        username=current["username"],
        name=current["name"],
        roles=current["roles"],
        permissions=current["permissions"],
        device_scope=DeviceScopeView(**current["device_scope"]),
        client_id=current["client_id"],
    )


def _role_view(role: access.RoleFacts) -> RoleView:
    return RoleView(
        id=role.id,
        name=role.name,
        description=role.description,
        is_system=role.is_system,
        permissions=list(role.permissions),
    )


def _member_view(member: access.MemberFacts) -> MemberView:
    return MemberView(
        id=member.id,
        subject_type=SubjectType(member.subject_type),
        subject_id=member.subject_id,
        username=member.username,
        name=member.name,
        role_ids=list(member.role_ids),
        roles=list(member.roles),
        all_devices=member.all_devices,
        device_ids=list(member.device_ids),
    )


def _access_problem(exc: Exception) -> ApiProblemError:
    if isinstance(exc, access.RoleNotFoundError):
        return ApiProblemError(ROLE_NOT_FOUND)
    if isinstance(exc, access.MemberNotFoundError):
        return ApiProblemError(MEMBER_NOT_FOUND)
    if isinstance(exc, access.RoleNameTakenError):
        return ApiProblemError(ROLE_NAME_TAKEN)
    if isinstance(exc, access.RoleInUseError):
        return ApiProblemError(ROLE_IN_USE, str(exc))
    if isinstance(exc, access.MemberExistsError):
        return ApiProblemError(MEMBER_EXISTS)
    if isinstance(exc, access.AccessValidationError):
        if exc.kind == "unknown-permission":
            return ApiProblemError(UNKNOWN_PERMISSION, exc.detail)
        if exc.kind == "unknown-device":
            return ApiProblemError(UNKNOWN_DEVICE, exc.detail)
        return ApiProblemError(VALIDATION_FAILED, exc.detail)
    raise exc


@router.get(
    "/permissions",
    response_model=list[PermissionView],
    dependencies=[Security(require_global(Permission.ACCESS_READ))],
    summary="项目权限目录",
    responses=problem_responses(401, 403),
)
def list_permissions() -> list[PermissionView]:
    """返回项目可分配的资源-动作权限目录。"""
    return [
        PermissionView(
            key=definition.key,
            resource_type=definition.resource_type,
            action=definition.action,
            label=definition.label,
        )
        for definition in PERMISSION_DEFINITIONS.values()
    ]


@router.get(
    "/users",
    response_model=list[DirectoryUserView],
    dependencies=[Security(require_global(Permission.ACCESS_READ))],
    summary="搜索用户目录",
    description="服务端代理查询用户目录，返回稳定用户 id 供成员登记。",
    responses=problem_responses(401, 403, 422, 503),
)
def search_directory_users(
    keyword: str = Query(default="", max_length=64, description="用户名、显示名或邮箱关键词"),
) -> list[DirectoryUserView]:
    """服务端代理查询用户目录，返回稳定用户 id 供成员登记。"""
    try:
        users = get_casdoor_directory().search_users(keyword)
    except DirectoryUnavailableError as exc:
        raise ApiProblemError(AUTH_UNAVAILABLE, "用户目录暂不可用") from exc
    return [DirectoryUserView(id=user.id, username=user.username, name=user.name) for user in users]


@router.get(
    "/roles",
    response_model=list[RoleView],
    dependencies=[Security(require_global(Permission.ACCESS_READ))],
    summary="项目角色清单",
    responses=problem_responses(401, 403),
)
def list_roles(session: Session = Depends(get_db)) -> list[RoleView]:
    return [_role_view(role) for role in access.list_roles(session)]


def _audit_access(current: Caller, event: str, message: str, **fields: object) -> None:
    scalars: dict[str, object] = {}
    for key, value in fields.items():
        if isinstance(value, (list, tuple)):
            scalars[key] = ",".join(str(item) for item in value)
        else:
            scalars[key] = value
    log_event(
        "INFO",
        event,
        message,
        actor_subject=current["subject"],
        actor_subject_type=current["subject_type"],
        actor_username=current["username"],
        actor_name=current["name"],
        **scalars,
    )


@router.post(
    "/roles",
    response_model=RoleView,
    summary="新建项目角色",
    responses=problem_responses(401, 403, 409, 422),
)
def create_role(
    payload: RoleInput,
    current: Caller = Security(require_global(Permission.ACCESS_WRITE)),
    session: Session = Depends(get_db),
) -> RoleView:
    try:
        role = access.create_role(
            session,
            name=payload.name,
            description=payload.description,
            permissions=payload.permissions,
        )
    except (access.RoleNameTakenError, access.AccessValidationError) as exc:
        raise _access_problem(exc) from exc
    _audit_access(
        current,
        "access.role-created",
        "项目角色已创建",
        role_id=role.id,
        role=role.name,
        permissions=list(role.permissions),
    )
    return _role_view(role)


@router.put(
    "/roles/{role_id}",
    response_model=RoleView,
    summary="更新项目角色",
    responses=problem_responses(401, 403, 404, 409, 422),
)
def update_role(
    role_id: int,
    payload: RoleInput,
    current: Caller = Security(require_global(Permission.ACCESS_WRITE)),
    session: Session = Depends(get_db),
) -> RoleView:
    try:
        role = access.update_role(
            session,
            role_id,
            name=payload.name,
            description=payload.description,
            permissions=payload.permissions,
        )
    except (access.RoleNotFoundError, access.RoleNameTakenError, access.AccessValidationError) as exc:
        raise _access_problem(exc) from exc
    _audit_access(
        current,
        "access.role-updated",
        "项目角色已更新",
        role_id=role.id,
        role=role.name,
        permissions=list(role.permissions),
    )
    return _role_view(role)


@router.delete(
    "/roles/{role_id}",
    status_code=204,
    summary="删除项目角色",
    responses=problem_responses(401, 403, 404, 409, 422),
)
def delete_role(
    role_id: int,
    current: Caller = Security(require_global(Permission.ACCESS_WRITE)),
    session: Session = Depends(get_db),
) -> Response:
    try:
        access.delete_role(session, role_id)
    except (access.RoleNotFoundError, access.RoleInUseError) as exc:
        raise _access_problem(exc) from exc
    _audit_access(current, "access.role-deleted", "项目角色已删除", role_id=role_id)
    return Response(status_code=204)


@router.get(
    "/members",
    response_model=list[MemberView],
    dependencies=[Security(require_global(Permission.ACCESS_READ))],
    summary="项目成员清单",
    responses=problem_responses(401, 403),
)
def list_members(session: Session = Depends(get_db)) -> list[MemberView]:
    return [_member_view(member) for member in access.list_members(session)]


@router.post(
    "/members",
    response_model=MemberView,
    summary="新增项目成员",
    responses=problem_responses(401, 403, 409, 422),
)
def create_member(
    payload: MemberCreateInput,
    current: Caller = Security(require_global(Permission.ACCESS_WRITE)),
    session: Session = Depends(get_db),
) -> MemberView:
    try:
        member = access.create_member(
            session,
            subject_type=SubjectType(payload.subject_type),
            subject_id=payload.subject_id,
            username=payload.username,
            name=payload.name,
            role_ids=payload.role_ids,
            all_devices=payload.device_scope.all_devices,
            device_ids=payload.device_scope.device_ids,
        )
    except (access.MemberExistsError, access.AccessValidationError) as exc:
        raise _access_problem(exc) from exc
    _audit_access(
        current,
        "access.member-created",
        "项目成员已新增",
        member_id=member.id,
        subject_type=member.subject_type.value,
        subject_id=member.subject_id,
        roles=list(member.roles),
        all_devices=member.all_devices,
        device_ids=list(member.device_ids),
    )
    return _member_view(member)


@router.put(
    "/members/{member_id}",
    response_model=MemberView,
    summary="更新成员角色与设备范围",
    responses=problem_responses(401, 403, 404, 422),
)
def update_member(
    member_id: int,
    payload: MemberUpdateInput,
    current: Caller = Security(require_global(Permission.ACCESS_WRITE)),
    session: Session = Depends(get_db),
) -> MemberView:
    try:
        member = access.update_member(
            session,
            member_id,
            role_ids=payload.role_ids,
            all_devices=payload.device_scope.all_devices,
            device_ids=payload.device_scope.device_ids,
        )
    except (access.MemberNotFoundError, access.AccessValidationError) as exc:
        raise _access_problem(exc) from exc
    _audit_access(
        current,
        "access.member-updated",
        "项目成员已更新",
        member_id=member.id,
        subject_type=member.subject_type.value,
        subject_id=member.subject_id,
        roles=list(member.roles),
        all_devices=member.all_devices,
        device_ids=list(member.device_ids),
    )
    return _member_view(member)


@router.delete(
    "/members/{member_id}",
    status_code=204,
    summary="删除项目成员",
    responses=problem_responses(401, 403, 404, 422),
)
def delete_member(
    member_id: int,
    current: Caller = Security(require_global(Permission.ACCESS_WRITE)),
    session: Session = Depends(get_db),
) -> Response:
    try:
        access.delete_member(
            session,
            member_id,
            actor_subject_type=SubjectType(current["subject_type"]),
            actor_subject_id=current["subject"],
        )
    except (access.MemberNotFoundError, access.AccessValidationError) as exc:
        raise _access_problem(exc) from exc
    _audit_access(current, "access.member-deleted", "项目成员已删除", member_id=member_id)
    return Response(status_code=204)


__all__: list[str] = ["router"]
