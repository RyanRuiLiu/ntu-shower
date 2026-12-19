"""项目授权权限目录。

每个权限是资源类型与动作的组合，由 OPA 策略判定；OAuth scope 不再承载业务权限。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum


class Permission(StrEnum):
    """项目内可授予的权限标识，格式为 ``资源类型:动作``。"""

    SESSION_WRITE = "session:write"
    DEVICE_READ = "device:read"
    DEVICE_WRITE = "device:write"
    DEVICE_PHOTO = "device:photo"
    CONFIG_READ = "config:read"
    CONFIG_WRITE = "config:write"
    FREELIST_READ = "freelist:read"
    FREELIST_WRITE = "freelist:write"
    OTA_READ = "ota:read"
    OTA_WRITE = "ota:write"
    BRIDGE_WRITE = "bridge:write"
    WATER_READ = "water:read"
    WATER_WRITE = "water:write"
    JOB_READ = "job:read"
    AUDIT_READ = "audit:read"
    ACCESS_READ = "access:read"
    ACCESS_WRITE = "access:write"


@dataclass(frozen=True)
class PermissionDefinition:
    permission: Permission
    resource_type: str
    action: str
    device_bound: bool
    label: str

    @property
    def key(self) -> str:
        return self.permission.value


def _definition(
    permission: Permission,
    *,
    device_bound: bool,
    label: str,
) -> PermissionDefinition:
    resource_type, action = permission.value.split(":", 1)
    return PermissionDefinition(
        permission=permission,
        resource_type=resource_type,
        action=action,
        device_bound=device_bound,
        label=label,
    )


PERMISSION_DEFINITIONS: dict[Permission, PermissionDefinition] = {
    Permission.SESSION_WRITE: _definition(
        Permission.SESSION_WRITE,
        device_bound=True,
        label="操作洗浴会话（分配与结算）",
    ),
    Permission.DEVICE_READ: _definition(
        Permission.DEVICE_READ,
        device_bound=True,
        label="查看设备档案与日志",
    ),
    Permission.DEVICE_WRITE: _definition(
        Permission.DEVICE_WRITE,
        device_bound=True,
        label="修改设备并执行远程操作",
    ),
    Permission.DEVICE_PHOTO: _definition(
        Permission.DEVICE_PHOTO,
        device_bound=True,
        label="拍摄设备照片",
    ),
    Permission.CONFIG_READ: _definition(
        Permission.CONFIG_READ,
        device_bound=True,
        label="查看配置",
    ),
    Permission.CONFIG_WRITE: _definition(
        Permission.CONFIG_WRITE,
        device_bound=True,
        label="修改配置",
    ),
    Permission.FREELIST_READ: _definition(
        Permission.FREELIST_READ,
        device_bound=True,
        label="查看免费名单",
    ),
    Permission.FREELIST_WRITE: _definition(
        Permission.FREELIST_WRITE,
        device_bound=True,
        label="修改免费名单",
    ),
    Permission.OTA_READ: _definition(
        Permission.OTA_READ,
        device_bound=False,
        label="查看发布与安装记录",
    ),
    Permission.OTA_WRITE: _definition(
        Permission.OTA_WRITE,
        device_bound=False,
        label="管理升级发布",
    ),
    Permission.BRIDGE_WRITE: _definition(
        Permission.BRIDGE_WRITE,
        device_bound=True,
        label="管理 ADB 调试通道",
    ),
    Permission.WATER_READ: _definition(
        Permission.WATER_READ,
        device_bound=True,
        label="查看水控板状态",
    ),
    Permission.WATER_WRITE: _definition(
        Permission.WATER_WRITE,
        device_bound=True,
        label="水控板直控",
    ),
    Permission.JOB_READ: _definition(
        Permission.JOB_READ,
        device_bound=False,
        label="查看后台任务状态",
    ),
    Permission.AUDIT_READ: _definition(
        Permission.AUDIT_READ,
        device_bound=False,
        label="查看审计记录",
    ),
    Permission.ACCESS_READ: _definition(
        Permission.ACCESS_READ,
        device_bound=False,
        label="查看成员与权限",
    ),
    Permission.ACCESS_WRITE: _definition(
        Permission.ACCESS_WRITE,
        device_bound=False,
        label="管理成员与权限",
    ),
}

PERMISSIONS_BY_KEY: dict[str, PermissionDefinition] = {
    definition.key: definition for definition in PERMISSION_DEFINITIONS.values()
}

ALL_PERMISSIONS: tuple[Permission, ...] = tuple(PERMISSION_DEFINITIONS)

_ACTION_ORDER = ("assign", "settle", "photo")
_ACTION_PERMISSIONS = {
    "assign": Permission.SESSION_WRITE,
    "settle": Permission.SESSION_WRITE,
    "photo": Permission.DEVICE_PHOTO,
}


def get_definition(permission: Permission | str) -> PermissionDefinition:
    key = permission.value if isinstance(permission, Permission) else permission
    try:
        return PERMISSIONS_BY_KEY[key]
    except KeyError as exc:
        msg = f"未知权限：{key}"
        raise ValueError(msg) from exc


def parse_permission(key: str) -> tuple[str, str] | None:
    definition = PERMISSIONS_BY_KEY.get(key)
    if definition is None:
        return None
    return definition.resource_type, definition.action


def allowed_actions(permissions: Iterable[str]) -> list[str]:
    """按权限集合计算界面动作提示；仅用于展示，实际授权由 OPA 判定。"""
    granted = set(permissions)
    return [action for action in _ACTION_ORDER if _ACTION_PERMISSIONS[action].value in granted]
