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

from app.contracts import Caller
from app.core.config import settings
from app.core.errors import problem_responses
from app.core.problems import AUTH_UNAVAILABLE, INVALID_LOGOUT_TOKEN, INVALID_TOKEN, ApiProblemError
from app.db.deps import get_db
from app.db.session import run_with_session
from app.modules.auth import crud, oidc
from app.modules.auth.dependencies import caller as caller_guard
from app.modules.auth.schemas import BackchannelLogoutResult, MeView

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
        "sub": {"essential": True},
        "exp": {"essential": True},
    }


def _claim_str(userinfo: Mapping[str, Any], name: str) -> str:
    value = userinfo.get(name)
    return value if isinstance(value, str) else ""


def _claim_groups(userinfo: Mapping[str, Any]) -> list[str]:
    value = userinfo.get("groups")
    if not isinstance(value, list):
        return []
    return sorted({group for group in value if isinstance(group, str) and group})


@router.get(
    "/login",
    status_code=302,
    response_class=RedirectResponse,
    summary="跳转至 Casdoor 登录",
    responses={**_REDIRECT_302, **problem_responses(422, 503)},
)
async def login(
    request: Request,
    next_path: str | None = Query(default=None, alias="next", description="登录成功后的站内回跳路径"),
) -> RedirectResponse:
    """生成 state、nonce 与 PKCE（S256）后重定向至 Casdoor 授权端点。"""
    request.session["next"] = _safe_next(next_path)
    try:
        return cast(RedirectResponse, await oidc.oauth.casdoor.authorize_redirect(request, settings.oidc_redirect_uri))
    except (AuthlibBaseError, httpx2.HTTPError) as exc:
        raise ApiProblemError(AUTH_UNAVAILABLE) from exc


@router.get(
    "/callback",
    status_code=302,
    response_class=RedirectResponse,
    summary="Casdoor OIDC 授权回调",
    responses={**_REDIRECT_302, **problem_responses(401, 503)},
)
async def callback(request: Request) -> RedirectResponse:
    """校验 state 与 ID Token，建立服务端会话并回到站内路径。"""
    next_path = _safe_next(request.session.pop("next", None))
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
    if not subject:
        raise ApiProblemError(INVALID_TOKEN, "ID Token 缺少主体标识")
    username = _claim_str(userinfo, "preferred_username") or subject.rsplit("/", 1)[-1]
    name = _claim_str(userinfo, "name") or username
    sid = _claim_str(userinfo, "sid")
    groups = _claim_groups(userinfo)
    cookie_token = await run_with_session(
        crud.create_session,
        subject=subject,
        username=username,
        name=name,
        sid=sid,
        groups=groups,
        id_token=id_token,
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


@router.get(
    "/logout",
    status_code=302,
    response_class=RedirectResponse,
    summary="退出登录并跳转至 Casdoor 注销",
    responses={**_REDIRECT_302, **problem_responses(503)},
)
async def logout(request: Request) -> RedirectResponse:
    """删除本地会话并携带 id_token_hint 重定向至 Casdoor 注销端点。"""
    id_token = await run_with_session(crud.pop_session, request.cookies.get(oidc.SESSION_COOKIE_NAME))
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
    response: Response,
    logout_token: str | None = Form(default=None, description="Casdoor 签发的 OIDC logout_token"),
    session: Session = Depends(get_db),
) -> BackchannelLogoutResult:
    """按 OIDC Back-Channel Logout 1.0 校验注销令牌并撤销匹配的本地会话。"""
    if not logout_token:
        raise ApiProblemError(INVALID_LOGOUT_TOKEN, "缺少 logout_token")
    try:
        claims = oidc.verify_logout_token(logout_token)
    except oidc.InvalidTokenError as exc:
        raise ApiProblemError(INVALID_LOGOUT_TOKEN, "logout_token 无效") from exc
    except oidc.VerificationUnavailableError as exc:
        raise ApiProblemError(AUTH_UNAVAILABLE) from exc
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
    """返回当前调用方的用户名、显示名、动作权限、设备作用域与客户端标识。"""
    return MeView(
        username=current["username"],
        name=current["name"],
        scopes=current["scopes"],
        device_scope=current["device_scope"],
        client_id=current["client_id"],
    )


__all__: list[str] = ["router"]
