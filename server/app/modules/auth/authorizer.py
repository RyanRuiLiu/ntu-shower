"""Casdoor 权限判定客户端。

管理台会话的权限不再依赖 OIDC `groups` 声明，而是按 Casdoor Roles + Permissions
调用 `/api/enforce` 判定；每个动作 scope 对应组织内一个项目前缀 Permission，
资源为 `PROJECT_RESOURCE`，动作为 scope 值。Casdoor 不可用或响应异常时抛出
`AuthorizationUnavailableError`，由调用方按默认拒绝处理。
"""

from __future__ import annotations

import threading
from typing import Any, cast

import httpx2

from app.core.config import settings
from app.modules.auth.permissions import (
    ACTION_SCOPES,
    PROJECT_RESOURCE,
    Scope,
    collapse_scopes,
    scope_permission_name,
)

_HTTP_TIMEOUT_S = 10.0
_ACTION_VALUES = frozenset(scope.value for scope in ACTION_SCOPES)


class AuthorizationUnavailableError(Exception):
    """无法通过 Casdoor 权限接口取得有效判定结果。"""


class CasdoorAuthorizer:
    """通过 Casdoor `/api/enforce` 查询主体对项目动作的授权结果。"""

    def __init__(
        self,
        *,
        issuer: str,
        client_id: str,
        client_secret: str,
        resource: str = PROJECT_RESOURCE,
        transport: httpx2.BaseTransport | None = None,
        timeout_s: float = _HTTP_TIMEOUT_S,
    ) -> None:
        self.issuer = issuer.strip().rstrip("/")
        self.client_id = client_id
        self.client_secret = client_secret
        self.resource = resource
        self._timeout_s = timeout_s
        self._transport = transport

    def _client(self) -> httpx2.Client:
        return httpx2.Client(timeout=self._timeout_s, transport=self._transport, follow_redirects=False)

    def _enforce(self, client: httpx2.Client, subject: str, scope: str) -> bool:
        owner, separator, username = subject.partition("/")
        if not separator or not owner or not username or "/" in username:
            return False
        if scope not in _ACTION_VALUES:
            return False
        permission_id = f"{owner}/{scope_permission_name(scope)}"
        url = f"{self.issuer}/api/enforce"
        try:
            response = client.post(
                url,
                params={"permissionId": permission_id},
                auth=(self.client_id, self.client_secret),
                json=[subject, self.resource, scope],
            )
            response.raise_for_status()
            payload = cast(Any, response.json())
        except (httpx2.HTTPError, ValueError) as exc:
            msg = f"无法调用 Casdoor 权限接口：{permission_id}"
            raise AuthorizationUnavailableError(msg) from exc
        if not isinstance(payload, dict) or payload.get("status") != "ok":
            msg = f"Casdoor 权限接口返回错误：{permission_id}"
            raise AuthorizationUnavailableError(msg)
        data = payload.get("data")
        if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], bool):
            msg = f"Casdoor 权限接口响应格式无效：{permission_id}"
            raise AuthorizationUnavailableError(msg)
        return data[0]

    def is_allowed(self, subject: str, scope: str) -> bool:
        """判断主体是否拥有指定动作 scope；非法主体或非法 scope 默认拒绝。"""
        if scope not in _ACTION_VALUES:
            return False
        with self._client() as client:
            return self._enforce(client, subject, scope)

    def allowed_scopes(self, subject: str) -> tuple[list[str], list[str]]:
        """解析主体在项目内的全部有效 scope 与设备作用域。

        全部动作均授权时动作 scope 折叠为 `*`；存在任一动作权限即授予项目内全部
        设备作用域；无任何动作权限时两者均为空。
        """
        owner, separator, username = subject.partition("/")
        if not separator or not owner or not username or "/" in username:
            return [], []
        granted: set[str] = set()
        with self._client() as client:
            for scope in ACTION_SCOPES:
                if self._enforce(client, subject, scope.value):
                    granted.add(scope.value)
        scopes = collapse_scopes(granted)
        device_scope = [Scope.WILDCARD.value] if granted else []
        return scopes, device_scope


_authorizer_lock = threading.Lock()
_authorizer: CasdoorAuthorizer | None = None


def get_authorizer() -> CasdoorAuthorizer:
    """返回进程内共享的 Casdoor 权限判定客户端。"""
    global _authorizer
    with _authorizer_lock:
        if _authorizer is None:
            _authorizer = CasdoorAuthorizer(
                issuer=settings.oidc_issuer,
                client_id=settings.oidc_client_id,
                client_secret=settings.oidc_client_secret,
            )
        return _authorizer


__all__: list[str] = [
    "AuthorizationUnavailableError",
    "CasdoorAuthorizer",
    "get_authorizer",
]
