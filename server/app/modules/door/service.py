"""喷头状态派生与洗浴后台任务，是 `t_doorlist` 解析规则的唯一来源。

## 时间基准

写入数据库的时间均位于服务端时间轴，按可信度分为三级：

- **帧采集时刻**（`captured_at`）：设备锚定至服务端时间，见设备侧 core/clock/ServerClock。
  该值在数据库变化时确定，不受积压与重发影响。
- **设备时钟平移**：设备上报的 `openTime`（整场会话保持不变，即分配时刻）与 `in_time`
  （本次开阀时刻）分别加上当时的时钟偏差（core/device_clock）。
- 无法获取时钟偏差时使用帧采集时刻，并标记为观测下界。

设备时钟的绝对值不可信：每日自然漂移约 8.5 秒，且可能被人工回拨一小时（导致自动释放延后）；
100 天内 16.6% 的时间锚点位于被修改的时段。但在单次会话的 20 分钟窗口内，时钟偏差可视为常量
（20 分钟漂移约 0.03 秒），因此平移有效。时钟跳变通常仅发生在 23:5x（自动校时或人工校准），
此时设备已于 23:53 释放全部喷头、23:58 断开主电源，正常会话不会跨越该时刻。
例外情况为 hold：延长服务会主动将墙钟拨过 23:53/23:58（docs/adr/0025-single-arming-hold.md），
跨越跳变的会话与时段由以下三项自洽检验及 AB 交叉校验拦截，并回退至观测口径。

## 七态

判据自上而下匹配，先命中先返回：repair > disabled > bathing > paused > waiting >
selected > free。"有人"定义为 `cardno ≠ 0` 或 `accno` 既非空字符串也非 `"0"`。
**占用者标识**取 `certno`，为空时使用 `accno`（见 [_occupant]）。

状态分为两组：占用组 `{waiting, bathing, paused}` 必然有人；空闲组
`{free, selected, repair, disabled}` 必然无人。

该规则对任意输入构成满射：设备的 `status` 可能上报 0/1/2/3 以外的值，除 1 与 3 之外的值
均归入"非报修、非停用"分支，最终仍位于七种状态之内，不存在无法计算状态的喷头读数。
规则 1、2 优先于占用状态，原因在于 `ntu-bathapp-reverse/notes/2026-06-21-doorlist-schema.md`
说明报修会清空占用字段；二者正常情况下不会同时出现，优先匹配用于在异常同时出现时采取安全侧判定。

## 五条规则（相邻两帧的划分，互斥且穷尽）

单个喷头在相邻两帧之间仅可观测到状态与占用者两项，共 58 种转换：

| 规则 | 命中条件 | 数量 | 处理 |
|---|---|---|---|
| R1 不动会话 | 两端都在空闲组 | 16 | 状态变更时记录事件 |
| R2 创建会话 | 空闲 → 占用 | 12 | 记录事件并创建会话 |
| R3 结束会话 | 占用 → 空闲 | 12 | 记录事件并结束会话 |
| R4 推进 | 均在占用组且为同一人 | 9 | 更新 `last_seen_at` 与 `total_flow_s` |
| R5 换人 | 均在占用组且为不同人 | 9 | 结算原会话并创建新会话 |

仅"有人→有人"的 9 对转换会分为两种，只有该情形需要判断是否为同一人。
`waiting→waiting` 在状态矩阵中不显示异常，但涉及两人时须记为两笔独立记录。

100 天实测发生 13 次换人，其中 10 次为"前一人处于暂停状态，后一人直接分配并覆盖其占用字段"。
换人判据使用证件号而非卡号：该设备无卡，实测 235270 个喷头帧中 `cardno` 非 0 的记录为 0，
使用卡号无法检出该 13 次换人。

该划分完整穷举合法状态空间，而非仅列举异常；异常属于状态空间中的低频组合，
例如 `free→bathing`（跳过等待开阀直接淋浴），实测出现 3 次。

## 首帧与两条帧结构规则

首次观测到某个喷头时没有前一状态：若为占用状态则创建会话（`assigned_at` 由 [_assigned_at] 计算，
可平移时为真实分配时刻，否则为观测下界），空闲态不处理。首帧不记录 `door_state_event`，
因为不存在来源状态，记录来源不明的 `from_state` 会污染转换统计。

- 同一帧内重复喷头编号取最后一条（见 `_clean` 调用点）。
- 喷头在后续帧中消失时保留原状态，不判定为空闲；漏报一个喷头不代表该喷头为空闲。

## 三条输入清洗（均在派生之前执行）

见 [_clean] 与 [_as_door_no]：喷头编号必须为严格整数且位于 `1..DOOR_MAX`；`card_no` 取非负值；
`bath_time_s` 限制在合法范围内；不可解析的时间字段置空。处理方式为收敛而非丢弃整帧，
因为无效字段通常仅占少数，其余字段仍有效。

## 设备字段语义

`inTime` 为本次开阀时刻，暂停时清空，恢复时重新填入。其值经偏差平移至服务端时间轴后
表示该段的出阀起点（见 [_maintain_segment]），但不得作为会话起点，否则起点会偏移至最近一次恢复时刻。
`bathTime` 仅在暂停时累加本次出水时长，出水期间保持不变，释放时整体归零；它表示时长而非时刻，
与时钟读数无关，因此可靠。

一段出水是否计为"一次使用"，取决于是否写入 `usage_segment`。设备在离线期间完成的
"开阀→结算"两个帧均无法接收，仅能观测到结算后的 free 状态，此时 `in_time` 已清零；
但该段出水仍计入 `bath_time_s`，因此可由"关阀时刻减累计秒数"反推（见 [_derive_segment]）。
该结果属于推导值而非观测值，来源标记为 `derived`。

## 无法确定的三项信息

以下内容在注释中明确说明，不作无依据推断：

- **会话结束原因**：主动离开与四种超时释放使用同一套清零语句，数据库层面完全一致
  （见 [_close]）。
- **盲区内的出水秒数**：该段既未计入 `bathTime`，也未被服务端观测。若设备侧已结算，
  会体现在 `device_flow_s` 与时段之和的差额中；该差额无法还原为次数与各段时长。
- **第二次暂停之后的首次开阀时刻**：设备仅在暂停时保留"关阀时刻"与"累计出水秒数"，
  二者相减可得到本段起点；多段累加后该和值混合多段信息，无法分辨（见 [_derive_segment]）。

以下两项不属于本模块职责：**设备在线状态**由 `device_link_event` 提供（帧为事件驱动，
空闲时不上报，"无消息"无法区分"无人使用"与"设备离线"）；**用水量与费用**仅设备端具备。
"""

