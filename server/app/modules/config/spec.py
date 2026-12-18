"""远程配置的规格登记表：定义每个配置键的类型、范围、归属与说明。

配置键的类型、范围与归属在此登记为可供程序读取的数据：服务端据此校验入参，
客户端据此渲染控件，前端不另行维护配置键清单。

scope=DEVICE 的键下发至设备，设备端 RuntimeConfig 为其消费者；两端键集合
由 tests/test_config_spec.py 核对，防止单端漂移。
"""

import re
from dataclasses import dataclass
from enum import StrEnum


class ConfigKind(StrEnum):
    """取值类型。

    `StrEnum`（Python 3.11+）：成员值即字符串值，登记表下发与校验均按字符串值处理。
    """

    INT = "int"
    BOOL = "bool"
    TEXT_MAP = "text_map"
    """字符串到字符串的映射，当前仅用于后台任务名单（学号与密码）。"""


# `HH:MM` 的唯一来源：配置校验与设备开关机时刻上报共用同一格式。
# 锚定形式同时用于 re.fullmatch 与 Pydantic Field(pattern=)。
TIME_PATTERN = r"^([01]\d|2[0-3]):([0-5]\d)$"
_TIME_RE = re.compile(TIME_PATTERN)


def parse_time(value: str) -> int | None:
    """将 `HH:MM` 解析为自 0 点起的分钟数；格式无效时返回 None。"""
    matched = _TIME_RE.fullmatch(value)
    if matched is None:
        return None
    return int(matched.group(1)) * 60 + int(matched.group(2))


class ConfigScope(StrEnum):
    """归属：配置键由哪一端消费。"""

    DEVICE = "device"
    """下发至设备，由设备端 RuntimeConfig 应用。"""

    SERVER = "server"
    """仅服务端使用，不下发至设备。"""


@dataclass(frozen=True)
class ConfigSpec:
    """单个配置键的完整规格。

    `minimum`、`maximum` 仅对 `ConfigKind.INT` 有效，其他类型为 None。
    `group` 为界面分组（配置页按分组渲染卡片），取值见 [GROUPS]；分组属于
    `SECTIONS` 之一（基础能力或拓展功能）。
    """

    key: str
    kind: ConfigKind
    scope: ConfigScope
    default: int | bool | str | dict[str, str]
    title: str
    description: str = ""
    minimum: int | None = None
    maximum: int | None = None
    unit: str = ""
    group: str = "misc"


@dataclass(frozen=True)
class GroupSpec:
    """界面分组的规格：键名、标题与所属分区。"""

    key: str
    title: str
    section: str


#: 分区清单：配置页的两个页签，按配置键的消费端划分，不按主题划分。
#: 服务端配置在服务器上运行，不下发至设备，也不按设备区分；设备配置下发至设备并支持单台覆盖。
#: 两者边界为 [ConfigScope]：**同一分组内的键必须属于同一 scope**，
#: 由 `tests/test_config_spec.py` 强制校验，不允许混合。服务端分区在前：后台任务为核心用途，
#: 设备侧配置用于支撑其长期运行。
SECTIONS: tuple[tuple[str, str], ...] = (
    ("server", "后台任务"),
    ("device", "设备下发"),
)

#: 界面分组清单：顺序即配置页卡片顺序。
#: 分组元数据仅在此定义一次，前端据此渲染卡片，不在其他位置硬编码配置键清单。
GROUPS: tuple[GroupSpec, ...] = (
    # ── 后台任务：在服务器上运行，不下发设备 ──
    GroupSpec("renew_wait", "预约续期", "server"),
    GroupSpec("renew_session", "会话续期", "server"),
    GroupSpec("auto_settle", "自动结算", "server"),
    GroupSpec("power", "延长服务时间", "server"),
    GroupSpec("server_clock", "自动校时", "server"),
    # ── 设备下发：会推到设备，支持单台覆盖 ──
    GroupSpec("automation", "自动化流程", "device"),
    GroupSpec("bath_db", "浴室 App 数据库", "device"),
)


DEVICE = ConfigScope.DEVICE
SERVER = ConfigScope.SERVER
BOOL = ConfigKind.BOOL
TEXT_MAP = ConfigKind.TEXT_MAP

#: 跨模块引用的配置键名。以字符串字面量分散在各消费方会导致配置漂移（登记表改名一处而
#: 消费方多处不一致），跨模块引用统一使用此处的常量。
HOLD_ENABLED_KEY = "hold_enabled"
HOLD_STUDENTS_KEY = "hold_students"
TIME_SYNC_ENABLED_KEY = "time_sync_enabled"


