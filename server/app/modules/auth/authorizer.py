"""Open Policy Agent（OPA）Data API 客户端：唯一授权决策入口。"""

from __future__ import annotations

from typing import Any, cast

import httpx2

from app.core.config import settings

#: 策略包 `ntu_shower.authz` 的唯一决策规则 `allow`。
OPA_DECISION_PATH = "/v1/data/ntu_shower/authz/allow"
_HTTP_TIMEOUT_S = 5.0


class AuthorizationUnavailableError(Exception):
    """OPA 不可用、超时或响应不符合授权决策协议。"""


class OPAClient:
    """调用 OPA Data API 并校验响应为布尔决策。"""

    def __init__(
        self,
        *,
        base_url: str,
        transport: httpx2.BaseTransport | None = None,
        timeout_s: float = _HTTP_TIMEOUT_S,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._transport = transport
        self._timeout_s = timeout_s

    def allow(self, input_doc: dict[str, Any]) -> bool:
        if not self.base_url:
            msg = "OPA_URL 未配置"
            raise AuthorizationUnavailableError(msg)
        url = f"{self.base_url}{OPA_DECISION_PATH}"
        try:
            with httpx2.Client(
                timeout=self._timeout_s,
                transport=self._transport,
                follow_redirects=False,
            ) as client:
                response = client.post(url, json={"input": input_doc})
                response.raise_for_status()
                payload = response.json()
        except (httpx2.HTTPError, ValueError) as exc:
            msg = f"无法获取 OPA 授权决策：{url}"
            raise AuthorizationUnavailableError(msg) from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("result"), bool):
            msg = f"OPA 授权决策响应格式无效：{url}"
            raise AuthorizationUnavailableError(msg)
        return cast(bool, payload["result"])


_client: OPAClient | None = None


def get_opa_client() -> OPAClient:
    """返回进程内共享的 OPA 客户端；基址来自 OPA_URL。"""
    global _client
    if _client is None:
        _client = OPAClient(base_url=settings.opa_url)
    return _client


__all__ = [
    "OPA_DECISION_PATH",
    "AuthorizationUnavailableError",
    "OPAClient",
    "get_opa_client",
]
