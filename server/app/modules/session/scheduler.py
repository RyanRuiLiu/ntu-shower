"""后台任务的调度与执行，将判据（`policies.py`）接入实际时钟、队列与设备。

## 触发机制

帧为事件驱动（仅状态变更时上报），而"会话接近 20 分钟"属于时刻而非事件，纯事件驱动无法触发；
纯定时扫描需要为扫描间隔预留余量，会缩短用户的可用时长。因此采用两者结合，各负责其适用场景：

- **到点**：由一次性定时器提醒，每个喷头一个，指向下一个应执行操作的时刻。
- **状态变更**：由帧驱动重算，每收到一帧即重算该喷头下一次执行时刻。
- **续期第二步**（结算后的分配）：由帧驱动；喷头释放必然导致浴室 App 写库并产生帧，
  因此等待喷头空闲无需轮询。

## 每喷头单一计时器

一个喷头会随会话推进依次满足不同判据；任一时刻其状态及应执行操作的功能仅对应一个判据来源
（`policies.py` 中互不相交的匹配关系：一个状态仅对应一个功能）。每个喷头仅保留
**一个**定时器，指向下一个应执行操作的时刻；状态变更时重新计算即可自动纠正。

## 串行执行

`devices.actions.send_command_and_wait` 已按（设备，通道）加串行锁，assign 与 settle
同属 automation 通道，因此单条命令不会并发。决策串行由 `core.device_automation` 提供：
每设备一个队列及一个 worker，调度器、power 的 hold/重分配/恢复与手动分配/结算共用该边界，
任务在执行时读取服务端当前状态。若不串行，两场续期会交错执行（settle(A) settle(B) …
assign(A) assign(B)），power 的帧驱动重分配也会与续期同时基于同一份旧状态执行
（2026-12-10 23:48 的重复分配）。

## 通过领域层调用

结算与分配均经 `sessions.service` 的 `perform_settle` / `perform_assign`。该入口由所有调用方共用，
前置检查（可分配状态、重复会话、设备校验）均在其内部完成。**直接调用 `send_command_and_wait`
会绕过全部前置检查**，导致同一判据出现两个来源。

领域层拒绝分为两类：喷头仍被占用、用户仍有会话、用户已离开等属于"当前不满足条件"，保留待办并等待
下一帧（命令未下发，不属于重试）；设备离线、通道积压等属于实际故障，需要人工关注。

## 意图、终局与对账

续期为两步流程（结算 → 等待喷头空闲 → 补分配），第二步由帧驱动。但帧属于边沿事件，不保证到达：
设备仅在状态迁移时上报，若"喷头在结算命令执行期间已空闲"的帧发生在意图登记之前，此后喷头持续空闲
且无新帧，补分配将无法触发（2026-12-14 二楼 0052：结算成功，30 秒时限直到 3 分钟后有帧才判定过期）。

因此正确性不依赖"下一帧必然到达"，而基于以下三项事实：

- **意图写入数据库**：结算成功写入的 `settled` 行即"等待喷头空闲后补分配"的意图登记。
  它与结算成功在同一次 `_record` 中完成，不存在意图晚于事实的窗口，且持久保存
  （`job_runs` 保留期为 90 天，远大于任一时限）。
- **双触发、每次实时计算**：帧到达与对账轮（[reconcile_once]，由 core/background 按
  [RECONCILE_INTERVAL_S] 调用）均从 `job_runs` 重放窗口内的行，重新计算未闭环意图，
  并将未闭环项交给领域层。重复入队由执行器的同 key 合并与领域层前置条件拦截。
- **时限由时钟判定**：意图写入后，若在 [ASSIGN_PENDING_TIMEOUT_S] 内未闭环则记录
  `assign-expired` 并放弃，由对账轮判定，不依赖帧到达。

内存中的 `_attempted` 仅保留一项职责：记录本进程已执行操作的（设备，会话，功能），
阻止执行期与排队期的重复提交；跨进程部分由 `job_runs` 派生补齐，重启不丢失。
`skipped`（到点复查未通过）不属于已执行操作，其发生在执行操作之前，定时器会重新安排。

## 判据仅依据命令结果

命令返回 ok 仅表示设备完成该轮 UI 流程；浴室端拒绝（例如密码错误）时同样返回 ok
（`AutomationFlow.awaitTerminal` 的提示页分支返回 `reached = true`，见 `CommandScheduler.execute`
中 `error == null` 的分支）。因此服务端不判断浴室端是否接受，仅依据命令结果执行；
错误判断的后果是未能完成续期（该用户被浴室端释放并自行重新分配），不会产生额外副作用。
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Coroutine, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Protocol

from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.contracts import CommandOrigin, CommandOutcome, DeviceCaps, DoorState, JobOutcome, JobRun
from app.core import actions, device_automation, outcomes, problems
from app.core.clock import now_rfc3339, parse_rfc3339, shift_rfc3339
from app.core.logging import exc_info_text, log_event
from app.core.problems import ApiProblemError
from app.core.protocol import JsonObject
from app.db.base import utcnow
from app.db.session import session_scope
from app.modules.config import store as config_store
from app.modules.config.schemas import ConfigPushNotice
from app.modules.door import service as doors_service
from app.modules.session import service as sessions_service
from app.modules.session.policies import (
    JOB_AUTO_SETTLE,
    JOB_RENEW_SESSION,
    JOB_RENEW_WAIT,
    JOBS,
    JOBS_BY_KEY,
    Candidate,
    Trigger,
    decide,
    password_of,
    recheck,
    still_allowed,
)
from app.modules.session.schemas import AssignRequest, SettleRequest
from app.persistence import audit as audit_store

#: 结算成功（意图写入）至补分配闭环的时限（秒）。缺少该时限时，设备离线数小时后重新上线，
#: 第一帧会执行过期意图，为已经离开的用户创建会话。该值为机制时限而非业务配置，因此定义为常量：
#: 调整该值只会增加此类错误的发生概率。
ASSIGN_PENDING_TIMEOUT_S = 30.0

#: 对账轮间隔（秒）：取时限的一半，作为"无下一帧"场景下超时判定的误差上界。
RECONCILE_INTERVAL_S = 15.0

#: 意图派生回看 `job_runs` 的窗口（秒）。结算至补分配全链的物理上限远小于该值
#: （命令预算 60 秒加本时限），窗口取整小时以覆盖重启后重建场景；
#: 保留期为 90 天，窗口内的行均存在。
INTENT_WINDOW_S = 3600.0

#: 二步功能：结算后需要补分配；其余功能（自动结算）无第二步，`settled` 即终态。
_TWO_STEP_JOBS = frozenset(spec.key for spec in JOBS if spec.two_step)

#: 调度器各功能的命令来源标识；与用户配置的功能键一一对应，直接写入命令审计。
_ORIGIN_BY_JOB = {
    JOB_RENEW_WAIT: CommandOrigin.SESSION_SCHEDULER_RENEW_WAIT,
    JOB_RENEW_SESSION: CommandOrigin.SESSION_SCHEDULER_RENEW_SESSION,
    JOB_AUTO_SETTLE: CommandOrigin.SESSION_SCHEDULER_AUTO_SETTLE,
}

#: 闭环终态：意图登记后出现以下任一状态即不再补分配，成功、失败或明确放弃均属于终态。
#: `skipped` 为到点复查未通过（未执行操作，定时器重新安排），`assign-waiting` 为命令执行中
#: （等待下一帧确认），两者均不属于终态。
_INTENT_CLOSED = frozenset(JobOutcome) - {JobOutcome.SKIPPED, JobOutcome.ASSIGN_WAITING}

#: 执行操作后的终态集合（`_attempted` 派生口径）：出现即视为该（设备，会话，功能）已执行操作。
#: `skipped` 发生在执行操作之前，不计入。
_ATTEMPTED_OUTCOMES = frozenset(JobOutcome) - {JobOutcome.SKIPPED}

#: 结算时服务端已无法找到该学号占用中的喷头（`problems.NO_OCCUPIED_DOOR`），表示用户已离开
#: 或已自行结算，属于正常结束，不应产生告警。
#:
#: 以下两类不属于失败，仅表示当前不满足执行条件：喷头仍被占用（`DOOR_NOT_FREE`）、该学号名下仍有
#: 未结束会话（`DUPLICATE_SESSION`）。两类情况由领域层前置检查返回，命令未下发，
#: 因此等待下一帧不属于重试。
_WAIT_PROBLEMS = frozenset({problems.DOOR_NOT_FREE.code, problems.DUPLICATE_SESSION.code})
_DONE_PROBLEMS = frozenset({problems.NO_OCCUPIED_DOOR.code})

#: `door_live.state` 中已识别的取值。无法识别的状态按空闲处理：暂不执行操作，
#: 避免对未知状态下发命令。
_STATES = {state.value for state in DoorState}


# ── 待办 ──────────────────────────────────────────────────────────────────


class _Auditable(Protocol):
    """定义审计记录所需字段的协议。

    三种待办（结算、补分配、等待喷头空闲的待办）均实现该协议，因此写入数据表与记录日志处无需按待办类型分支。"""

    @property
    def device_id(self) -> str: ...

    @property
    def door_no(self) -> int: ...

    @property
    def cert_no(self) -> str: ...

    @property
    def job(self) -> str: ...

    @property
    def session_id(self) -> int: ...

    @property
    def threshold_s(self) -> int: ...

    @property
    def action(self) -> str: ...


@dataclass
class _SettleJob:
    """单次结算任务；续期类功能在结算成功后还需补一次分配。"""

    candidate: Candidate
    job: str
    threshold_s: int

    # 与 _AssignJob 暴露相同的只读字段，供审计记录统一读取，调用处无需按待办类型分支。
    @property
    def device_id(self) -> str:
        return self.candidate.device_id

    @property
    def door_no(self) -> int:
        return self.candidate.door_no

    @property
    def cert_no(self) -> str:
        return self.candidate.cert_no

    @property
    def session_id(self) -> int:
        return self.candidate.session_id

    @property
    def action(self) -> str:
        return actions.SESSION_SETTLE


@dataclass
class _AssignJob:
    """补执行一次分配；`session_id` 为被结算的会话标识，续期两步流程共用该标识以便追踪。"""

    device_id: str
    door_no: int
    cert_no: str
    password: str
    job: str
    session_id: int
    threshold_s: int

    @property
    def action(self) -> str:
        return actions.SESSION_ASSIGN


@dataclass
class _Planned:
    """已排定的触发计划，包含定时器句柄与计划内容，供查询接口读取。

    若仅保存句柄，计划信息（候选与判据）只存在于 `call_at` 的闭包中，外部无法读取。
    """

    at: float
    """触发时刻，使用事件循环的单调时钟。"""
    candidate: Candidate
    trigger: Trigger
    handle: asyncio.TimerHandle


class _DeviceWorker:
    """单台设备的调度状态，包括定时器与喷头级去重。

    任务排队与执行由 `core.device_automation` 负责；本类仅保存调度器自身的计划。
    """

    def __init__(self, device_id: str) -> None:
        self.device_id = device_id
        #: 进行中的喷头：同一喷头不重复安排待办。
        self.busy: set[int] = set()
        #: door_no → 该喷头下一个触发计划（句柄与计划共存，见 [_Planned]）。
        self.timers: dict[int, _Planned] = {}


_workers: dict[str, _DeviceWorker] = {}

#: (设备, 会话, 功能) → 本进程已执行操作。阻止执行期与排队期的重复提交；跨进程部分
#: 由 `job_runs` 派生（[_attempted_keys]），重启不丢失。**键中必须包含设备**：
#: 会话 id 在全库自增，仅按 (会话, 功能) 记录时，设备 A 的帧会清除设备 B 的记录。
_attempted: set[tuple[str, int, str]] = set()

_running = False

#: 定时器与对账触发的异步任务：保留强引用直到完成（避免任务被提前回收），停止时取消。
_tasks: set[asyncio.Task[None]] = set()

#: 帧驱动的调度重算请求：按设备合并，避免连续帧重复排队（ADR-0029）。
_dirty_devices: set[str] = set()
_running_devices: set[str] = set()


def _record(
    outcome: str,
    message: str,
    subject: _Auditable,
    *,
    level: str = "INFO",
    reason: str = "",
    **extra: object,
) -> None:
    """记录后台任务终态，委托 audit 的唯一写入路径（日志与审计表共用同一路径）。

    待办对象的字段与记录所需字段一致（见 [_Auditable]）：`job` / `action` / `session_id`
    / `threshold_s` 均为数据库列，因此此处无需按类型或功能分支。
    """
    audit_store.record_job_run(
        event=f"job.{outcome}",
        message=message,
        level=level,
        device_id=subject.device_id,
        door_no=subject.door_no,
        cert_no=subject.cert_no,
        job=subject.job,
        outcome=outcome,
        action=subject.action,
        session_id=subject.session_id,
        reason=reason,
        threshold_s=subject.threshold_s,
        extra=extra,
    )


def _worker(device_id: str) -> _DeviceWorker:
    worker = _workers.get(device_id)
    if worker is None:
        worker = _DeviceWorker(device_id)
        _workers[device_id] = worker
    return worker


def _now_s() -> float:
    return asyncio.get_running_loop().time()


# ── 取数：只读派生层 ──────────────────────────────────────────────────────


def _snapshots(session: Session, device_id: str, caps: DeviceCaps) -> list[Candidate]:
    """这台设备上此刻所有未结束的会话，连同判据要用的现态。

    取数一律经 `doors` 域公开的功能，不读它的表：会话、现态、串的划断规则都是它的
    事情——读了就等于把两套真相都摆上台面。

    现态的关阀时刻已经过钟偏差换算，所以**设备还没有偏差记录时它是空的**（测试里要
    显式建立，否则测的不是线上的样子；线上连上后一个往返内就有，且跨重启持久化）。
    """
    live = doors_service.live_doors(session, device_id)
    found: list[Candidate] = []
    for door_session in doors_service.open_sessions(session, device_id):
        row = live.get(door_session.door_no)
        if row is None:
            continue  # 会话仍存在、喷头当前状态缺失：不判定，等待下一帧。
        found.append(
            Candidate(
                session_id=door_session.session_id,
                device_id=device_id,
                door_no=door_session.door_no,
                cert_no=door_session.cert_no,
                state=DoorState(row.state) if row.state in _STATES else DoorState.FREE,
                assigned_at=door_session.assigned_at,
                paused_at=row.close_time,
                run_started_at=doors_service.run_started_at(
                    session, device_id, door_session.door_no, door_session.cert_no, caps.in_space_cap_s
                ),
            )
        )
    return found


def _attempted_keys(history: list[JobRun]) -> set[tuple[str, int, str]]:
    """窗口内已执行过操作的 (设备, 会话, 功能) 集合，包含上一进程产生的记录，重启后保留。"""
    keys: set[tuple[str, int, str]] = set()
    for row in history:
        if JobOutcome(row["outcome"]) not in _ATTEMPTED_OUTCOMES:
            continue
        keys.add((row["device_id"] or "", row["session_id"] or 0, row["job"]))
    return keys


def _open_intents(history: list[JobRun]) -> list[JobRun]:
    """未闭环的意图行：`settled` 之后没有出现过任何终局的。

    按 id 升序重放：`settled` 登记意图，终局弹出，`skipped` 与 `assign-waiting`
    既不登记也不闭合。同一 (设备, 会话, 功能) 只会有一轮——补分配建立的是新会话。
    """
    open_intents: dict[tuple[str, int, str], JobRun] = {}
    for row in history:
        outcome = JobOutcome(row["outcome"])
        if outcome in (JobOutcome.SKIPPED, JobOutcome.ASSIGN_WAITING):
            continue
        key = (row["device_id"] or "", row["session_id"] or 0, row["job"])
        if outcome is JobOutcome.SETTLED:
            open_intents[key] = row
        else:
            open_intents.pop(key, None)
    return list(open_intents.values())


def _intent_job(row: JobRun) -> _AssignJob:
    """由意图记录转换为补分配待办及审计字段；`password` 由执行方实时查询名单，此处不携带。"""
    return _AssignJob(
        device_id=row["device_id"] or "",
        door_no=row["door_no"] or 0,
        cert_no=row["cert_no"] or "",
        password="",
        job=row["job"],
        session_id=row["session_id"] or 0,
        threshold_s=row["threshold_s"] or 0,
    )


def _plan(
    session: Session,
    device_id: str,
    caps: DeviceCaps,
    attempted: set[tuple[str, int, str]],
    now_s: float | None = None,
) -> dict[int, tuple[float, Candidate, Trigger]]:
    """返回该设备每个喷头的下一触发计划：`door_no → (触发时刻, 候选, 触发条件)`。

    caps 为该设备的浴室 App 参数上限（由组合根注入的 [caps_for] 按设备获取）：续期阈值
    与串划分均随之变化。`attempted` 为"已执行操作"全集（本进程的 [_attempted] 加
    `job_runs` 派生部分），命中的任务不再安排。
    """
    config = config_store.effective(session, device_id)
    now = now_rfc3339()
    base = _now_s() if now_s is None else now_s
    planned: dict[int, tuple[float, Candidate, Trigger]] = {}
    for candidate in _snapshots(session, device_id, caps):
        trigger = decide(candidate, config, now, caps)
        if trigger is None:
            continue
        if (candidate.device_id, candidate.session_id, trigger.job) in attempted:
            continue  # 该会话的该功能已执行操作，不再安排。
        at = base + trigger.delay_s
        current = planned.get(candidate.door_no)
        if current is None or at < current[0]:
            planned[candidate.door_no] = (at, candidate, trigger)
    return planned


def _history(session: Session, device_id: str | None, now: datetime) -> list[JobRun]:
    """意图派生的数据读取：窗口内全部二步功能的记录（`device_id` 缺省时读取全部设备）。"""
    since = now - timedelta(seconds=INTENT_WINDOW_S)
    return audit_store.list_window_job_runs(session, _TWO_STEP_JOBS, since, device_id)


# ── 挂钩点：帧到达、配置保存 ──────────────────────────────────────────────


#: 设备上限提供器：由组合根装配（devices 域按 facts 换算），本域不导入 devices。
#: 上行契约由组合根装配，与 config_notifier 相同。未装配时拒绝启动（[start]）：
#: 按设备取值属于判据的一部分，静默回退默认值会导致判据悄然漂移。
_caps_provider: Callable[[Session, str], DeviceCaps] | None = None


def register_caps_provider(provider: Callable[[Session, str], DeviceCaps]) -> None:
    """登记设备上限提供器；组合根在 [start] 之前调用，重复登记时以最后一次为准。"""
    global _caps_provider
    _caps_provider = provider


def caps_for(session: Session, device_id: str) -> DeviceCaps:
    """设备上限提供器（devices 域按 facts 换算，经组合根注入）。

    本域不导入 devices；上行契约由组合根装配，与 config_notifier 相同。
    """
    assert _caps_provider is not None  # [start] 已校验；未启动的挂钩路径不会进入此处。
    return _caps_provider(session, device_id)


def _device_attempted(device_id: str) -> set[tuple[str, int, str]]:
    """在事件循环线程获取本进程在该设备上的已执行操作快照，供线程池读取（集合不跨线程共享）。"""
    return {key for key in _attempted if key[0] == device_id}


def _load_plan(
    device_id: str, now_s: float, in_process: set[tuple[str, int, str]]
) -> tuple[dict[int, tuple[float, Candidate, Trigger]], list[JobRun], datetime, set[int]]:
    """在线程池中读取一次计划、历史与未结束会话：每帧执行一次数据库读取（ADR-0029）。

    `now_s` 为事件循环时钟的当前时刻，`in_process` 为本进程已执行操作快照；两者均由调用方
    在事件循环线程获取后传入（线程内无法获取循环时钟，内存集合也不跨线程共享）。
    """
    now = utcnow()
    with session_scope() as session:
        open_ids = {item.session_id for item in doors_service.open_sessions(session, device_id)}
        history = _history(session, device_id, now)
        attempted = _attempted_keys(history) | in_process
        planned = _plan(session, device_id, caps_for(session, device_id), attempted, now_s)
    return planned, history, now, open_ids


def _open_intents_for_all(now: datetime) -> list[JobRun]:
    with session_scope() as session:
        return _open_intents(_history(session, None, now))


def _effective_config(device_id: str) -> JsonObject:
    with session_scope() as session:
        return config_store.effective(session, device_id)


def _recheck_state(device_id: str, session_id: int) -> tuple[JsonObject, Candidate | None]:
    with session_scope() as session:
        config = config_store.effective(session, device_id)
        fresh = {item.session_id: item for item in _snapshots(session, device_id, caps_for(session, device_id))}.get(
            session_id
        )
    return config, fresh


async def on_frame(device_id: str) -> None:
    """单帧派生完成后，重新计算该设备各喷头的下一触发时刻，并推进未闭环意图。

    数据库读取在线程池中完成；定时器更新与入队操作在事件循环中执行。清理已结束会话、重算计划与
    意图派生共用同一次数据读取，即每帧一次数据库读取；写入操作（记录终态）与入队在读取事务之外执行。
    """
    if not _running:
        return
    planned, history, now, open_ids = await run_in_threadpool(
        _load_plan, device_id, asyncio.get_running_loop().time(), _device_attempted(device_id)
    )
    _forget_attempted(device_id, open_ids)
    _apply_plan(device_id, planned)
    intents = [row for row in _open_intents(history) if (row["device_id"] or "") == device_id]
    await _flush_intents(device_id, intents, now)


def schedule_on_frame(device_id: str) -> None:
    """帧到达后的调度重算请求：按设备合并，异步执行，不阻塞帧回执。

    执行期间再次到达的帧仅标记为待执行，当前循环结束后再执行一轮；不丢弃任何一次状态变化。
    """
    if not _running:
        return
    _dirty_devices.add(device_id)
    if device_id in _running_devices:
        return
    _running_devices.add(device_id)
    _spawn(_drain_frame_updates(device_id))


async def _drain_frame_updates(device_id: str) -> None:
    try:
        while device_id in _dirty_devices:
            _dirty_devices.discard(device_id)
            await on_frame(device_id)
    finally:
        _running_devices.discard(device_id)


async def reload() -> None:
    """配置保存后重新计算全部定时器：阈值与名单均已变更，保存后立即生效。"""
    if not _running:
        return
    for device_id in list(_workers):
        await reschedule(device_id)


async def on_config_change(_revision: int, _device_ids: Sequence[str]) -> list[ConfigPushNotice]:
    """配置保存后的下游处理之一（经 config.notifier 在组合根注册）。

    定时器重算无条件执行：服务端自身的配置键（阈值、名单）也包含在配置中，保存后立即生效。
    设备推送由另一订阅者（devices.push.on_config_change）处理：两项职责分属两个模块，
    删除 sessions 不影响配置推送，反之亦然。参数为订阅者协议的统一结构（推送订阅者需要使用），
    本订阅者仅重载定时器，不消费这些参数。
    """
    await reload()
    return []


async def reschedule(device_id: str) -> None:
    """重新计算该设备的定时器；配置保存与单次执行完成后均调用。

    **仅处理定时器**：未闭环意图由 [on_frame] 与 [reconcile_once] 推进。若在此处理，
    一次"前置条件未满足"的分配会在 worker 收尾时再次触发刷新并重新安排，形成自触发循环。
    """
    if not _running:
        return
    planned, _history_rows, _now, open_ids = await run_in_threadpool(
        _load_plan, device_id, asyncio.get_running_loop().time(), _device_attempted(device_id)
    )
    _forget_attempted(device_id, open_ids)
    _apply_plan(device_id, planned)


async def reconcile_once() -> None:
    """对账轮：由 core/background 每 [RECONCILE_INTERVAL_S] 调用一次。

    帧为边沿事件，不保证到达，而补分配时限由时钟判定；该轮用于覆盖"无下一帧"的失效场景：
    已结算但未等到喷头空闲帧的意图，在此补执行或按时限记录为放弃。与帧路径共用
    同一派生逻辑（[_open_intents]）与同一执行器；重复入队由执行器的同 key 合并及
    领域层前置条件拦截。此处不枚举设备：按意图行的 device_id 分组，离线或未受信设备的
    命令由领域层校验拒绝，终态写入后即闭环。
    """
    if not _running:
        return
    now = utcnow()
    intents = await run_in_threadpool(_open_intents_for_all, now)
    by_device: dict[str, list[JobRun]] = {}
    for row in intents:
        by_device.setdefault(row["device_id"] or "", []).append(row)
    for device_id, rows in by_device.items():
        await _flush_intents(device_id, rows, now)


def _apply_plan(device_id: str, planned: dict[int, tuple[float, Candidate, Trigger]]) -> None:
    """将计划应用到定时器：不在计划中的取消，计划中的重新挂载；纯内存操作，不访问数据库。"""
    worker = _worker(device_id)
    loop = asyncio.get_running_loop()

    for door_no, existing in list(worker.timers.items()):
        if door_no not in planned:
            existing.handle.cancel()
            worker.timers.pop(door_no, None)

    for door_no, (at, candidate, trigger) in planned.items():
        previous = worker.timers.get(door_no)
        if previous is not None:
            previous.handle.cancel()
        worker.timers[door_no] = _Planned(
            at=at,
            candidate=candidate,
            trigger=trigger,
            handle=loop.call_at(at, _fire, device_id, candidate, trigger),
        )


def _forget_closed_sessions(session: Session, device_id: str) -> None:
    """会话结束时清除其在 `_attempted` 中的记录。

    保留记录会导致集合持续增长；清除是安全的：已结束会话不会再次触发，新会话拥有独立的 `session_id`。
    """
    _forget_attempted(device_id, {item.session_id for item in doors_service.open_sessions(session, device_id)})


def _forget_attempted(device_id: str, open_ids: set[int]) -> None:
    """在事件循环上清理已结束会话的 `_attempted` 记录（集合只由循环线程修改）。"""
    for key in [item for item in _attempted if item[0] == device_id and item[1] not in open_ids]:
        _attempted.discard(key)


def snapshot() -> list[dict[str, object]]:
    """返回调度器当前计划快照，包含每个已排定触发时刻及其判定依据。

    用于运维可观测性（概览页的后台任务卡），为只读接口：计划由 `reschedule` 维护，此处仅
    输出当前计划，不执行判断，避免判据出现第二处引用。每行包含喷头当前状态、会话编号、判据的
    起算时刻与阈值，供面板说明等待对象、触发时刻与判定依据；触发时刻使用事件循环的单调时钟，
    转换为服务端 RFC 3339 格式便于展示；`time.monotonic()` 与 `loop.time()` 同源
    （asyncio 默认循环的内部时钟即为此），因此同步路由的线程池中也可完成换算。
    """
    now = time.monotonic()
    entries = sorted(
        (planned.at, device_id, door_no, planned.candidate, planned.trigger)
        for device_id, worker in _workers.items()
        for door_no, planned in worker.timers.items()
    )
    rows: list[dict[str, object]] = []
    for at, device_id, door_no, candidate, trigger in entries:
        spec = JOBS_BY_KEY[trigger.job]
        started = candidate.assigned_at if spec.start == "assigned_at" else candidate.paused_at
        # 本轮链的用量上限随功能而异（预约续期有上限，其余无）；与起算时刻一并返回，
        # 供面板说明本轮链的结束时刻。上限已定义为常量，此处不再读取配置。
        max_duration = spec.max_duration_s
        rows.append(
            {
                "device_id": device_id,
                "door_no": door_no,
                "cert_no": candidate.cert_no,
                "job": trigger.job,
                "at": shift_rfc3339(now_rfc3339(), at - now),
                "state": candidate.state.value,
                "session_id": candidate.session_id,
                "started_at": started or "",
                "threshold_s": trigger.threshold_s,
                "run_started_at": candidate.run_started_at,
                "max_duration_s": max_duration,
            }
        )
    return rows


# ── 到点与入队 ────────────────────────────────────────────────────────────


def _spawn(coro: Coroutine[Any, Any, None]) -> None:
    """在事件循环上创建任务并保留强引用，任务完成后移除引用。"""
    task: asyncio.Task[None] = asyncio.get_running_loop().create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_on_task_done)


def _on_task_done(task: asyncio.Task[None]) -> None:
    """任务完成回调：移除引用；未预期异常记录日志，不得静默丢弃。"""
    _tasks.discard(task)
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        log_event(
            "ERROR",
            "scheduler.task-failed",
            "调度后台任务异常",
            error=exc_info_text() or str(exc),
        )


def _fire(device_id: str, candidate: Candidate, trigger: Trigger) -> None:
    """定时器触发回调：移除定时器并创建复查任务；该回调不直接访问数据库（ADR-0029）。"""
    _worker(device_id).timers.pop(candidate.door_no, None)
    _spawn(_fire_async(device_id, candidate, trigger))


async def _fire_async(device_id: str, candidate: Candidate, trigger: Trigger) -> None:
    """在触发时刻执行复查并入队；数据库读取在线程池执行，入队在事件循环执行。"""
    config, fresh = await run_in_threadpool(_recheck_state, device_id, candidate.session_id)
    reason = recheck(fresh, expected=candidate, trigger=trigger, config=config, now=now_rfc3339())
    if reason is not None:
        await run_in_threadpool(
            _record,
            "skipped",
            "触发时刻复查未通过，已跳过本次操作",
            _SettleJob(candidate=candidate, job=trigger.job, threshold_s=trigger.threshold_s),
            reason=reason,
        )
        await reschedule(device_id)
        return

    _enqueue_settle(fresh or candidate, trigger.job, trigger.threshold_s)


def _enqueue_settle(candidate: Candidate, job: str, threshold_s: int) -> None:
    """将单次结算提交至该设备的共享执行器；同一喷头已有进行中任务时不重复提交。"""
    worker = _worker(candidate.device_id)
    if candidate.door_no in worker.busy:
        return
    worker.busy.add(candidate.door_no)
    settle = _SettleJob(candidate=candidate, job=job, threshold_s=threshold_s)
    key = f"session:{candidate.session_id}:{job}:{candidate.door_no}"
    if not device_automation.submit(
        candidate.device_id,
        key,
        _settle_factory(settle),
        origin=_ORIGIN_BY_JOB[job],
    ):
        worker.busy.discard(candidate.door_no)


def _enqueue_assign(job: _AssignJob) -> None:
    worker = _worker(job.device_id)
    if job.door_no in worker.busy:
        return
    worker.busy.add(job.door_no)
    key = f"session:{job.session_id}:{job.job}:assign:{job.door_no}"
    if not device_automation.submit(
        job.device_id,
        key,
        _assign_factory(job),
        origin=_ORIGIN_BY_JOB[job.job],
    ):
        worker.busy.discard(job.door_no)


def _settle_factory(job: _SettleJob) -> Callable[[device_automation.JobContext], Awaitable[None]]:
    async def run(_context: device_automation.JobContext) -> None:
        await _run_settle_job(job)

    return run


def _assign_factory(job: _AssignJob) -> Callable[[device_automation.JobContext], Awaitable[None]]:
    async def run(_context: device_automation.JobContext) -> None:
        await _run_assign_job(job)

    return run


async def _run_settle_job(job: _SettleJob) -> None:
    try:
        await _perform_settle(job)
    except Exception as exc:  # noqa: BLE001 - 单次失败不得终止该设备的处理
        await run_in_threadpool(_record, "failed", "后台任务执行异常", job, level="ERROR", error=str(exc))
    finally:
        _release_door(job.device_id, job.door_no)
        await reschedule(job.device_id)


async def _run_assign_job(job: _AssignJob) -> None:
    try:
        await _perform_assign(job)
    except Exception as exc:  # noqa: BLE001 - 单次失败不得终止该设备的处理
        await run_in_threadpool(_record, "failed", "后台任务执行异常", job, level="ERROR", error=str(exc))
    finally:
        _release_door(job.device_id, job.door_no)
        await reschedule(job.device_id)


def _release_door(device_id: str, door_no: int) -> None:
    worker = _workers.get(device_id)
    if worker is not None:
        worker.busy.discard(door_no)


# ── 执行 ──────────────────────────────────────────────────────────────────


async def _perform_settle(job: _SettleJob) -> None:
    """执行单次结算；失败即停止，不重试。

    **通过领域层执行**：`sessions.service` 的 `perform_settle` 为所有调用方共用的入口，
    包含前置检查；在此重复实现会导致同一判据出现两个来源。
    """
    candidate = job.candidate
    job_name = job.job
    _attempted.add((candidate.device_id, candidate.session_id, job_name))

    config = await run_in_threadpool(_effective_config, candidate.device_id)
    still = still_allowed(candidate.cert_no, job_name, config)
    if still is not None:
        await run_in_threadpool(_record, "skipped", "下发前复查未通过，已跳过本次操作", job, reason=still)
        return

    password = password_of(config, job_name, candidate.cert_no)
    if not password:
        # 名单包含该学号但缺少凭证，无法下发操作；属于配置缺失，需人工处理。
        await run_in_threadpool(_record, "no-password", "名单包含该学号但缺少对应凭证", job, level="ERROR")
        return

    try:
        result = await sessions_service.perform_settle(
            candidate.device_id, SettleRequest(cert_no=candidate.cert_no, password=password)
        )
    except ApiProblemError as error:
        await run_in_threadpool(_report_problem, error, job)
        return

    if result.get("status") != outcomes.OK.value:
        await run_in_threadpool(_report_outcome, result, job)
        return

    await run_in_threadpool(
        _record,
        "settled",
        "续期已结算，等待喷头空闲后补分配" if JOBS_BY_KEY[job_name].two_step else "自动结算已下发",
        job,
    )
    # 两步功能的待补分配意图至此已登记：上述 `settled` 写入数据库即意图登记时刻，
    # 与结算成功同事务，进程重启不丢失。补分配由帧与对账轮从 `job_runs` 派生推进
    # （[_flush_intents]），此处不保留进程内待办。
    if not JOBS_BY_KEY[job_name].two_step:
        return


async def _perform_assign(job: _AssignJob) -> None:
    """补执行一次分配；仅下发一次，不重试，结果由下一帧确认。"""
    try:
        result = await sessions_service.perform_assign(
            job.device_id, AssignRequest(door_no=job.door_no, cert_no=job.cert_no, password=job.password)
        )
    except ApiProblemError as error:
        if error.problem.code in _WAIT_PROBLEMS:
            # 喷头尚未空闲或该学号名下仍有未结束会话：命令未下发，保留意图等待下一帧，
            # 不属于重试（重试指重复下发同一条命令）。
            await run_in_threadpool(
                _record, "assign-waiting", "当前不满足分配条件，等待下一帧", job, problem=error.problem.code
            )
            return
        await run_in_threadpool(_report_problem, error, job)
        return

    ok = result.get("status") == outcomes.OK.value
    await run_in_threadpool(
        _record,
        "assigned" if ok else "assign-failed",
        "续期已补分配" if ok else "续期补分配失败，请人工确认",
        job,
        level="INFO" if ok else "WARNING",
        status=str(result.get("status")),
        reason_code=str(result.get("reason_code") or "-"),
    )


def _report_problem(error: ApiProblemError, subject: _Auditable) -> None:
    """处理领域层前置检查拒绝：区分当前不满足条件与实际故障。

    前者（喷头仍被占用、用户仍有会话、用户已离开）属于正常情况，记录 INFO 即可；后者需要人工关注，
    表示后台任务未完成，喷头将持续被占用直至浴室端自行释放。
    """
    code = error.problem.code
    expected = code in _WAIT_PROBLEMS or code in _DONE_PROBLEMS
    _record(
        "not-applicable" if expected else "rejected",
        "当前不满足执行条件，已跳过" if expected else "领域层拒绝本次后台任务，请人工确认",
        subject,
        level="INFO" if expected else "WARNING",
        problem=code,
        detail=error.detail,
    )


def _report_outcome(result: CommandOutcome, subject: _Auditable) -> None:
    """记录命令已下发但未成功。

    仅以命令结果为依据（见模块文档）：命令返回 ok 仍可能被浴室端拒绝，此类未完成续期的情况不单独追究；
    实际失败（设备过程阻塞、超时）需人工关注。
    """
    _record(
        "settle-failed",
        "结算失败，请人工确认",
        subject,
        level="WARNING",
        status=str(result.get("status")),
        reason_code=str(result.get("reason_code") or "-"),
        terminal_message=str(result.get("terminal_message") or ""),
    )


async def _flush_intents(device_id: str, intents: list[JobRun], now: datetime) -> None:
    """帧与对账轮共用的推进逻辑：未闭环的补分配意图按状态继续推进，超过时限的记录放弃，其余提交执行器。

    **此处不判断喷头是否空闲**：该判断由 `perform_assign` 的前置检查完成（`_require_assignable_door`
    与 `_reject_duplicate_session`），在其他位置重复实现会导致同一判据出现两个来源。此处仅负责入队，
    是否满足前置条件由领域层判定：拒绝为 `assign-waiting` 时留待下一帧或下一轮
    （见 `_perform_assign`），此时命令未下发，不计为重试。

    同一意图重复入队是安全的：执行器 key 包含会话与功能（排队中合并），领域层前置检查拦截
    执行中的重复提交；闭环以终态记录写入数据库为准，内存中不保留待办。凭证实时查询名单：
    结算至补分配期间名单可能已变更，`still_allowed` 的语义由名单本身表达：学号被移除后无法查到凭证，
    按配置缺失记录 `no-password` 闭环（与 [_perform_settle] 语义一致）。
    """
    if not _running:
        return

    config = await run_in_threadpool(_effective_config, device_id)

    for row in intents:
        occurred = parse_rfc3339(row["occurred_at"])
        if occurred is not None and (now - occurred).total_seconds() > ASSIGN_PENDING_TIMEOUT_S:
            await run_in_threadpool(
                _record, "assign-expired", "等待喷头空闲超时，已放弃本次分配", _intent_job(row), level="WARNING"
            )
            continue

        password = password_of(config, row["job"], row["cert_no"] or "")
        if not password:
            await run_in_threadpool(
                _record, "no-password", "名单包含该学号但缺少对应凭证", _intent_job(row), level="ERROR"
            )
            continue

        _enqueue_assign(
            _AssignJob(
                device_id=row["device_id"] or "",
                door_no=row["door_no"] or 0,
                cert_no=row["cert_no"] or "",
                password=password,
                job=row["job"],
                session_id=row["session_id"] or 0,
                threshold_s=row["threshold_s"] or 0,
            )
        )


# ── 生命周期 ──────────────────────────────────────────────────────────────


def start() -> None:
    global _running
    if _caps_provider is None:
        message = "设备上限提供器未装配：须经 register_caps_provider 注入（组合根职责），否则续期阈值将静默回退默认值"
        raise RuntimeError(message)
    _running = True
    log_event("INFO", "job.started", "后台任务已启动")


async def stop() -> None:
    global _running
    _running = False
    for task in list(_tasks):
        task.cancel()
    if _tasks:
        await asyncio.gather(*_tasks, return_exceptions=True)
    _tasks.clear()
    _dirty_devices.clear()
    _running_devices.clear()
    for worker in _workers.values():
        for planned in worker.timers.values():
            planned.handle.cancel()
        worker.timers.clear()
        worker.busy.clear()
    _workers.clear()
    _attempted.clear()
    log_event("INFO", "job.stopped", "后台任务已停止")
