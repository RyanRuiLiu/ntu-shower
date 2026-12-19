"""认证授权域的对外契约。

`/api/v1` 下的 JSON 响应必须是具名模型（见 tests/test_api_contract.py），这里给出
形状而不是在路由里直接拼字典。账号与凭据由 Casdoor 管理；项目成员、角色与设备
范围由项目 SQLite 保存并经 OPA 判定。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class DeviceScopeView(BaseModel):
    """成员设备范围：全部设备或显式设备集合。"""

    all_devices: bool = False
    device_ids: list[str] = Field(default_factory=list)


class MeView(BaseModel):
    """调用方自身视图：身份、项目角色、权限集合与设备范围。"""

    subject: str
    subject_type: Literal["user", "application"]
    username: str
    name: str
    roles: list[str]
    permissions: list[str]
    device_scope: list[str]
    client_id: str | None = Field(description="OAuth 2.0 客户端标识（azp）；管理台会话通道为 null")


class BackchannelLogoutResult(BaseModel):
    """OIDC Back-Channel Logout 的受理回执。"""

    status: Literal["ok"]


class PermissionView(BaseModel):
    """项目权限目录条目。"""

    key: str
    resource_type: str
    action: str
    label: str
    device_bound: bool


class RoleView(BaseModel):
    """项目角色及其权限键。"""

    id: int
    name: str
    description: str
    permissions: list[str]


class RoleInput(BaseModel):
    """新建或更新角色的请求体。"""

    name: str = Field(min_length=1, max_length=64)
    description: str = Field(default="", max_length=200)
    permissions: list[str] = Field(default_factory=list)


class DirectoryUserView(BaseModel):
    """Casdoor 用户目录条目；`id` 为稳定主体标识。"""

    id: str
    username: str
    name: str


class MemberView(BaseModel):
    """项目成员及其角色与设备范围。"""

    id: int
    subject_type: Literal["user", "application"]
    subject_id: str
    username: str
    name: str
    role_ids: list[int]
    roles: list[str]
    all_devices: bool
    device_ids: list[str]


class MemberCreateInput(BaseModel):
    """新增项目成员。"""

    subject_type: Literal["user", "application"]
    subject_id: str = Field(min_length=1, max_length=128)
    username: str = Field(min_length=1, max_length=64)
    name: str = Field(default="", max_length=64)
    role_ids: list[int] = Field(default_factory=list)
    device_scope: DeviceScopeView = Field(default_factory=DeviceScopeView)


class MemberUpdateInput(BaseModel):
    """更新成员角色与设备范围。"""

    role_ids: list[int] = Field(default_factory=list)
    device_scope: DeviceScopeView = Field(default_factory=DeviceScopeView)


__all__: list[str] = [
    "BackchannelLogoutResult",
    "DeviceScopeView",
    "DirectoryUserView",
    "MeView",
    "MemberCreateInput",
    "MemberUpdateInput",
    "MemberView",
    "PermissionView",
    "RoleInput",
    "RoleView",
]