import threading
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session

from app.contracts import (
    ASSIGNABLE_STATES,
    DEFAULT_IN_SPACE_CAP_S,
    DEFAULT_SESSION_CAP_S,
    OCCUPIED_STATES,
    DeviceCaps,
    DoorState,
    SegmentSource,
)
from app.core import device_clock, events
from app.core.clock import now_rfc3339, parse_rfc3339, seconds_between, shift_rfc3339
from app.core.logging import exc_info_text, log_event
from app.core.protocol import JsonObject, as_int, text_of
from app.modules.door import crud
from app.modules.door.schemas import DoorLiveView, DoorSegmentView, DoorSessionView, DoorView

# t_doorlist.status 的原始值（设备上报的 int，仅作辅助判据）
RAW_STATUS_REPAIR = 1
RAW_STATUS_SELECTED = 2
RAW_STATUS_DISABLED = 3

#: 单次会话（一个喷头从被占用到被释放）的物理上限（秒），取自浴室 App 配置 maxbatchtime。
#:
#: 设备达到该时长会强制关阀释放，因此"单次占用超过该上限"不成立。该值用于判断
#: "两帧之间的出水是否连续"：间隔超过该值时，期间必然发生过一次未被观测到的释放，
#: 该段出水缺少证据，不计入时长。
#:
#: 该值曾发生变更且因楼栋而异：2026-05 之前为 1800 秒，更换系统后改为 1200 秒
#: （四项独立数据均指向同一下降点）。2026-11-23 生产环境核对：六楼存在 12 条设备轴差与观测差仅相差
#: 1–2 秒的 21–28 分钟时段（两项独立测量吻合），其 maxbatchtime 配置仍为 30 分钟。
#: 因此判定值按设备取值（[contracts.DeviceCaps]，由组合根根据 facts 换算后传入），本模块的
#: [DEFAULT_SESSION_CAP_S] 仅作为 facts 缺报时的回退值。
SESSION_MAX_S = DEFAULT_SESSION_CAP_S  # 文档化别名：回退值，实际判定使用 [contracts.DeviceCaps]。

#: 浴室 App"连续无水即释放"的阈值（秒）：未开阀为 `maxinspacetime`，关阀后为
#: `maxbatchspacetime`（现场实测均为 5 分钟）。后台任务据此划分"同一串会话"：喷头空闲
#: 超过该时长，说明该用户的占用已实际结束（浴室端已提前释放且无人接手），预约续期
#: 次数重新计数。判定值按设备取值（见 [contracts.DeviceCaps]），此处为回退值。
NO_WATER_RELEASE_S = DEFAULT_IN_SPACE_CAP_S

#: 交叉校验容差（秒）。时段长度的两种来源相差不超过该值时采用设备轴差。
#:
#: 该容差用于避免将时钟漂移误判为拨钟：两种来源天然相差一个"服务端观测到关阀"的延迟
#: （帧间隔量级，约 1 秒），而 20 分钟窗口内的自然漂移约为 0.03 秒。其代价是**拨钟量小于该
#: 容差时系统无法识别**，该几秒会被视为真实时长。这是容差的固有边界，无法通过调整消除：
#: 减小容差会将正常段的延迟误判为拨钟，增大容差则会放过更多异常。
AB_TOLERANCE_S = 3

#: 喷头数上限，取自设备的 `DoorCount`（共享配置实测为 48；本机 waterList 仅配置 7 个，
#: 编号从 1 开始）。
DOOR_MAX = 48

#: `bath_time_s` 的上界。取一天而非设备上限：设备上限由设备侧服务器下发且可能变更，
#: 将其作为限制条件会误判真实数据；单次出水时长不可能超过一天。
MAX_BATH_S = 86400

#: 帧来源：浴室 App 写入数据库时触发，表示状态实际发生变更。
SOURCE_DB_WATCH = "db_watch"

#: 帧来源：重连或开机后上报的全量快照，与状态是否变更无关。
#:
#: 该来源与 SOURCE_DB_WATCH 的区别仅在于是否可用于记录事件：它描述"当前状态"而非
#: "刚发生的变更"，写入 `door_state_event` 会记录大量未在对应时刻发生的迁移，导致离线期间
#: 的变更被记录到重连时刻。**会话仍照常派生**：该帧包含设备当时的完整读数，占用中的
#: 喷头可由 `open_time` 平移得到真实起点（见 [_assigned_at]），空闲喷头可结束进行中的会话。
#: 曾因同时跳过会话派生而导致"重连时正在进行的会话"整体丢失（2026-10-02 4 号喷头事例）。
SOURCE_STARTUP = "startup"

