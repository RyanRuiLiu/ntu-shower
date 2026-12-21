"""项目授权权限目录。

每个权限是资源类型与动作的组合，由 OPA 策略判定；OAuth scope 不再承载业务权限。
请求资源是否受设备范围约束由路由显式声明的资源范围决定，不写入权限目录。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum


class Permission(StrEnum):
    """项目内可授予的权限标识，格式为 ``资源类型:动作``。"""

    SESSION_WRITE = "session:write"
    SESSION_RELEASE = "session:release"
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
    label: str

    @property
    def key(self) -> str:
        return self.permission.value


def _definition(permission: Permission, *, label: str) -> PermissionDefinition:
    resource_type, action = permission.value.split(":", 1)
    return PermissionDefinition(
        permission=permission,
        resource_type=resource_type,
        action=action,
        label=label,
    )


PERMISSION_DEFINITIONS: dict[Permission, PermissionDefinition] = {
    Permission.SESSION_WRITE: _definition(
        Permission.SESSION_WRITE,
        label="操作洗浴会话（分配与结算）",
    ),
    Permission.SESSION_RELEASE: _definition(
        Permission.SESSION_RELEASE,
        label="释放被占用喷头",
    ),
    Permission.DEVICE_READ: _definition(
        Permission.DEVICE_READ,
        label="查看设备档案与日志",
    ),
    Permission.DEVICE_WRITE: _definition(
        Permission.DEVICE_WRITE,
        label="修改设备并执行远程操作",
    ),
    Permission.DEVICE_PHOTO: _definition(
        Permission.DEVICE_PHOTO,
        label="拍摄设备照片",
    ),
    Permission.CONFIG_READ: _definition(
        Permission.CONFIG_READ,
        label="查看配置",
    ),
    Permission.CONFIG_WRITE: _definition(
        Permission.CONFIG_WRITE,
        label="修改配置",
    ),
    Permission.FREELIST_READ: _definition(
        Permission.FREELIST_READ,
        label="查看免费名单",
    ),
    Permission.FREELIST_WRITE: _definition(
        Permission.FREELIST_WRITE,
        label="修改免费名单",
    ),
    Permission.OTA_READ: _definition(
        Permission.OTA_READ,
        label="查看发布与安装记录",
    ),
    Permission.OTA_WRITE: _definition(
        Permission.OTA_WRITE,
        label="管理升级发布",
    ),
    Permission.BRIDGE_WRITE: _definition(
        Permission.BRIDGE_WRITE,
        label="管理 ADB 调试通道",
    ),
    Permission.WATER_READ: _definition(
        Permission.WATER_READ,
        label="查看水控板状态",
    ),
    Permission.WATER_WRITE: _definition(
        Permission.WATER_WRITE,
        label="水控板直控",
    ),
    Permission.JOB_READ: _definition(
        Permission.JOB_READ,
        label="查看后台任务状态",
    ),
    Permission.AUDIT_READ: _definition(
        Permission.AUDIT_READ,
        label="查看审计记录",
    ),
    Permission.ACCESS_READ: _definition(
        Permission.ACCESS_READ,
        label="查看成员与权限",
    ),
    Permission.ACCESS_WRITE: _definition(
        Permission.ACCESS_WRITE,
        label="管理成员与权限",
    ),
}

PERMISSIONS_BY_KEY: dict[str, PermissionDefinition] = {
    definition.key: definition for definition in PERMISSION_DEFINITIONS.values()
}

ALL_PERMISSIONS: tuple[Permission, ...] = tuple(PERMISSION_DEFINITIONS)
ALL_PERMISSION_KEYS: tuple[str, ...] = tuple(permission.value for permission in ALL_PERMISSIONS)

_ACTION_ORDER = ("assign", "settle", "release", "photo")
_ACTION_PERMISSIONS = {
    "assign": Permission.SESSION_WRITE,
    "settle": Permission.SESSION_WRITE,
    "release": Permission.SESSION_RELEASE,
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
    """按权限集合计算设备界面动作提示；实际授权由 OPA 判定。"""
    granted = set(permissions)
    return [action for action in _ACTION_ORDER if _ACTION_PERMISSIONS[action].value in granted]
