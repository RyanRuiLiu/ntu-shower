"""权限字典：Casdoor 令牌 scope 语义与项目用户组映射。

动作 scope 采用 `resource:action` 形式；设备作用域采用 `device:*` 或
`device:<device_id>`，与动作 scope 共同置于令牌的 `scope` 声明。`*` 通配全部动作。
管理台会话按 Casdoor `groups` 声明叠加映射权限；未列入映射的用户组不授予业务权限。
"""

from enum import StrEnum


class Scope(StrEnum):
    """可授予的动作 scope；成员值用于 OpenAPI 与 Casdoor 应用配置。"""

    SESSIONS_WRITE = "sessions:write"
    """分配 / 结算喷头（外部业务调用的主入口）。"""

    DEVICES_READ = "devices:read"
    """设备运维档案与日志的只读面。"""

    DEVICES_PHOTO = "devices:photo"
    """摄像头拍照。"""

    DEVICES_WRITE = "devices:write"
    """设备档案、信任位与全部远程操作（exec、截图、重启、界面注入）。"""

    CONFIG_READ = "config:read"
    """全局与设备配置的只读面。"""

    CONFIG_WRITE = "config:write"
    """修改全局与设备配置。"""

    FREELIST_READ = "freelist:read"
    """免费名单的只读面（设备上的那份，经命令现读）。"""

    FREELIST_WRITE = "freelist:write"
    """免费名单的完整写回。"""

    OTA_READ = "ota:read"
    """发布清单与逐设备安装记录的只读面。"""

    OTA_WRITE = "ota:write"
    """发布、下架与重推升级。"""

    BRIDGE_WRITE = "bridge:write"
    """ADB 调试通道的开、关与状态（状态读随写位，通道管理是一件事）。"""

    WATER_READ = "water:read"
    """水控板状态的只读面。"""

    WATER_WRITE = "water:write"
    """水控板直控开关。"""

    JOBS_READ = "jobs:read"
    """后台任务看板。"""

    AUDIT_READ = "audit:read"
    """审计查询（调用、命令、任务记录）。"""

    WILDCARD = "*"
    """全部权限（all actions）。"""


ALL_SCOPES: frozenset[str] = frozenset(scope.value for scope in Scope)

#: 设备作用域 scope 前缀与通配值；通配值授予全部设备。
DEVICE_SCOPE_PREFIX = "device:"
DEVICE_WILDCARD = f"{DEVICE_SCOPE_PREFIX}*"

#: `ntu-shower` 项目的管理员 Casdoor 用户组名。
ADMIN_GROUP = "ntu-shower-admin"

#: 授予分配与结算权限的 Casdoor 用户组名。
SESSIONS_GROUP = "ntu-shower-sessions"

#: 授予水控读写权限的 Casdoor 用户组名。
WATER_GROUP = "ntu-shower-water"

_GROUP_SCOPES: dict[str, frozenset[str]] = {
    SESSIONS_GROUP: frozenset({Scope.SESSIONS_WRITE.value}),
    WATER_GROUP: frozenset({Scope.WATER_READ.value, Scope.WATER_WRITE.value}),
}

#: scope → 中文标签（OpenAPI 与 Casdoor 应用配置的说明来源）。
SCOPE_LABELS: dict[str, str] = {
    Scope.SESSIONS_WRITE: "会话操作（分配/结算）",
    Scope.DEVICES_READ: "设备档案与日志（读）",
    Scope.DEVICES_PHOTO: "摄像头拍照",
    Scope.DEVICES_WRITE: "设备管理（档案/远程操作）",
    Scope.CONFIG_READ: "配置（读）",
    Scope.CONFIG_WRITE: "配置（写）",
    Scope.FREELIST_READ: "免费名单（读）",
    Scope.FREELIST_WRITE: "免费名单（写）",
    Scope.OTA_READ: "发布与安装记录（读）",
    Scope.OTA_WRITE: "升级发布",
    Scope.BRIDGE_WRITE: "ADB 调试通道",
    Scope.WATER_READ: "水控板（读）",
    Scope.WATER_WRITE: "水控板直控",
    Scope.JOBS_READ: "后台任务看板",
    Scope.AUDIT_READ: "审计查询",
    Scope.WILDCARD: "全部权限",
}

#: scope → 用户面动作（GET /devices 的 actions 字段唯一来源）。
SCOPE_ACTIONS: dict[str, tuple[str, ...]] = {
    Scope.SESSIONS_WRITE: ("assign", "settle"),
    Scope.DEVICES_PHOTO: ("photo",),
}


def allowed_actions(scopes: list[str]) -> list[str]:
    """由 scope 集合推导用户面动作列表；`*` 映射到全部用户动作。"""
    if Scope.WILDCARD in scopes:
        actions: list[str] = []
        for scope_values in SCOPE_ACTIONS.values():
            actions.extend(scope_values)
        return actions
    actions = []
    for scope in Scope:
        if scope.value in scopes:
            actions.extend(SCOPE_ACTIONS.get(scope, ()))
    return actions


def session_scopes_for_groups(groups: list[str]) -> tuple[list[str], list[str]]:
    """将 Casdoor `groups` 声明映射为管理台会话的动作 scope 与设备作用域。

    多个用户组的 Scope 叠加；`ntu-shower-admin` 授予通配动作权限与设备作用域，
    其他已映射组授予对应业务 Scope 与全部设备作用域；未映射组不授予业务权限。
    """
    if ADMIN_GROUP in groups:
        return [Scope.WILDCARD.value], [Scope.WILDCARD.value]
    granted: set[str] = set()
    for group in groups:
        granted.update(_GROUP_SCOPES.get(group, frozenset()))
    scopes: list[str] = [
        scope.value for scope in Scope if scope.value != Scope.WILDCARD.value and scope.value in granted
    ]
    device_scope = [Scope.WILDCARD.value] if scopes else []
    return scopes, device_scope


def parse_scope_claim(raw: str) -> tuple[list[str], list[str]]:
    """将令牌 `scope` 声明解析为动作 scope 列表与设备作用域列表。

    未识别的 scope（如 `openid`、`profile`）忽略；`*` 与 `device:*` 分别表示
    通配全部动作与全部设备。
    """
    claimed = raw.split()
    scopes: list[str]
    if Scope.WILDCARD in claimed:
        scopes = [Scope.WILDCARD.value]
    else:
        scopes = [scope.value for scope in Scope if scope.value != Scope.WILDCARD and scope.value in claimed]
    device_scope: list[str] = []
    if DEVICE_WILDCARD in claimed:
        device_scope = [Scope.WILDCARD]
    else:
        for item in claimed:
            if item.startswith(DEVICE_SCOPE_PREFIX):
                device_id = item[len(DEVICE_SCOPE_PREFIX) :]
                if device_id and device_id not in device_scope:
                    device_scope.append(device_id)
    return scopes, device_scope


def scopes_satisfied(granted: list[str], required: list[str]) -> bool:
    """所需 scopes 是否全部已授予；`*` 通配全部。"""
    if Scope.WILDCARD in granted:
        return True
    return all(scope in granted for scope in required)


__all__: list[str] = [
    "ADMIN_GROUP",
    "ALL_SCOPES",
    "DEVICE_SCOPE_PREFIX",
    "DEVICE_WILDCARD",
    "SCOPE_ACTIONS",
    "SCOPE_LABELS",
    "SESSIONS_GROUP",
    "WATER_GROUP",
    "Scope",
    "allowed_actions",
    "parse_scope_claim",
    "scopes_satisfied",
    "session_scopes_for_groups",
]