#: 会话起点的来源：由设备上报的 `open_time` 加时钟偏差平移得到，表示真实分配时刻。
SESSION_ASSIGNED_INFERRED = "inferred"

#: 会话起点的来源：服务端首次观测到该喷头被占用的时刻。**真实起点更早**，该值仅为下界。
#: 设备尚未返回 pong（无法计算偏差）或 `open_time` 缺失时使用该来源。
SESSION_ASSIGNED_OBSERVED = "observed"


def list_doors(session: Session, device_id: str | None = None) -> list[DoorView]:
    """返回喷头现态列表；两个列表端点与 `door.update` 推送均使用该函数。

    返回行仅包含喷头领域事实；设备域事实（在线状态、名称）由设备资源提供（GET /devices 与
    device.update 推送），客户端不得从喷头数据中读取。同一事实仅保留一个来源，避免
    多数据源不一致。
    """
    return crud.list_doors(session, device_id)


# ── 供会话域取数 ──────────────────────────────────────────────────────────
# 其他领域不读取本域数据表：喷头结构、占用状态集合、可分配状态集合以及连续会话的划分规则
# 规则均定义在本文件，对外仅返回结果而非行对象，持久化层行结构属于存储实现细节。


@dataclass(frozen=True)
class OpenSession:
    """设备上未结束的会话及其判定所需字段。"""

    session_id: int
    door_no: int
    cert_no: str
    assigned_at: str


@dataclass(frozen=True)
class LiveDoor:
    """单个喷头的当前状态与本次关阀时刻。"""

    state: str
    close_time: str


def live_doors(session: Session, device_id: str) -> dict[int, LiveDoor]:
    """这台设备每个喷头此刻的当前状态（喷头编号 → 当前状态）。

    `state` 是 [derive_state] 落在 `door_live` 上的结果。**调用方读它，不要自己再推
    一遍**——"这个喷头现在什么状态"只有一处判据。
    """
    return {
        door_no: LiveDoor(state=str(row["state"]), close_time=str(row["close_time"] or ""))
        for door_no, row in crud.get_all_live(session, device_id).items()
    }


def open_sessions(session: Session, device_id: str) -> list[OpenSession]:
    """返回该设备全部未结束的会话。"""
    return [
        OpenSession(
            session_id=as_int(row["id"]),
            door_no=as_int(row["door_no"]),
            cert_no=str(row["cert_no"] or ""),
            assigned_at=str(row["assigned_at"] or ""),
        )
        for row in crud.list_open_sessions_of(session, device_id)
    ]


def run_started_at(session: Session, device_id: str, door_no: int, cert_no: str, limit_s: int) -> str:
    """返回该串第一场的分配时刻；不存在时返回空字符串。

    串由浴室 App 的无水释放阈值划分；该阈值随设备取值（[contracts.DeviceCaps] 的无水释放线），由调用方按设备传入。
    """
    return crud.run_started_at(session, device_id, door_no, cert_no, limit_s)


def can_assign(session: Session, device_id: str, door_no: int) -> tuple[bool, str] | None:
    """返回该喷头当前是否可分配及其当前状态；从未上报过该喷头时返回 None。

    返回值第二项为当前状态原始值，用于在拒绝时说明原因。可分配判据仅由 [ASSIGNABLE_STATES] 定义。
    """
    row = crud.get_door_live(session, device_id, door_no)
    if row is None:
        return None
    raw = str(row["state"])
    try:
        state: DoorState | None = DoorState(raw)
    except ValueError:
        # 设备上报了本端无法识别的状态：不分配，也不推断其含义。
        state = None
    return state in ASSIGNABLE_STATES, raw


def open_session_door(session: Session, device_id: str, cert_no: str) -> int | None:
    """返回该学号在该设备上未结束会话占用的喷头编号；不存在时返回 None。"""
    row = crud.get_active_by_cert(session, device_id, cert_no)
    return None if row is None else as_int(row["door_no"])


def is_occupied(session: Session, device_id: str, cert_no: str) -> bool:
    """判断该学号在该设备上是否存在占用中的喷头（[OCCUPIED_STATES]）。"""
    return crud.get_occupied_by_cert(session, device_id, cert_no) is not None


def door_live(session: Session, device_id: str, door_no: int) -> DoorLiveView | None:
    """返回指定喷头的当前完整现态；从未被上报时返回 None。"""
    return crud.get_door_live(session, device_id, door_no)


def derive_state(door: JsonObject) -> DoorState:
    """根据单帧数据派生喷头状态（判据见模块文档）。"""
    status = as_int(door.get("status_raw"))
    card_no = as_int(door.get("card_no"))
    acc_no = str(door.get("acc_no") or "")
    in_time = door.get("in_time")
    close_time = door.get("close_time")
    bath_time = as_int(door.get("bath_time_s"))

    if status == RAW_STATUS_REPAIR:
        return DoorState.REPAIR
    if status == RAW_STATUS_DISABLED:
        return DoorState.DISABLED

    occupied = card_no != 0 or acc_no not in ("", "0")
    if occupied:
        if in_time:
            return DoorState.BATHING
        if bath_time > 0 and close_time:
            return DoorState.PAUSED
        return DoorState.WAITING
    if status == RAW_STATUS_SELECTED:
        return DoorState.SELECTED
    return DoorState.FREE