#: 全部配置键的规格。新增配置键时仅修改此处，服务端校验、客户端渲染与文档
#: 生成均由此派生。
CONFIG_SPECS: tuple[ConfigSpec, ...] = (
    ConfigSpec(
        "automation_trace_enabled",
        BOOL,
        DEVICE,
        False,
        "记录自动化耗时",
        "启用后，将分配与结算流程的分段耗时写入 /sdcard/ntu-shower/automation.log，"
        "可通过 device.exec 使用 cat 读取。默认关闭：每次记录需打开文件，长期开启会产生"
        "不必要的开销，该功能主要用于按需测量单轮流程耗时。",
        group="automation",
    ),
    # ── 浴室 App 数据库 ──
    ConfigSpec(
        "bath_db_archive_enabled",
        BOOL,
        DEVICE,
        True,
        "启用数据库归档",
        "浴室 App 的 bath.db 随会话持续增大，文件过大时会导致 App 明显卡顿。开启后，本程序每次"
        "启动时检查数据库大小，达到阈值后将其重命名归档（永久保留，归档文件不自动"
        "清理），浴室 App 下次打开原路径时自动创建新的空数据库。重命名不会影响运行中的 App"
        "（其持有的文件句柄随文件保留，实测无感知）；设备每晚断电重启，归档后次日必定"
        "使用新数据库。默认开启。",
        group="bath_db",
    ),
    # ── 后台任务（服务端侧）：一个功能一块，块内按"开关 → 阈值 → 名单"排 ──
    ConfigSpec(
        "renew_wait_enabled",
        BOOL,
        SERVER,
        False,
        "启用预约续期",
        "名单内学号的喷头完成分配后若一直未开阀，浴室 App 会在无水释放门槛到达时释放该喷头"
        "并结束本场会话。开启后，服务端在释放发生前结算并重新分配同一喷头，使这次分配得以保留；"
        "累计续期时长达到上限后不再续期",
        group="renew_wait",
    ),
    ConfigSpec(
        "renew_wait_students",
        TEXT_MAP,
        SERVER,
        {},  # 可变默认值：defaults() 每次返回新副本，勿在此就地修改
        "预约续期名单",
        "仅对名单内的学号执行预约续期，每行一条（格式：学号=密码）。留空表示不执行任何操作。"
        "凭证与该名单对应：同一学号启用两个功能时，需在两份名单中分别填写；"
        "四份名单各自完整、互不依赖，每份配置均可独立理解。",
        group="renew_wait",
    ),
    ConfigSpec(
        "renew_session_enabled",
        BOOL,
        SERVER,
        False,
        "启用会话续期",
        "名单内学号的会话处于淋浴中、且时长逼近浴室 App 的强制释放上限时，该场会话将被结束。"
        "开启后，服务端在分配满续期阈值时结算并重新分配同一喷头，使本次淋浴得以继续",
        group="renew_session",
    ),
    ConfigSpec(
        "renew_session_students",
        TEXT_MAP,
        SERVER,
        {},
        "会话续期名单",
        "仅对名单内的学号执行会话续期，每行一条（格式：学号=密码）。留空表示不执行任何操作。"
        "与预约续期相互独立，同一用户可仅启用其中一个功能。",
        group="renew_session",
    ),
    ConfigSpec(
        "auto_settle_enabled",
        BOOL,
        SERVER,
        False,
        "启用自动结算",
        "名单内学号的会话关阀后若长时间未再开阀，该喷头将持续处于占用状态。开启后，服务端"
        "在关阀满结算阈值时代为结算，使该喷头得以释放",
        group="auto_settle",
    ),
    ConfigSpec(
        "auto_settle_students",
        TEXT_MAP,
        SERVER,
        {},
        "自动结算名单",
        "仅对名单内的学号执行自动结算，每行一条（格式：学号=密码）。留空表示不执行任何操作。",
        group="auto_settle",
    ),
    ConfigSpec(
        "hold_enabled",
        BOOL,
        SERVER,
        False,
        "启用延长服务时间",
        "浴室 App 每日按平台下发的时刻关机，并在关机前释放全部喷头。开启后，名单内用户在"
        "仍被占用的夜晚，服务端按设备上报的计划自动施加 hold（钟面偏置与一次布防），"
        "使服务持续至平台关机时刻之后；也可在设备页对单台设备手动建立今晚 hold。全部时刻依据设备"
        "上报的平台计划自动适配，本配置项不设置固定时刻。",
        group="power",
    ),
    ConfigSpec(
        "hold_students",
        TEXT_MAP,
        SERVER,
        {},
        "延长服务时间名单",
        "仅当名单内学号仍有会话时自动 hold，每行一条（格式：学号=密码）。留空表示不执行任何操作。"
        "凭证与该名单对应：hold 施加后需将其重新分配至喷头，该操作需要密码；"
        "四份名单各自完整，每份配置均可独立理解。设备页的「今晚延长服务」不受该名单限制。",
        group="power",
    ),
    # ── 自动校时 ──
    ConfigSpec(
        "time_sync_enabled",
        BOOL,
        SERVER,
        False,
        "启用自动校时",
        "服务端每 30 秒检查一次设备时钟偏差，超过阈值时将设备时钟一次性写入准确时间（设备端随后按"
        "自身上报的计划重新布防 MCU）。设备没有 NTP，时钟依赖 RTC 维持并会产生漂移（实测可快"
        "约 1 小时）；需要开关机计划准确时应开启。以下情形不执行自动校时：hold 期间（偏差为有意"
        "设置）、设备上存在用户占用（校钟跳变会清空会话）、尚无偏差记录（无法判定）。设备页"
        "的「校正时间」为手动操作，不受该开关影响。默认关闭。",
        group="server_clock",
    ),
)

#: 键 → 规格，供 O(1) 查询。
SPECS_BY_KEY: dict[str, ConfigSpec] = {spec.key: spec for spec in CONFIG_SPECS}

#: 下发给设备的键（其默认值也是服务端侧合并的起点）。
DEVICE_KEYS: frozenset[str] = frozenset(spec.key for spec in CONFIG_SPECS if spec.scope is DEVICE)

#: 仅服务端使用的键。
SERVER_KEYS: frozenset[str] = frozenset(spec.key for spec in CONFIG_SPECS if spec.scope is SERVER)


def defaults() -> dict[str, int | bool | str | dict[str, str]]:
    """全部键的默认值。

    `renew_wait_students` 等三份名单的默认值是可变对象，每次调用返回新副本，
    避免调用方改动它而污染登记表。
    """
    return {spec.key: ({} if spec.kind is TEXT_MAP else spec.default) for spec in CONFIG_SPECS}
