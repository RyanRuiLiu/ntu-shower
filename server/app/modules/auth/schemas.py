"""认证授权域的对外契约。

`/api/v1` 下的 JSON 响应必须是具名模型（见 tests/test_api_contract.py），这里给出
形状而不是在路由里直接拼字典。账号与凭据由 Casdoor 管理，本域只暴露调用方身份
视图与 OIDC 注销回执。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class MeView(BaseModel):
    """调用方自身视图：账号身份与权限集合（任意已认证调用方）。"""

    username: str
    name: str
    scopes: list[str]
    device_scope: list[str]
    client_id: str | None = Field(description="OAuth 2.0 客户端标识（azp）；管理台会话通道为 null")


class BackchannelLogoutResult(BaseModel):
    """OIDC Back-Channel Logout 的受理回执。"""

    status: Literal["ok"]


__all__: list[str] = ["BackchannelLogoutResult", "MeView"]