def _as_door_no(value: object) -> int | None:
    """将输入规范化为喷头编号；接受整数、可精确表示的浮点数及纯数字字符串，其余返回 None。

    **不执行截断。** 将 `3.7` 截断为 `3` 会将无效数据视为 3 号喷头的真实读数，
    导致错误数据归属到其他喷头。其他数值字段可适当宽容，喷头编号决定喷头身份，不得宽容。
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        number = value
    elif isinstance(value, float) and value.is_integer():
        number = int(value)
    elif isinstance(value, str) and value.strip().isdigit():
        number = int(value.strip())
    else:
        return None
    return number if 1 <= number <= DOOR_MAX else None


def _occupant(door: JsonObject) -> tuple[int, str]:
    """返回占用者标识：优先使用证件号，为空时使用账户号。

    实测两者始终同时存在；该回退仅用于覆盖极端输入，否则仅含 `acc_no` 的帧会被视为无占用者，
    按用户统计时产生空身份。
    """
    cert_no = str(door.get("cert_no") or "")
    return as_int(door.get("card_no")), cert_no or str(door.get("acc_no") or "")


def _assigned_at(
    door: JsonObject, at: str, device_id: str, previous: DoorLiveView | None, caps: DeviceCaps
) -> tuple[str, str]:
    """返回会话起点及其来源。

    **优先方案**：将设备上报的 `open_time` 加上时钟偏差平移至服务端时间轴。该值由设备在
    分配时写入，整场会话保持不变，暂停与恢复均不修改，仅释放时整体清零。因此无论暂停次数如何，
    该值保持为同一分配时刻，平移后即为真实会话起点。

    平移所需的时钟偏差来自设备返回的 pong（见 core/device_clock）。该方案成立的前提是
    单次会话不超过 20 分钟，且 20 分钟内的时钟漂移约为 0.03 秒。hold 期间的墙钟跳变是
    有意设计（docs/adr/0025-single-arming-hold.md），跨越跳变的起点会被以下判据拦截。

    **回退方案**：设备尚未返回 pong、该帧缺少 `open_time` 或格式无法解析时，使用本帧时刻，
    并标记为观测下界（真实起点更早）。两类来源可信度不同，统计时必须区分：`inferred` 的时长可直接使用，
    `observed` 的时长天然偏小。

    **不得回退至同帧的 `in_time`**：两个读数来自同一设备时钟，时钟被修改时会产生相同偏差；
    本帧时刻来自服务端时钟，是此处唯一不依赖设备时钟的基准。回退至本帧时刻是有意设计，
    由 `tests/test_derivation_edges.py` 中的 `test_start_far_from_in_time_is_not_adopted` 测试约束。
    其代价是观测到的时刻可能显著晚于真实开阀时刻（2026-07-02 实测晚 1 小时 5 秒，
    跨过午夜进入凌晨），`observed` 标记即用于说明该情况。

    ## 平移值的自洽检验

    时钟偏差是一个标量，而 `open_time` 由设备在写入时刻使用当时的设备时钟生成，二者对应不同时刻。
    若期间设备时钟被修改且服务端未同步，计算得到的起点会偏移整个偏差量。2026-10-02 实测：
    断连期间有人分配，重连前设备时钟被拨快一小时，计算得到的起点 `11:01` 比开阀时刻早一小时。

    以下三项判据任一不成立时回退至观测下界（真实起点只会更晚，标记为下界符合事实）：

    1. 起点不晚于本帧时刻，分配不可能发生在本项目观测到该帧之后；
    2. 起点不早于上次观测到该喷头的时刻，更早的会话已经被观测过；
    3. 与同帧 `in_time` 平移值之差不超过设备占用上限（[contracts.DeviceCaps]），
       两个读数来自同一设备时钟，且单次占用不超过该上限。

    第 3 项是唯一能识别"拨钟时服务端离线"的判据：此时第 2 项缺少参照（前一帧可能间隔数小时或不存在），
    仅有该值可用。
    """
    shifted = device_clock.to_server(door.get("open_time"), device_id)
    if shifted is None or not _start_readings_agree(shifted, door, at, device_id, previous, caps):
        return at, SESSION_ASSIGNED_OBSERVED
    return shifted, SESSION_ASSIGNED_INFERRED


def _start_readings_agree(
    start: str,
    door: JsonObject,
    at: str,
    device_id: str,
    previous: DoorLiveView | None,
    caps: DeviceCaps,
) -> bool:
    """判断由 `open_time` 平移得到的起点是否与同帧其他读数自洽（判据见 [_assigned_at]）。

    与 `in_time` 的比较使用 [seconds_between]，该函数将"结束早于开始"归零：换人时新用户的
    `open_time` 晚于前一段仍在延续的会话，属于正常情况，不应判定为无效值。
    """
    if start > at:
        return False
    if previous is not None and start < str(previous["reported_at"]):
        return False
    opened = device_clock.to_server(door.get("in_time"), device_id)
    return opened is None or seconds_between(start, opened) <= caps.session_cap_s


def _dt(value: object) -> datetime | None:
    """将 RFC 3339 文本转换为 UTC datetime；空字符串或无法解析时返回 None（对应可空列的空值语义）。

    服务层全程使用 RFC 3339 文本（判据、比较与展示均以文本进行），datetime 仅出现在
    持久化边界；转换统一在此处完成，不分散于调用点。
    """
    if not isinstance(value, str) or not value:
        return None
    return parse_rfc3339(value)


def _moment(value: object) -> datetime:
    """转换必填时刻列；缺失表示调用方错误，应在边界处立即失败，不得将空值写入数据库。"""
    moment = _dt(value)
    assert moment is not None, f"必填时刻缺失：{value!r}"
    return moment


def _clean(raw_door: JsonObject) -> JsonObject | None:
    """将单条喷头读数规范化为合法取值；无法规范化时丢弃整条记录。

    处理原则为字段级收敛，而非直接丢弃整帧：无效字段通常仅占少数，其余字段仍然有效。

    - 喷头编号必须为严格整数且位于 `1..DOOR_MAX`（原因见 [_as_door_no]）。
    - `card_no` 取非负值：负卡号不是合法卡号，而占用判据为"卡号非 0"，保留负值会产生
      不存在的占用者。
    - `bath_time_s` 限制在 `[0, MAX_BATH_S]`：负值与超大数值均属于无效数据。
    - 三个时间字段无法解析时置空：保留原值会传递至网页显示，表现为"设备在不存在的时刻开阀"。
      其值不参与推导，但是否存在参与判定；无效值未清空时，异常字符串会被判定为"正在出水"。
    """
    door_no = _as_door_no(raw_door.get("door_no"))
    if door_no is None:
        return None

    cleaned = dict(raw_door)
    cleaned["door_no"] = door_no
    cleaned["card_no"] = max(0, as_int(raw_door.get("card_no")))
    cleaned["bath_time_s"] = min(MAX_BATH_S, max(0, as_int(raw_door.get("bath_time_s"))))
    for key in ("open_time", "in_time", "close_time"):
        value = raw_door.get(key)
        if value and parse_rfc3339(value) is None:
            cleaned[key] = ""
    return cleaned


#: 每台设备对应一把锁，同一设备的帧必须串行处理。两帧并发进入时可能读取同一份旧状态，
#: 导致同一次迁移被记录两次，或同一时段生成两条会话。跨设备互不影响，因此按设备分锁，
#: 而非全局共用一把锁。
_device_locks: dict[str, threading.Lock] = {}
_device_locks_guard = threading.Lock()


def _device_lock(device_id: str) -> threading.Lock:
    with _device_locks_guard:
        lock = _device_locks.get(device_id)
        if lock is None:
            lock = threading.Lock()
            _device_locks[device_id] = lock
        return lock


def process_snapshot(session: Session, device_id: str, payload: JsonObject, caps: DeviceCaps | None = None) -> int:
    """处理单帧数据并返回合法喷头读数数量；同一设备的帧串行处理（原因见 [_device_lock]）。

    caps 为该设备的浴室 App 参数上限（[contracts.DeviceCaps]），由组合根根据 facts 换算后
    传入；缺省（facts 缺报）时使用 fleet 通用值。

    锁覆盖完整流程：派生过程读取刚写入的当前状态，若读取位于锁外，可能读到其他帧的写入结果。
    """
    with _device_lock(device_id):
        return _apply_snapshot(session, device_id, payload, caps or DeviceCaps())


def _apply_snapshot(session: Session, device_id: str, payload: JsonObject, caps: DeviceCaps) -> int:
    """完整处理单帧：派生状态、按差异记录事件、更新当前状态、维护会话。

    帧时刻使用设备锚定的采集时刻（`captured_at`）：该值在数据库变化时确定，不受积压
    与重发影响；设备尚未建立时间锚点时使用本机接收时刻。**这是本系统唯一的时间来源**：
    设备上报的时间字段不写入数据库，其值仅在推导时刻时经偏差平移后使用。

    ## 回执语义：收到 ack 等价于帧已受理

    派生过程中的任何失败均在此终止并照常返回 ok：回执使设备删除发件箱中的对应行，队列继续流转，
    失败本身记录日志。扣留回执只会导致设备重发同一帧；派生由相邻帧差异驱动，遗漏的
    边沿由下一帧补全（时刻略有延迟），重发无法补回更多信息。

    空帧不视为错误：设备读取数据库失败时会发送空帧（见 DoorSnapshotSender），该事件本身
    构成事实。派生流程直接跳过；返回错误会导致设备端不删除发件箱中的该行，进而阻塞整个队列。
    """
    received_at = now_rfc3339()
    captured_at = text_of(payload, "captured_at")
    # 采集时刻格式无效时使用接收时刻：允许存在一个网络往返的误差，不得将无效值写入时间轴。
    occurred_at = captured_at if parse_rfc3339(captured_at) is not None else received_at

    doors = payload.get("doors")
    raw_doors = [d for d in doors if isinstance(d, dict)] if isinstance(doors, list) else []
    try:
        return _derive_snapshot(session, device_id, text_of(payload, "source"), raw_doors, occurred_at, caps)
    except Exception:  # noqa: BLE001 —— 派生过程可能以任意方式失败，且该帧已经受理。
        log_event(
            "ERROR",
            "doors.snapshot-derive-failed",
            "派生失败，帧已受理",
            device_id=device_id,
            error=exc_info_text(),
        )
        return 0


def _derive_snapshot(
    session: Session,
    device_id: str,
    source: str,
    raw_doors: list[JsonObject],
    occurred_at: str,
    caps: DeviceCaps,
) -> int:
    """执行派生流程：按差异记录事件、维护会话、刷新当前状态并发布推送。"""
    prev_live = crud.get_all_live(session, device_id)
    # 全量快照帧仅刷新当前状态，不派发状态迁移事件（判据与原因见 SOURCE_STARTUP）。
    snapshot_only = source == SOURCE_STARTUP

    # 先规范化，再按喷头编号去重：同一帧内重复的喷头编号取最后一条。设备按喷头编号整行读取，重复
    # 仅可能来自组装错误，取后一条符合"后写覆盖先写"的语义。规范化在派生之前执行，
    # 后续处理均使用已规范化的值。
    by_door: dict[int, JsonObject] = {}
    for raw_door in raw_doors:
        cleaned = _clean(raw_door)
        if cleaned is not None:
            by_door[as_int(cleaned["door_no"])] = cleaned

    processed = 0
    for door_no, door in by_door.items():
        state = derive_state(door)
        old = prev_live.get(door_no)
        old_state: str = str(old["state"]) if old is not None else ""
        card_no, cert_no = _occupant(door)

        if old is not None and old_state != state and not snapshot_only:
            crud.insert_event(
                session,
                _moment(occurred_at),
                device_id,
                door_no,
                DoorState(old_state),
                state,
                card_no,
                cert_no,
                as_int(door.get("bath_time_s")),
            )

        # 先派生会话，再写入当前状态：后台任务需要读取上一帧的状态与时刻，而 `upsert_door_live`
        # 会覆盖这些值。全量快照帧同样需要维护会话：它仅阻止状态迁移事件，跳过会话
        # 维护会导致重连时正在进行的会话丢失。
        _maintain_session(
            session,
            device_id,
            door_no,
            state,
            door,
            occurred_at,
            previous=old,
            caps=caps,
        )

        # 对外提供的三个时间字段均位于服务端时间轴：设备时钟读数不写入数据库
        # （原因见 docs/architecture.md 中「两条时间轴」）。
        view = dict(door)
        for key in ("open_time", "in_time", "close_time"):
            view[key] = _to_server_or_empty(door.get(key), device_id)
        # 已暂停状态：设备在关阀时清空 `inTime`（`bathTime` 的累加与清空 `inTime` 由
        # 同一条 SQL 完成），帧中不含开阀时刻，上述平移仅能得到空字符串。但暂停状态会持续
        # 至结算，关阀之后每帧仍需返回该段的开阀时刻——`in_time` 表示当前段的开阀时刻，
        # 与阀门当前是否开启无关（当前是否出水由 `state` 表示）。该段已有记录且段表中存在对应行：
        # 前述逻辑中 `_maintain_session` 优先执行，本帧的段此时已维护完成。
        if state == DoorState.PAUSED:
            view["in_time"] = crud.latest_segment_opened_at(session, device_id, door_no)
        crud.upsert_door_live(
            session,
            device_id,
            door_no,
            state,
            card_no=as_int(view.get("card_no")),
            cert_no=str(view.get("cert_no") or ""),
            acc_no=str(view.get("acc_no") or ""),
            open_time=_dt(view.get("open_time")),
            in_time=_dt(view.get("in_time")),
            close_time=_dt(view.get("close_time")),
            bath_time_s=as_int(view.get("bath_time_s")),
            status_raw=as_int(view.get("status_raw")),
            reported_at=_moment(occurred_at),
        )
        processed += 1

    # 载荷为该设备的完整当前状态行，与 GET /doors 通过同一 service 路径生成（构造上同源）。
    # WebSocket 单连接有序投递；通过数据承载推送属于行业标准做法（与 Supabase/Firebase 同型）：
    # 客户端收到后直接应用，请求量与事件量解耦；无变化的上报同样发送，用于状态再同步。
    events.publish(
        events.DOOR_UPDATE, {"device_id": device_id, "at": occurred_at, "doors": list_doors(session, device_id)}
    )
    return processed


def _to_server_or_empty(value: object, device_id: str) -> str:
    """将设备轴时刻转换为服务端轴时刻；无值或无法换算时返回空字符串。

    无法换算的情形仅有设备尚无偏差记录（刚上线，帧早于首次 pong 到达）。
    此时返回空字符串而非原值，因为原值位于设备轴，对外不得暴露设备轴时刻。
    """
    return device_clock.to_server(value, device_id) or ""


def _gap(previous: DoorLiveView | None, at: str) -> int:
    """返回上一帧到本帧的秒数。

    没有上一帧时返回 -1；调用方必须通过"是否存在上一帧"单独判断首帧。"""
    if previous is None:
        return -1
    return seconds_between(str(previous["reported_at"]), at)


def _close_segment(session: Session, segment: DoorSegmentView, door: JsonObject, at: str, caps: DeviceCaps) -> None:
    """结束一段出水，并确定其时长与来源。

    **A**（设备轴）：`close_time − in_time`。两个读数来自同一设备时钟，偏差在相减时抵消，
    是唯一不经过换算的时长来源。

    **B**（服务端轴）：本帧时刻减去段起点，纯观测值，包含服务端观测到关阀的延迟。

    两者相差不超过 [AB_TOLERANCE_S] 时采用 A：说明该段全程处于同一偏差范围内，
    设备自身结算的值即为真实值。**存在分歧时回退至 B**：分歧仅有两类来源：段内时钟被调整
    （OTA 重启使无 RTC 设备恢复出厂时钟、hold 拨钟发生在段内），此时 A 包含完整跳变量而 B 不受影响；
    或段起点为观测值，B 的起点回退至帧时刻而偏小。后者误差为帧延迟（秒级），前者为小时级虚增，
    分歧时应采用 B。**不得直接使用 A 跨越分歧**：2026-11-22 生产实例中，OTA 重启的时钟跳变段
    A=7131 秒被直接写入数据库，而观测值 B 仅为 257 秒。

    B 超过单次占用的物理上限时截断并标记 `capped`：被截断的时段必须与实际持续该时长的时段区分，
    否则统计会将"时长未知"视为"实际时长"。

    `close_time` 缺失（释放帧清空整行）时 A 不可用，仅使用 B。
    """
    in_raw = str(segment["opened_raw"])
    close_value = door.get("close_time")
    # 仅当其为字符串时作为读数：载荷中键缺失属于常态，而 `str(None)` 会得到字符串 "None"，
    # 非空，导致缺少关阀时刻被视为有值，两个读数之差计算为 0 并标记为 measured。
    # 这类错误不会报错，只会将数值变为 0，影响尤为严重。
    close_raw = close_value if isinstance(close_value, str) else ""
    a = seconds_between(in_raw, close_raw) if in_raw and close_raw else None
    # `seconds_between` 将负值归零，因此结果 0 有两种来源：两个读数确实位于同一秒，或
    # 关阀早于开阀（段内设备时钟被回拨）。后者正是上述错误：不会报错，数值变为 0，
    # 且会被标记为可信度最高的 `measured`，统计随后将其视为真实值。两个不同读数
    # 不可能相差 0 秒，因此将归零值视为无 A 并回退至 B。
    if a == 0 and in_raw != close_raw:
        a = None
    b = seconds_between(str(segment["opened_at"]), at)
    if a is not None and abs(a - b) <= AB_TOLERANCE_S:
        flow, source = a, "measured"
    elif b > caps.session_cap_s:
        flow, source = caps.session_cap_s, "capped"
    else:
        flow, source = b, "observed"
    crud.close_segment(session, int(segment["id"]), _moment(at), flow, SegmentSource(source), close_raw)


def _derive_segment(
    session: Session, device_id: str, door_no: int, session_id: int, assigned_at: str, door: JsonObject, at: str
) -> None:
    """根据设备保留的数据反推已结束出水的时段（用于冷启动接管）。

    服务端上线时喷头已处于暂停状态：`in_time` 被清空，但设备保留了"关阀时刻"与"累计出水秒数"，
    由关阀时刻向前减去该秒数即得到该段的开阀时刻。

    **减法在服务端时间轴上执行**：`bath_time_s` 表示秒数，与时钟读数无关，因此"时刻减秒数"
    在任一时间轴上均成立；若在设备轴上相减后直接将结果作为服务端轴使用，推导出的时刻会
    位于未来并被以下区间检查丢弃，导致该段完全丢失且不产生错误。

    **仅在整场会话首次暂停时成立**：第二段之后 `bath_time_s` 为多段之和，反推结果
    会早于会话起点或晚于本帧时刻。区间检查同时可拦截"`bath_time_s` 因拨钟被放大"的情形：
    调大后反推得到的时刻会落入未来。
    """
    if crud.segments_of_session(session, session_id):
        return
    bath_s = as_int(door.get("bath_time_s"))
    close_value = door.get("close_time")
    # 仅当其为非空字符串时作为读数：载荷中键缺失属于常态，而 `str(None)` 会得到
    # 字符串 "None"（非空），导致缺少关阀时刻被视为有值并计算为 0。
    if not isinstance(close_value, str) or not close_value or bath_s <= 0:
        return
    closed = device_clock.to_server(close_value, device_id)
    if closed is None:
        return
    opened = shift_rfc3339(closed, -bath_s)
    if opened is None or not (assigned_at <= opened <= at):
        return
    crud.add_derived_segment(
        session, session_id, device_id, door_no, _moment(opened), _moment(closed), bath_s, close_value
    )


def _segments_complete(segments: list[DoorSegmentView], device_flow_s: int) -> bool:
    """判断服务端时段之和是否与设备累计值一致。

    **存在 derived 段时恒为 False**：该段时长由设备累计值推导而来，等式必然成立，
    以其作为"完整"证据属于循环论证。此外设备值可能因时钟调整被放大：100 天中的 8 次
    冷启动接管里，设备值与真实值的差异可达十倍。
    """
    if any(str(s["source"]) == "derived" for s in segments):
        return False
    return sum(int(s["flow_s"]) for s in segments) == device_flow_s


def _maintain_session(
    session: Session,
    device_id: str,
    door_no: int,
    state: DoorState,
    door: JsonObject,
    at: str,
    previous: DoorLiveView | None,
    caps: DeviceCaps,
) -> None:
    """维护会话与出水时段：创建、推进与结束。

    `assigned_at` 及其来源由 [_assigned_at] 一并返回：优先将设备上报的 `openTime` 加时钟偏差
    平移回真实分配时刻；无法获取偏差时回退至本帧时刻，并标记为观测下界。

    **优先检查盲区**：相邻两帧间隔超过单次占用的物理上限（设备值，[contracts.DeviceCaps]）时，
    盲区前后的状态不可视为连续。前一会话在服务端最后观测到它的时刻结束，本帧仍占用时则新建会话；
    否则数据库中的过期占用（浴室 App 停止、人员已离开）会被视为持续占用，导致会话永不结束、
    起点位于数小时前。
    """
    gap = _gap(previous, at)

    if gap > caps.session_cap_s and previous is not None:
        stale = crud.get_open_session(session, device_id, door_no)
        if stale is not None:
            _close(session, stale, door, str(previous["reported_at"]), True, caps)

    if state not in OCCUPIED_STATES:
        # 空闲状态：仅当上一帧仍为占用态时才可能存在需结束的会话。该条件使大部分帧免于查询，
        # 因为每帧包含多个喷头且空闲帧占多数。等价性由"每帧均处理"保证：会话不会在两次观测之间
        # 被创建且无人关闭，因为创建会话的帧会写入会话记录。
        #
        # 该条件同样覆盖跨盲区情形：此时上一帧仍为占用态，仍会执行查询。
        if previous is not None and str(previous["state"]) in OCCUPIED_STATES:
            open_session = crud.get_open_session(session, device_id, door_no)
            if open_session is not None:
                _close(session, open_session, door, at, False, caps)
        return

    open_session = crud.get_open_session(session, device_id, door_no)
    card_no, cert_no = _occupant(door)
    continued = open_session is not None and str(open_session["cert_no"]) == cert_no
    assigned: str
    if open_session is None:
        assigned, source = _assigned_at(door, at, device_id, previous, caps)
        session_id = crud.open_session(session, device_id, door_no, card_no, cert_no, _moment(assigned), source)
    elif not continued:
        # 换人：先结束原会话，再创建新会话。新会话起点同样可平移得到（新用户刚分配，`open_time` 由其写入）。
        # 换人判据使用证件号而非卡号：该设备无卡，实测 235270 个喷头帧中 cardno 非 0 的记录为 0，
        # 使用卡号比较无法检出任何换人（13 次换人将全部漏检）。
        _close(session, open_session, door, at, False, caps)
        assigned, source = _assigned_at(door, at, device_id, previous, caps)
        session_id = crud.open_session(session, device_id, door_no, card_no, cert_no, _moment(assigned), source)
    else:
        session_id = int(open_session["id"])
        assigned = str(open_session["assigned_at"])

    _maintain_segment(session, device_id, door_no, session_id, assigned, door, at, caps)
    _advance_session(session, device_id, door_no, session_id, door, at, gap, caps)


def _maintain_segment(
    session: Session,
    device_id: str,
    door_no: int,
    session_id: int,
    assigned_at: str,
    door: JsonObject,
    at: str,
    caps: DeviceCaps,
) -> None:
    """维护当前出水时段：开启时段、结束时时段，或根据设备数据反推时段。

    - **正在出水**（`in_time` 非空）且不存在进行中的时段：创建时段。起点优先由设备上报的
      `in_time` 平移得到；出水期间该值即为本段起点，平移后时长可直接由两个读数之差计算，
      无需知道期间暂停次数。若平移结果越界则回退至本帧时刻：开阀不可能早于分配，也不可能晚于
      服务端观测到该帧的时刻。
    - **不在出水**（`in_time` 被清空）且存在进行中的时段：设备已完成本段结算，可确定时长
      （见 [_close_segment]）。
    - **不在出水**且本会话尚无任何时段：根据设备数据反推（见 [_derive_segment]）。
    """
    segment = crud.get_open_segment(session, device_id, door_no)
    if door.get("in_time"):
        if segment is None:
            opened = device_clock.to_server(door.get("in_time"), device_id) or at
            if not (assigned_at <= opened <= at):
                opened = at
            crud.open_segment(session, session_id, device_id, door_no, _moment(opened), str(door.get("in_time")))
        return
    if segment is not None:
        _close_segment(session, segment, door, at, caps)
        return
    _derive_segment(session, device_id, door_no, session_id, assigned_at, door, at)


def _advance_session(
    session: Session,
    device_id: str,
    door_no: int,
    session_id: int,
    door: JsonObject,
    at: str,
    gap: int,
    caps: DeviceCaps,
) -> None:
    """将会话推进至本帧。

    `total_flow_s` 为已结束时段之和加上进行中时段的当前时长：会话总时长由各时段累加得到，
    不另行构造合成数据；时段是唯一记录出水的数据。进行中的时段尚未结束、没有最终长度，
    但"从开阀到当前时刻"属于已观测事实；若不计入，正在淋浴的用户时长将为 0。上界取单次出水的
    物理上限，超出部分缺少证据，不予计入。

    `device_flow_s` 取设备累计值（在暂停时累加、释放时归零，因此通过 MAX 收敛）。

    `observed_span` 为单向标记：`gap` 超过单次占用上限时永久置位；断开一次之后，后续的
    连续观测无法补回丢失的时段。
    """
    segments = crud.segments_of_session(session, session_id)
    open_segment = crud.get_open_segment(session, device_id, door_no)
    in_flight = (
        min(seconds_between(str(open_segment["opened_at"]), at), caps.session_cap_s) if open_segment is not None else 0
    )
    crud.touch_session(
        session,
        session_id,
        seen=True,
        at=_moment(at),
        total_flow_s=sum(int(s["flow_s"]) for s in segments) + in_flight,
        device_flow_s=as_int(door.get("bath_time_s")),
        gap=gap > caps.session_cap_s,
    )


def _close(
    session: Session,
    open_session: DoorSessionView,
    door: JsonObject,
    at: str,
    gap: bool,
    caps: DeviceCaps,
) -> None:
    """结束一次会话：先完成本帧的时段收尾，再结束会话。

    `gap` 表示本次结束源于发现盲区（而非观测到喷头空闲）。该值写入 `observed_span`：
    该标记只增不减，后续查看记录时应明确期间存在缺失观测。

    结束帧本身可能仍包含出水证据："开阀状态下直接离开"时设备的 `inTime` 已清零，
    释放又将 `bathTime` 一并归零；该次出水的唯一痕迹是服务端上一帧仍观测到正在出水，
    这需要根据是否存在进行中的时段识别（见 [_maintain_segment] 的第二种情形）。

    `last_seen_at` 在此处保持不变：它记录最后一次确认仍被占用的时刻，而本帧恰好证明
    已不再占用。两者之差即本次观测盲区的大小。

    不记录结束原因：浴室 App 在主动离开与超时释放时执行同一套清零语句，服务端没有依据
    区分，强行区分属于编造数据。
    """
    session_id = int(open_session["id"])
    device_id = str(open_session["device_id"])
    door_no = int(open_session["door_no"])

    segment = crud.get_open_segment(session, device_id, door_no)
    if segment is not None:
        _close_segment(session, segment, door, at, caps)

    segments = crud.segments_of_session(session, session_id)
    flow = sum(int(s["flow_s"]) for s in segments)
    device_flow_s = max(int(open_session["device_flow_s"]), as_int(door.get("bath_time_s")))
    crud.touch_session(
        session, session_id, seen=False, at=_moment(at), total_flow_s=flow, device_flow_s=device_flow_s, gap=gap
    )
    crud.close_session(session, session_id, _moment(at), _segments_complete(segments, device_flow_s))
