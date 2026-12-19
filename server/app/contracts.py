"""共享视图契约：持久化层与业务模块共同消费的数据形状。

这些 TypedDict 只描述"一行记录有哪些字段"或"一次交互的结果"，不含业务规则。
它们不属于任何单个业务模块：生产方按这个形状返回，消费方按这个形状消费。放在
共享层，两边的导入方向都指向这里，避免模块之间互相导入对方的 API 契约。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from typing_extensions import TypedDict

from app.core.protocol import JsonObject


class DoorState(StrEnum):
    """喷头的派生状态，由服务端从 4 个原始整数派生（规则见 doors.service.derive_state）。"""

    FREE = "free"
    WAITING = "waiting"
    BATHING = "bathing"
    PAUSED = "paused"
    SELECTED = "selected"
    REPAIR = "repair"
    DISABLED = "disabled"


#: 占用中的状态（有人），用于后台任务与自动结算判断。
OCCUPIED_STATES = frozenset({DoorState.WAITING, DoorState.BATHING, DoorState.PAUSED})

#: 可以被分配的状态。允许 SELECTED：选中但无人占用，且会自行消失。
ASSIGNABLE_STATES = frozenset({DoorState.FREE, DoorState.SELECTED})


class AuthMethod(StrEnum):
    """请求使用的认证方式，与 api_calls.auth_method 对应。

    与授权主体类型（`SubjectType`）和 OAuth 客户端（`client_id`）互相独立：
    网页会话、OAuth Bearer、设备注册 claim、OIDC 登录回调与后端注销令牌各成一种方式。
    """

    SESSION = "session"
    BEARER = "bearer"
    DEVICE_ENROLLMENT = "device_enrollment"
    AUTHORIZATION_CODE = "authorization_code"
    LOGOUT_TOKEN = "logout_token"
    NONE = "none"


class SubjectType(StrEnum):
    """项目授权主体类型，与 project_members.subject_type 和 api_calls.subject_type 对应。"""

    USER = "user"
    APPLICATION = "application"


@dataclass(frozen=True)
class Authentication:
    """一次请求的认证结果；认证层写入 ASGI scope，审计与调用方构造读取同一对象。

    主体字段只在认证成功后填写；无效凭据保留尝试的认证方式与凭据摘要，主体与
    `client_id` 留空。OAuth 应用主体没有独立于 `client_id` 的身份。
    """

    auth_method: AuthMethod
    credential_hash: str | None = None
    subject_type: SubjectType | None = None
    subject_id: str | None = None
    username: str | None = None
    name: str | None = None
    client_id: str | None = None

    def __post_init__(self) -> None:
        if (self.subject_type is None) != (self.subject_id is None):
            msg = "subject_type 与 subject_id 必须同时存在或同时为空"
            raise ValueError(msg)
        if self.subject_type is not None and self.client_id is None:
            msg = "已认证主体必须带 OAuth 客户端标识"
            raise ValueError(msg)
        if self.subject_type is SubjectType.APPLICATION and self.subject_id != self.client_id:
            msg = "Application 主体的 subject_id 必须等于 client_id"
            raise ValueError(msg)
        if self.subject_type is not None and not self.username:
            msg = "已认证主体必须带用户名快照"
            raise ValueError(msg)


class LinkEvent(StrEnum):
    """设备链路事件。"""

    ONLINE = "online"
    OFFLINE = "offline"


class HoldSource(StrEnum):
    """一次 hold 的来源：运维手动触发，还是名单占用触发的自动化。

    语义与取值同恒温器行业的 Hold 体系（Honeywell 手动 hold / 程序自动过渡）：
    两种来源共用同一条状态机与同一条恢复路径，来源只进审计与看板。
    """

    MANUAL = "manual"
    AUTOMATED = "automated"


class DeviceLogKind(StrEnum):
    """设备上送日志的种类。"""

    DEVICE = "device"
    CRASH = "crash"
    OTA = "ota"


class AssignedSource(StrEnum):
    """会话起点的来源：观测到的，还是推算出来的。"""

    OBSERVED = "observed"
    INFERRED = "inferred"


class ObservedSpan(StrEnum):
    """会话观测的连续性。"""

    CONTINUOUS = "continuous"
    GAP = "gap"


class SegmentSource(StrEnum):
    """段长的来源。"""

    MEASURED = "measured"
    OBSERVED = "observed"
    CAPPED = "capped"
    DERIVED = "derived"


class JobOutcome(StrEnum):
    """后台任务的执行结果。

    取值与 scheduler 的日志事件名后缀同一套（`job.<它>`）：
    日志与审计表两边不分叉。
    """

    SETTLED = "settled"
    ASSIGNED = "assigned"
    SETTLE_FAILED = "settle-failed"
    ASSIGN_WAITING = "assign-waiting"
    ASSIGN_FAILED = "assign-failed"
    ASSIGN_EXPIRED = "assign-expired"
    SKIPPED = "skipped"
    FAILED = "failed"
    REJECTED = "rejected"
    NO_PASSWORD = "no-password"
    NOT_APPLICABLE = "not-applicable"
    #: 电源计划域（power）的终局：hold 的施加与恢复、重分配。取值即该域日志事件名
    #: 后缀（`power.<它>`），日志与审计表两边不分叉。hold/resume 取恒温器行业词
    #: （Hold Until / Resume Schedule）。
    HOLD_APPLIED = "hold-applied"
    HOLD_FAILED = "hold-failed"
    REASSIGNED = "reassigned"
    REASSIGN_FAILED = "reassign-failed"
    RESUMED = "resumed"
    RESUME_FAILED = "resume-failed"


class CommandStatus(StrEnum):
    """命令结果状态，与 core.outcomes.VALUES 必须完全一致。

    取值定义在 `core/outcomes.py`（它是跨端契约的唯一来源），这里是为了让数据库列
    有可映射的类型。两者的一致性由测试对账，不在两处各自维护。
    """

    OK = "ok"
    FAILED = "failed"
    TIMEOUT = "timeout"
    REJECTED = "rejected"


class CommandOutcome(TypedDict):
    """设备命令的终态结果。

    对齐 protocol/schema/device.command_result.json。`data` 按命令而异
    （拍照回 image_base64、远程执行回 output），因此保持开放对象：前端按
    `action` 分支取字段，而非为每种命令各造一个响应类型。
    """

    status: str
    reason_code: str
    terminal_message: str
    data: JsonObject | None


class CommandOrigin(StrEnum):
    """命令发起来源：`api` 或内部执行任务的 `模块.任务` 标识。

    与接口调用的认证主体互相独立：HTTP 请求触发的命令由 `api_calls` 关联主体，
    系统内部任务触发的命令以这里的来源标识区分具体模块与任务。取值写入
    `command_audits.origin`，不允许根据调用栈或查询时反推。
    """

    API = "api"
    SESSION_SCHEDULER_RENEW_WAIT = "session.scheduler.renew_wait"
    SESSION_SCHEDULER_RENEW_SESSION = "session.scheduler.renew_session"
    SESSION_SCHEDULER_AUTO_SETTLE = "session.scheduler.auto_settle"
    POWER_RECONCILE = "power.reconcile"
    POWER_REASSIGN = "power.reassign"
    BRIDGE_SESSION_END = "bridge.session_end"


class CommandAuditRecord(TypedDict):
    """一行命令审计：下发、参数与设备回报（与 /audit/calls 以 trace_id 关联）。

    `finished_at`/`status`/`reason_code`/`terminal_message`/`data` 为空（None）
    表示命令尚未收尾——它还在等设备回报或已等待超时。
    `origin` 为命令发起来源：`api` 或内部任务的 `模块.任务` 标识；历史行为 None。
    认证上下文（`auth_method`、`subject_type`、`subject_id`、`client_id`、
    `username`、`name`）按 `trace_id` 从关联接口调用读取，供命令流水直接展示
    发起主体；无接口调用来源的后台自动任务为 None。
    """

    command_id: str
    device_id: str | None
    action: str
    params: str | None
    created_at: str
    finished_at: str | None
    status: str | None
    reason_code: str | None
    terminal_message: str | None
    trace_id: str | None
    origin: str | None
    data: str | None
    auth_method: str | None
    subject_type: str | None
    subject_id: str | None
    client_id: str | None
    username: str | None
    name: str | None


class JobRun(TypedDict):
    """一行后台任务记录：已配置任务的执行对象、执行内容与原因。

    `reason` 是未执行操作时的中文原因（"不在名单中"等）；`threshold_s` 是当时生效的
    阈值——记录在该行中，以便事后无需查询历史配置即可确认该次触发时刻的依据。
    `trace_id` 与同一次执行下发的命令审计、触发它的接口调用共用同一追踪标识；
    HTTP 触发的手动任务沿用请求 trace-id，无 HTTP 来源的后台任务使用本轮生成的 trace-id。
    """

    id: int
    occurred_at: str
    device_id: str | None
    door_no: int | None
    session_id: int | None
    cert_no: str | None
    job: str
    action: str | None
    outcome: str
    reason: str | None
    threshold_s: int | None
    trace_id: str | None


class DeviceSummary(TypedDict):
    """设备的精简视图：可辨识、在场状态与停用位，用户面与实时推送共用。

    版本、来源 IP 等运维诊断字段不在此列，只出现在完整档案（DeviceRecord）与
    管理面接口里。device.update 的载荷即本形状加 `at` 一项（见 devices.service）。
    """

    device_id: str
    name: str
    online: bool
    retired: bool
    """已停用：非真即正常在用。停用设备拒绝握手与自注册，历史数据全部保留。"""


class DeviceRecord(DeviceSummary):
    """一台设备的档案（= DeviceSummary + 运维诊断字段）。

    trusted 的 0/1 到布尔的转换在 repository 完成。online 不在档案表里，由
    devices.service 从内存连接表填入：只有经过 service 的记录才带正确的值。
    """

    trusted: bool
    app_version: str
    version_code: int
    os_version: str
    capabilities: list[str]
    last_seen_at: str
    last_ip: str
    booted_at: str
    """开机时刻（RFC 3339）：由设备上报的已运行秒数与服务端收到它的时刻反推。

    存时刻而不存秒数：秒数一离开采样瞬间就开始过期，开机时刻是不变的事实；
    前端用"现在减它"得到已运行时长。
    """

    clock_skew_s: float
    """设备钟与服务端的偏差（秒）。由设备回 pong 时带上的墙上时刻算出（见 core/device_clock）。

    它用来把帧里的 `open_time` / `in_time` 平移到服务端时间轴——那两个字段是"这次会话
    从什么时候开始"的唯一线索。**绝对值不可信不代表它没用**：一次会话压在 20 分钟
    以内，而 20 分钟里的漂移只有 0.03 秒，窗口内偏差是常量。
    """

    auto_close_time: str
    """设备上报的平台每日关闭时刻（`HH:MM`，V8 autoCloseTime 原词的 snake_case）。

    电源计划对账的唯一来源：hold 触发窗、恢复判定、MCU 常规布防都按它换算。
    设备从未上报过（device.status 未到）时为空串，电源计划对账按缺失处理。
    """

    auto_open_time: str
    """设备上报的平台每日开启时刻（`HH:MM`，V8 autoOpenTime）。hold 恢复后的 MCU 布防取它。"""

    zone_offset_minutes: int | None
    """设备上报的本机时区偏移（分钟，UTC+8 = 480），供电源计划按当地时刻换算。"""

    facts_at: str
    """最近一次 device.status 到达时刻（RFC 3339）。从未上报过时为空串。"""

    sort_order: int
    """展示顺序：设备下拉、管理台设备表、统计接口全部按它排。管理员在设备页调整，
    新设备排到末尾；同序回落到名字的自然排序（见 devices 域 crud.list_all）。"""


class DoorView(TypedDict):
    """一个喷头的现态：door_states 全列 + 上次使用。

    仅回答**喷头领域**的问题（该喷头处于何种状态、上次由谁使用）；设备域事实（是否在线、
    叫什么、能对它做什么）由设备资源回答：GET /devices 与 device.update 推送。
    同一事实只出现在一个接口里，客户端不用调和两份数据源。

    last_used_* 只在喷头没有进行中的会话时才有展示意义；判据是**有没有过段**——"分配后
    直接结算"那种从没出过水的会话说不出任何一段。

    **三个时间字段都在服务端轴上**。为什么对外不能出现设备轴，见
    docs/architecture.md 的「两条时间轴」：设备上报的原始值不写入数据库。
    """

    device_id: str
    door_no: int
    state: DoorState
    card_no: int
    cert_no: str
    acc_no: str

    open_time: str
    """分配时刻（服务端轴）。空闲时为空串。"""

    in_time: str
    """当前这一段的开阀时刻（服务端轴）。

    **暂停后仍有值**：设备在关阀那一刻就把 `inTime` 清空了，而这一段的开阀时刻由服务端
    从段表回答（见 `doors/service` 的 `_apply_snapshot`）。它因此不能用来说"此刻在不在
    出水"，那是 `state` 的事。等待开阀时为空——那时本会话还没有过任何一段。
    """

    close_time: str
    """当前这一段的关阀时刻（服务端轴）。只有暂停时有值。"""

    bath_time_s: int
    """设备累计的出水秒数。它是**时长不是时刻**，不在任何一条时间轴上。"""

    status_raw: int
    reported_at: str

    last_used_at: str
    """上次开阀时刻（RFC 3339）。从未被真正使用过时为空串。"""

    last_used_s: int
    """那次会话的出水秒数；从未被真正使用过时为 0。"""

    last_used_cert: str
    """那次是谁用的（学号）。从未被真正使用过时为空串。"""


class ReleaseRecord(TypedDict):
    """一条已注册的发布。`target` 是目标设备列表：`["*"]` 表示全部设备。"""

    version: str
    version_code: int
    sha256: str
    force: bool
    target: list[str]
    created_at: str


class DeviceScopeFacts(TypedDict):
    """主体设备范围：全部设备或显式设备标识集合。"""

    all_devices: bool
    device_ids: list[str]


class Caller(TypedDict):
    """一次请求的调用方信息。

    会话通道（管理台操作者）与令牌通道（外部调用方）解析身份后，统一从项目
    SQLite 读取角色、权限与设备范围，产出同一形状；授权判定统一由 OPA 完成。
    """

    subject: str
    subject_type: SubjectType
    username: str
    name: str
    roles: list[str]
    permissions: list[str]
    device_scope: DeviceScopeFacts
    client_id: str | None
    """OAuth 2.0 客户端标识（访问令牌 `azp`）；管理台会话绑定其登录客户端。"""


#: 各楼浴室 App 配置不同（2026-11-23 生产体检：六楼占用上限 30 分钟、其余 20 分钟），
#: 段长与占用的判定值按设备取值（见 [DeviceCaps]）；这三个是 facts 缺报时的最终回退值——
#: 取值为 fleet 实测的多数配置（1200 秒断崖四处独立数据实证、无水释放 300 秒）。
DEFAULT_SESSION_CAP_S = 1200
DEFAULT_IN_SPACE_CAP_S = 300
DEFAULT_BATCH_SPACE_CAP_S = 300


@dataclass(frozen=True)
class DeviceCaps:
    """一台设备的浴室 App 参数上限（秒）：段长与占用判定的按设备取值。

    由组合根从设备自报 facts（`device.status` 的 maxbatchtime/maxinspacetime/
    maxbatchspacetime，分钟）换算传入；facts 缺报时用 [DEFAULT_SESSION_CAP_S] 等
    回退值构造，判定行为与历史上使用硬编码常量的实现一致。
    """

    session_cap_s: int = DEFAULT_SESSION_CAP_S
    in_space_cap_s: int = DEFAULT_IN_SPACE_CAP_S
    batch_space_cap_s: int = DEFAULT_BATCH_SPACE_CAP_S


__all__: list[str] = [
    "ASSIGNABLE_STATES",
    "OCCUPIED_STATES",
    "AssignedSource",
    "AuthMethod",
    "Authentication",
    "Caller",
    "CommandAuditRecord",
    "CommandOutcome",
    "CommandStatus",
    "DeviceCaps",
    "DeviceLogKind",
    "DeviceRecord",
    "DeviceScopeFacts",
    "DeviceSummary",
    "DoorState",
    "DoorView",
    "HoldSource",
    "JobOutcome",
    "JobRun",
    "LinkEvent",
    "ObservedSpan",
    "ReleaseRecord",
    "SegmentSource",
    "SubjectType",
]
