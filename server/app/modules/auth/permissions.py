"""权限字典：Casdoor 权限动作、项目资源与设备作用域。

动作 scope 采用 `resource:action` 形式；设备作用域采用 `device:*` 或
`device:<device_id>`，与动作 scope 共同置于令牌的 `scope` 声明。`*` 通配全部动作。
管理台会话通过 Casdoor Roles + Permissions（`/api/enforce`）判定项目权限；
令牌通道使用 access token 的 `scope` 声明。群组不参与业务权限判定。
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

#: 具体动作 scope（按 Scope 定义顺序），不含通配值 `*`。
ACTION_SCOPES: tuple[Scope, ...] = tuple(scope for scope in Scope if scope is not Scope.WILDCARD)

#: 设备作用域 scope 前缀与通配值；通配值授予全部设备。
DEVICE_SCOPE_PREFIX = "device:"
DEVICE_WILDCARD = f"{DEVICE_SCOPE_PREFIX}*"

#: `ntu-shower` 在 Casdoor 权限资源中的项目标识。
PROJECT_RESOURCE = "ntu-shower"

#: `ntu-shower` 管理员职责角色名；成员关系由 Casdoor Role 维护。
ADMIN_ROLE = "ntu-shower-admin"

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


def scope_permission_name(scope: str) -> str:
    """动作 scope 对应的 Casdoor Permission 名称（组织内唯一）。

    每个动作独立对应一个 Casdoor Permission；项目前缀保证同一组织内多项目隔离。
    """
    return f"{PROJECT_RESOURCE}-{scope.replace(':', '-')}"


def collapse_scopes(granted: set[str]) -> list[str]:
    """把已授予的具体动作集合整理为对外 scope 列表。

    全部动作均已授予时折叠为 `*`；否则按 Scope 定义顺序返回。
    """
    action_values = {scope.value for scope in ACTION_SCOPES}
    granted_actions = granted & action_values
    if granted_actions == action_values:
        return [Scope.WILDCARD.value]
    return [scope.value for scope in ACTION_SCOPES if scope.value in granted_actions]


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
    "ACTION_SCOPES",
    "ADMIN_ROLE",
    "ALL_SCOPES",
    "DEVICE_SCOPE_PREFIX",
    "DEVICE_WILDCARD",
    "PROJECT_RESOURCE",
    "SCOPE_ACTIONS",
    "SCOPE_LABELS",
    "Scope",
    "allowed_actions",
    "collapse_scopes",
    "parse_scope_claim",
    "scope_permission_name",
    "scopes_satisfied",
]
