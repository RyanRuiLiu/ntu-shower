"""Casdoor 用户目录查询客户端：仅用于管理台搜索并选择 Casdoor 用户。

业务授权事实保存在项目 SQLite；本客户端不调用 Casdoor Role、Permission 或 enforce 接口。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, cast

import httpx2

from app.core.config import settings

_HTTP_TIMEOUT_S = 10.0
_MAX_RESULTS = 20
#: Casdoor `/api/get-users` 单次仅支持一个字段模糊过滤，按用户可见字段分别查询后合并。
_SEARCH_FIELDS = ("name", "displayName", "email")


class DirectoryUnavailableError(Exception):
    """Casdoor 用户目录不可用或响应格式无效。"""


@dataclass(frozen=True)
class DirectoryUser:
    """Casdoor 用户目录条目；`id` 即项目授权主体标识。"""

    id: str
    username: str
    name: str


class CasdoorDirectory:
    """通过 Casdoor 官方 `/api/get-users` 接口按组织搜索用户。"""

    def __init__(
        self,
        *,
        issuer: str,
        client_id: str,
        client_secret: str,
        organization: str,
        transport: httpx2.BaseTransport | None = None,
        timeout_s: float = _HTTP_TIMEOUT_S,
    ) -> None:
        self.issuer = issuer.rstrip("/")
        self.client_id = client_id
        self.client_secret = client_secret
        self.organization = organization
        self._transport = transport
        self._timeout_s = timeout_s

    def search_users(self, keyword: str) -> list[DirectoryUser]:
        clean_keyword = keyword.strip()
        if not clean_keyword:
            return []
        if not self.issuer or not self.client_id or not self.client_secret or not self.organization:
            msg = "Casdoor 用户目录配置不完整"
            raise DirectoryUnavailableError(msg)
        url = f"{self.issuer}/api/get-users"
        users: dict[str, DirectoryUser] = {}
        try:
            with httpx2.Client(
                timeout=self._timeout_s,
                transport=self._transport,
                follow_redirects=False,
                auth=(self.client_id, self.client_secret),
            ) as client:
                for field in _SEARCH_FIELDS:
                    response = client.get(
                        url,
                        params={
                            "owner": self.organization,
                            "p": 1,
                            "pageSize": _MAX_RESULTS,
                            "field": field,
                            "value": clean_keyword,
                        },
                    )
                    response.raise_for_status()
                    payload = response.json()
                    if not isinstance(payload, dict):
                        msg = "Casdoor 用户目录响应不是 JSON 对象"
                        raise DirectoryUnavailableError(msg)
                    data = cast(dict[str, Any], payload)
                    if data.get("status") != "ok" or not isinstance(data.get("data"), list):
                        msg = str(data.get("msg") or "Casdoor 用户目录响应无效")
                        raise DirectoryUnavailableError(msg)
                    for item in cast(list[Any], data["data"]):
                        if not isinstance(item, dict):
                            continue
                        raw_id = item.get("id")
                        raw_name = item.get("name")
                        if not isinstance(raw_id, str) or not raw_id or not isinstance(raw_name, str) or not raw_name:
                            continue
                        raw_display = item.get("displayName")
                        display_name = raw_display if isinstance(raw_display, str) and raw_display else raw_name
                        users.setdefault(raw_id, DirectoryUser(id=raw_id, username=raw_name, name=display_name))
        except (httpx2.HTTPError, ValueError) as exc:
            msg = f"无法查询 Casdoor 用户目录：{url}"
            raise DirectoryUnavailableError(msg) from exc
        return list(users.values())[:_MAX_RESULTS]


_directory: CasdoorDirectory | None = None


def get_casdoor_directory() -> CasdoorDirectory:
    """返回进程内共享的 Casdoor 用户目录客户端。"""
    global _directory
    if _directory is None:
        _directory = CasdoorDirectory(
            issuer=settings.oidc_issuer,
            client_id=settings.oidc_client_id,
            client_secret=settings.oidc_client_secret,
            organization=settings.casdoor_organization,
        )
    return _directory


__all__ = [
    "CasdoorDirectory",
    "DirectoryUnavailableError",
    "DirectoryUser",
    "get_casdoor_directory",
]
