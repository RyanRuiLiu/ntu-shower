"""后台任务的判据：判断何时应对哪个喷头执行操作。

**纯函数，不执行任何 I/O**，因此判据可逐条单元测试。此处错误会导致在错误时刻下发
修改数据的命令，影响大于机制错误。

三个功能分别对应一个互不相交的状态：等待中的预约、正在淋浴的会话、已关阀的暂停状态。
每个状态仅对应一个功能，因此同一喷头不会出现两条相互矛盾的判据；`decide` 仍取最早项，
但"最早"仅在相同状态内部具有意义。

**该边界为有意设计，并非巧合**。此前 `renew_session` 也匹配 `PAUSED`，与
`auto_settle` 竞争同一状态，依赖"续期优先"的静态优先级判定。结果是"关阀后释放喷头"对
名单内用户始终无法生效：关阀后的会话被视作"仍在淋浴"继续续期，喷头不释放，延长服务
也因"仍有未结束会话"迟迟不恢复。关阀后的处理由 `auto_settle` 唯一负责；续期仅处理
"水仍在流且会话接近浴室 App 强制释放点"的情形，这也与 `renew_session_enabled` 配置说明中的
"会话处于淋浴中"一致。

时间统一使用服务端时间轴的 RFC 3339 字符串；判据不读取设备时间轴（原因见 `core/device_clock`）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from app.contracts import DeviceCaps, DoorState
from app.core.clock import seconds_between
from app.core.protocol import JsonObject

JOB_RENEW_WAIT = "renew_wait"
JOB_RENEW_SESSION = "renew_session"
JOB_AUTO_SETTLE = "auto_settle"


@dataclass(frozen=True)
class JobSpec:
    """后台任务的参数定义。

    各功能的判据逻辑相同，JobSpec 仅承载差异参数，避免重复实现判据并确保各功能配置一致。
    """

    key: str
    enabled_key: str
    students_key: str
    """学生名单配置键；三份名单相互独立，同一用户可仅启用其中一个功能。

    名单是判断"允许对谁执行操作"的唯一来源：不在名单中则不执行任何操作；凭证与名单对应（见 students_of）。
    """
    margin_s: int | None
    """到点提前量（秒）；实际阈值等于设备对应上限减去 margin。与 threshold_s 二选一。

    取值依据：预约续期 30 秒，即在设备无水释放线前 30 秒执行操作；会话续期 60 秒，
    即在设备占用上限前 60 秒执行操作。上限因楼栋而异（六楼 30 分钟，其余 20 分钟），
    因此仅存储提前量，阈值按设备实时计算。
    """
    cap_field: str | None
    """margin 所用的设备上限字段名，取值来自 DeviceCaps。

    与 margin_s 成对出现；使用定值阈值时该字段为 None。
    """
    threshold_s: int | None
    """定值阈值（秒），用于与设备上限无关的功能。

    自动结算取 90 秒，为"人员离开后返回"的实测间隔预留余量。与 margin_s 二选一。
    """

    states: tuple[DoorState, ...]
    """该任务适用的喷头状态集合。"""
    start: Literal["assigned_at", "paused_at"]
    """起算时间字段：assigned_at 表示整场会话，paused_at 表示关阀时刻。"""
    max_duration_s: int | None
    """单次连续预约的时长上限（秒）；None 表示不限。从本串第一场起算，达到上限即停止。"""
    two_step: bool
    """标明续期是否采用两步流程。

    续期采用两步流程：先结算，待喷头空闲后再分配回同一喷头；自动结算仅执行前半步。
    """


#: 三个功能的状态互不相交，登记顺序不影响优先级；保留该顺序便于直接查看已注册功能。
JOBS: tuple[JobSpec, ...] = (
    JobSpec(
        key=JOB_RENEW_WAIT,
        enabled_key="renew_wait_enabled",
        students_key="renew_wait_students",
        margin_s=30,
        cap_field="in_space_cap_s",
        threshold_s=None,
        states=(DoorState.WAITING,),
        start="assigned_at",
        max_duration_s=1200,
        two_step=True,
    ),
    JobSpec(
        key=JOB_RENEW_SESSION,
        enabled_key="renew_session_enabled",
        students_key="renew_session_students",
        margin_s=60,
        cap_field="session_cap_s",
        threshold_s=None,
        states=(DoorState.BATHING,),
        start="assigned_at",
        max_duration_s=None,
        two_step=True,
    ),
    JobSpec(
        key=JOB_AUTO_SETTLE,
        enabled_key="auto_settle_enabled",
        students_key="auto_settle_students",
        margin_s=None,
        cap_field=None,
        threshold_s=90,
        states=(DoorState.PAUSED,),
        start="paused_at",
        max_duration_s=None,
        two_step=False,
    ),
)

JOBS_BY_KEY: dict[str, JobSpec] = {spec.key: spec for spec in JOBS}


@dataclass(frozen=True)
class Candidate:
    """判据所需的全部输入。"""

    session_id: int
    device_id: str
    door_no: int
    cert_no: str
    state: DoorState
    assigned_at: str
    """分配时刻，即会话起始时间。

    预约续期与会话续期均从该时刻起算，而非从开阀时刻起算，因为浴室 App 的上限约束整场会话。
    """
    paused_at: str
    """当前暂停段的关阀时刻；仅已暂停状态有值，自动结算从该时刻起算。

    取自 door_live.close_time（与 docs/architecture.md 中暂停时长的定义一致）。该值需按钟偏差换算，
    设备尚无偏差记录时为空；真实设备连接后一个往返内即产生（网关在 link.hello 之后立即主动 ping），
    且偏差跨重启持久化（device_clock.load），生产环境不会处于该空窗。测试须显式建立偏差记录。
    """
    run_started_at: str
    """本串第一场分配的起始时刻。

    预约续期的时长上限从该时刻起算，而非当前场次的 assigned_at；后者每次续期后都会变化，无法形成稳定上界。
    """


@dataclass(frozen=True)
class Trigger:
    """一条应执行操作的判据：功能类型、距触发剩余时间、当时生效的阈值。

    threshold_s 一并保留以写入审计表：配置不保留历史，事后无法查询当时生效的阈值，
    审计记录据此说明触发时刻的判定依据。
    """

    job: str
    delay_s: float
    threshold_s: int


def students_of(config: JsonObject, key: str) -> dict[str, str]:
    """读取指定名单配置，返回学号到凭证的映射。

    凭证与名单对应：三份名单各自完整，因此在名单中与拥有凭证等价，不会出现名单中存在用户却缺少凭证的情况。
    同一学号启用两个功能时需在两份名单中分别定义；该重复为有意设计，每份配置均可独立理解。

    学号必须与喷头上报的 cert_no 逐字符一致（包括前导零），否则视为不在名单中并静默跳过。
    两端空格一律移除：配置页提交时已处理一次，此处再次处理以覆盖直接调用接口的情形；
    两处处理必须一致，否则同一名单会被解释为不同的键，导致配置不生效。
    """
    value = config.get(key)
    if not isinstance(value, dict):
        return {}
    return {str(item).strip(): str(password).strip() for item, password in value.items()}


def password_of(config: JsonObject, job: str, cert_no: str) -> str:
    """返回指定功能名单中该学号的凭证；不在名单中时返回空字符串，不执行操作。"""
    return students_of(config, JOBS_BY_KEY[job].students_key).get(cert_no, "")


def decide(candidate: Candidate, config: JsonObject, now: str, caps: DeviceCaps | None = None) -> Trigger | None:
    """返回该喷头下一项应执行的操作；无操作时返回 None。

    caps 为该设备的浴室 App 参数上限：margin 类判据的阈值按该值实时计算，缺省时使用 fleet 通用值。
    返回值的 delay_s 表示距触发时刻的剩余时间；负数表示已超过触发时刻，调用方仍须执行操作，
    因为到达触发时刻仅表示需要检查，是否成立由 recheck 判定。
    """
    hits: list[Trigger] = []

    for spec in JOBS:
        if not config.get(spec.enabled_key):
            continue
        if candidate.cert_no not in students_of(config, spec.students_key):
            continue
        started = _started_at(candidate, spec, now)
        if started is None:
            continue
        threshold = _threshold(spec, caps or DeviceCaps())
        hits.append(Trigger(job=spec.key, delay_s=threshold - seconds_between(started, now), threshold_s=threshold))

    if not hits:
        return None
    return min(hits, key=lambda hit: hit.delay_s)


def _threshold(spec: JobSpec, caps: DeviceCaps) -> int:
    """返回该功能的实际阈值：定值阈值直接使用，margin 类为设备对应上限减去提前量。

    cap_field 为登记数据（DeviceCaps 的字段名，与 enabled_key 同形态），因此此处无需按功能分支。
    """
    if spec.margin_s is None:
        assert spec.threshold_s is not None  # 登记约束：margin_s 与 threshold_s 二选一。
        return spec.threshold_s
    assert spec.cap_field is not None
    return int(getattr(caps, spec.cap_field)) - spec.margin_s


def _started_at(candidate: Candidate, spec: JobSpec, now: str) -> str | None:
    """返回该判据的起算时刻；状态不匹配或时长已用尽时返回 None（不适用）。

    三个功能的差异均由 JobSpec 描述，此处无需按功能分支：适用状态、起算点与上限均为数据。
    起算点为空（已暂停但缺少关阀时刻）时无法判定，返回 None。

    时长上限比较 Candidate.run_started_at 到当前时刻的距离，即本次预约从开始到现在的总时长，
    而非续期次数；按次数计算会随阈值调整产生偏差。
    """
    if candidate.state not in spec.states:
        return None
    if (
        spec.max_duration_s is not None
        and candidate.run_started_at
        and seconds_between(candidate.run_started_at, now) >= spec.max_duration_s
    ):
        return None  # 已达时长上限：停止续期，由浴室端正常释放。
    started = candidate.assigned_at if spec.start == "assigned_at" else candidate.paused_at
    return started or None


def recheck(fresh: Candidate | None, expected: Candidate, trigger: Trigger, config: JsonObject, now: str) -> str | None:
    """在触发时刻重新确认判据是否仍然成立；通过返回 None，否则返回未通过原因。

    定时器仅用于到达触发时刻时提醒，不保证触发时刻的状态与计划计算时一致（用户离开、喷头被占用、名单变更等）。
    逐项核对后，任一项不成立即放弃本次操作，不产生告警。

    适用性须整体重新计算，而非仅比较是否变化：max_duration 这类上限在计划计算时可能尚未达到，
    到触发时刻已经超过。此处调用 _started_at 重新计算，后续增加条件时复查逻辑自动覆盖。
    """
    if fresh is None:
        return "会话已结束"
    if fresh.session_id != expected.session_id:
        return "会话已变更"
    if fresh.cert_no != expected.cert_no:
        return "用户已变更"
    if fresh.state is not expected.state:
        return f"状态已变更（{expected.state.value} → {fresh.state.value}）"
    if _started_at(fresh, JOBS_BY_KEY[trigger.job], now) is None:
        return "判据已不适用（起算点为空或时长上限用尽）"
    return still_allowed(fresh.cert_no, trigger.job, config)


def still_allowed(cert_no: str, job: str, config: JsonObject) -> str | None:
    """确认名单与开关是否仍允许对该学号执行指定功能。

    下单前须再次校验：复查与下单之间包含一次数据读取与一次排队，名单可能已经变更。
    """
    spec = JOBS_BY_KEY[job]
    if not config.get(spec.enabled_key):
        return "功能已关闭"
    if cert_no not in students_of(config, spec.students_key):
        return "不在名单中"
    return None
