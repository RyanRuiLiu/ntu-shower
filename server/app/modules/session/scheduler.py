"""后台任务的调度与执行：把判据（`policies.py`）接到真实的时钟、队列与设备上。

## 为什么不是定时扫描

帧是**事件驱动**的（状态变化才上报），而"会话逼近 20 分钟"是个**时间点**、不是事件：
纯事件驱动永远不触发。而纯定时扫描要为扫描间隔留余量——那等于让学生少洗那段时间。
所以两样都要，但各只做自己擅长的：

- **到点**由一次性定时器提醒（每喷头一个，指着"下一个该动手的时刻"）
- **状态变化**由帧驱动重算（帧一来就重算那个喷头该什么时候动手）
- **续期的第二步**（结算之后的分配）也由帧驱动：门被释放必然导致浴室 App 写库、必然
  出一帧，所以"等门变空闲"不需要轮询

## 为什么每喷头一个定时器

一个喷头会随会话推进依次落到不同的判据上；任一时刻它处于哪个状态、该由哪个功能动手，
判据只有一个出处（`policies.py` 的互不相交认领——一个状态只有一个主人）。每喷头只留
**一个**定时器、指着「下一个该动手的时刻」：状态一变就重算，它自己会纠正。

## 串行

`devices.actions.send_command_and_wait` 已经按 (设备, 通道) 加了串行锁，而 assign 与
settle 同属 automation 通道，所以**单条命令**不会并发。真正的决策串行由
`core.device_automation` 提供：每设备一个队列 + 一个 worker，调度器、power 的
hold/重分配/恢复与手动分配/结算共用这一条边界，任务在**执行时**才读服务端现态。
不串行的话两场续期会交错成 settle(A) settle(B) … assign(A) assign(B)，power 的
帧驱动重分配也会与续期互相踩到同一份旧状态（2026-12-10 23:48 的重复分配）。

## 走领域层，不另写一份判据

结算与分配都经 `sessions.service` 的 `perform_settle` / `perform_assign`——那是"所有调用
方共用"的入口，前置检查（可分配状态、重复会话、设备守卫）都在里面。**直接调
`send_command_and_wait` 会把那些前置整条绕过去**，等于同一个判据有两个出处。

领域层拒了要分两类：门还被占着、他还有会话、他已经走了，都只是"现在还不该做"，留待办等
下一帧（命令根本没下发，所以不是重试）；设备离线、通道积压那类才是真出问题，要人看见。

## 意图、终局与对账

续期是两步（结算 → 等门空闲 → 补分配），第二步由帧推动。但帧是**边沿**、不保证
到达：设备只在状态迁移时上报，而"门在结算命令执行期间就空了"的那一帧，会落在
意图登记之前——之后门一直空着、再无新帧，补分配就永远等不到触发（2026-12-14
二楼 0052：结算成功，30 秒时限却直到 3 分钟后有帧才被判过期）。

所以正确性不放在"下一帧一定会来"上，而放在三个事实上：

- **意图即落库**：结算成功写下的 `settled` 行就是"等门空补分配"的意图登记——
  它与结算成功是同一次 `_record`，不存在"意图晚于事实"的窗口，也天然持久
  （`job_runs` 保留期 90 天，远大于任何时限）。
- **双触发、每次现算**：帧到达与对账轮（[reconcile_once]，core/background 按
  [RECONCILE_INTERVAL_S] 调）都从 `job_runs` 重放窗口内的行、重算哪些意图未闭环，
  再把未闭环的交给领域层。重复入队由执行器的同 key 合并与领域层前置挡住。
- **时限归时钟**：意图落库后 [ASSIGN_PENDING_TIMEOUT_S] 内没闭环就记
  `assign-expired` 放弃——由对账轮判定，不依赖"有没有帧来判"。

内存里的 `_attempted` 只剩一个职责：登记**本进程已动手**的（设备, 会话, 功能），
挡住执行期与排队期的重复提交；跨进程的部分由 `job_runs` 派生补齐，重启不丢。
`skipped`（到点复查未通过）不算动手——它发生在动手之前，定时器会重排。

## 判据只认命令结果

命令报 ok 只说明设备把那一轮 UI 流程走完了——浴室端拒绝（比如密码错）时它**也报 ok**
（`AutomationFlow.awaitTerminal` 的提示页分支返回 `reached = true`，见 `CommandScheduler
.execute` 里 `error == null` 那条出口）。所以"浴室端到底认没认"我们不看，只看命令结果；
看错的后果是**没帮上忙**（那个学生被浴室端释放、自己重新分配一次），不是帮倒忙。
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

from app.contracts import CommandOutcome, DeviceCaps, DoorState, JobOutcome, JobRun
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

#: 结算成功（意图落库）到补分配闭环的时限（秒）。没有它的话，设备离线几小时再上线，
#: 第一帧会去执行一条陈旧的意图——**给一个早已走掉的学生开一场会话**。它是机制的
#: 时限、不是业务旋钮，所以是常量：能调的话，调大只会让那种错更容易发生。
ASSIGN_PENDING_TIMEOUT_S = 30.0

#: 对账轮间隔（秒）：时限的一半，"没有下一帧"场景下超时判定的误差上界。
RECONCILE_INTERVAL_S = 15.0

#: 意图派生回看 job_runs 的窗口（秒）。结算到补分配全链的物理上限远小于它
#: （命令预算 60 秒 + 本时限），窗口取整小时只为把"重启后重建"也覆盖住；
#: 保留期 90 天，窗口内的行必然都在。
INTENT_WINDOW_S = 3600.0

#: 二步功能：结算之后要补分配的。其余功能（自动结算）没有第二步，`settled` 即终点。
_TWO_STEP_JOBS = frozenset(spec.key for spec in JOBS if spec.two_step)

#: 闭环终局：意图登记后出现这些之一，就不再补分配——成功、失败或明确放弃都是终局。
#: `skipped` 是到点复查未通过（没动手，定时器会重排）、`assign-waiting` 是命令在途
#: （等下一帧确认），两者都不是终局。
_INTENT_CLOSED = frozenset(JobOutcome) - {JobOutcome.SKIPPED, JobOutcome.ASSIGN_WAITING}

#: 动手后终局（`_attempted` 派生口径）：出现即视为这个 (设备, 会话, 功能) 已动手。
#: `skipped` 发生在动手之前，不算。
_ATTEMPTED_OUTCOMES = frozenset(JobOutcome) - {JobOutcome.SKIPPED}

#: 结算时服务端已经找不到"该学号占用中的喷头"（`problems.NO_OCCUPIED_DOOR`）。那正是"他已经
#: 走了、或者他自己已经结过账了"，是正常收尾，不该刷告警。
#:
#: 另外两类**不是失败、只是"现在还不该做"**：门还被占着（`DOOR_NOT_FREE`）、他名下还有
#: 未结束的会话（`DUPLICATE_SESSION`）。它们由领域层的前置检查给出，命令根本没下发，
#: 所以等下一帧再来不是"重试"。
_WAIT_PROBLEMS = frozenset({problems.DOOR_NOT_FREE.code, problems.DUPLICATE_SESSION.code})
_DONE_PROBLEMS = frozenset({problems.NO_OCCUPIED_DOOR.code})

#: `door_live.state` 里我们认识的取值。认不出来的当空闲——宁可不动手，也不要对一条没读懂
#: 的现态下单。
_STATES = {state.value for state in DoorState}


# ── 待办 ──────────────────────────────────────────────────────────────────


class _Auditable(Protocol):
    """审计那一行要的字段。三种待办（结算、补分配、等门变空的待办）都暴露这一套，
    所以落表与记日志那处不必按待办类型分叉。"""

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
    """一次结算。续期类功能在结算成功之后还要补一次分配。"""

    candidate: Candidate
    job: str
    threshold_s: int

    # 与 _AssignJob 暴露同一套只读字段：审计那一行要的东西两处一样，
    # 收口后调用处读法一致，不必按待办类型分叉。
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
    """补上那一次分配。`session_id` 是**被结算的那一场**——续期两步共用它，查起来是一件事。"""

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
    """一个已排定的到点：定时器句柄连同它的计划一起放，读的人才知道"在等什么"。

    只存句柄的话，计划（哪个候选、哪条判据）只活在 `call_at` 的闭包里，外面读不到。
    """

    at: float
    """到点时刻（循环的单调钟）。"""
    candidate: Candidate
    trigger: Trigger
    handle: asyncio.TimerHandle


class _DeviceWorker:
    """一台设备的调度状态：定时器与喷头级去重。

    任务的排队与执行在 `core.device_automation`；这里只保留调度器自己的计划。
    """

    def __init__(self, device_id: str) -> None:
        self.device_id = device_id
        #: 在途的喷头：同一喷头不排两个待办
        self.busy: set[int] = set()
        #: door_no → 该门下一个到点（句柄与计划同放，见 [_Planned]）
        self.timers: dict[int, _Planned] = {}


_workers: dict[str, _DeviceWorker] = {}

#: (设备, 会话, 功能) → 本进程已动手。挡住执行期与排队期的重复提交；跨进程的
#: 部分由 `job_runs` 派生（[_attempted_keys]），重启不丢。**键里必须带设备**：
#: 会话 id 是全库自增的，只按 (会话, 功能) 记，A 设备的帧会把 B 设备的记录一起清掉。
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
    """一次后台任务的终局：委托 audit 的唯一写路径（日志与审计表同一条路）。

    待办的字段就是这一行要的字段（见 [_Auditable]）：`job` / `action` / `session_id`
    / `threshold_s` 都是落库的列，所以这里一处按类型或按功能的分叉都没有。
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
            continue  # 会话还在、门的现态却没了：不判，等下一帧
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
    """窗口内动过手的 (设备, 会话, 功能)。含上一进程留下的——重启不丢。"""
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
    """意图行 → 补分配待办的审计字段。`password` 由执行方现查名单，这里不带。"""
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
    """该设备每个喷头下一个到点：`door_no → (到点时刻, 候选, 触发)`。

    caps 是这台设备的浴室 App 参数上限（组合根注入的 [caps_for] 按设备取）：续期
    阈值与串划断都随它。`attempted` 是"已动手"的全量（本进程的 [_attempted] 加
    `job_runs` 派生的部分），命中的不再排。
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
            continue  # 这个会话这个功能已经动过手，不再排
        at = base + trigger.delay_s
        current = planned.get(candidate.door_no)
        if current is None or at < current[0]:
            planned[candidate.door_no] = (at, candidate, trigger)
    return planned


def _history(session: Session, device_id: str | None, now: datetime) -> list[JobRun]:
    """意图派生的取数：窗口内全部二步功能的行（`device_id` 缺省取全部设备）。"""
    since = now - timedelta(seconds=INTENT_WINDOW_S)
    return audit_store.list_window_job_runs(session, _TWO_STEP_JOBS, since, device_id)


# ── 挂钩点：帧到达、配置保存 ──────────────────────────────────────────────


#: 设备上限的提供器：组合根装配（devices 域按 facts 换算），本域不 import devices
#: ——上行合同由组合根装配，与 config_notifier 同款。未装配即拒绝启动（[start]）：
#: 阈值按设备取是判据的一部分，静默回退默认值等于判据悄悄漂移。
_caps_provider: Callable[[Session, str], DeviceCaps] | None = None


def register_caps_provider(provider: Callable[[Session, str], DeviceCaps]) -> None:
    """登记设备上限提供器。组合根在 [start] 之前调用；重复登记以后一次为准。"""
    global _caps_provider
    _caps_provider = provider


def caps_for(session: Session, device_id: str) -> DeviceCaps:
    """设备上限提供器（devices 域按 facts 换算，经组合根注入）。

    本域不 import devices——上行合同由组合根装配，与 config_notifier 同款。
    """
    assert _caps_provider is not None  # [start] 已校验；未启动的挂钩路径进不到这里
    return _caps_provider(session, device_id)


def _device_attempted(device_id: str) -> set[tuple[str, int, str]]:
    """事件循环线程上取本进程对该设备的已动手快照，供线程池读取（集合不在线程间共享）。"""
    return {key for key in _attempted if key[0] == device_id}


def _load_plan(
    device_id: str, now_s: float, in_process: set[tuple[str, int, str]]
) -> tuple[dict[int, tuple[float, Candidate, Trigger]], list[JobRun], datetime, set[int]]:
    """在线程池里取一次计划、历史与未结束会话：一帧一次读库（ADR-0029）。

    `now_s` 是事件循环时钟的当前时刻、`in_process` 是本进程已动手快照：两者都由调用方
    在事件循环线程上取好传入（线程里取不到循环钟，内存集合也不跨线程共享）。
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
    """一帧刚派生完。重算该设备每个喷头的"下一个到点"，并把未闭环的意图接上。

    数据库取数在线程池完成；定时器与入队留在事件循环。清理结束会话、重算计划与
    意图派生共用同一次取数——一帧一次读库；写（记终局）与入队在取数事务之外。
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

    执行期间再到达的帧只置脏，由当前循环结束后再执行一轮；不丢弃任何一次状态变化。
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
    """配置刚保存。阈值与名单都变了，所以所有定时器都要重算——**保存即生效**。"""
    if not _running:
        return
    for device_id in list(_workers):
        await reschedule(device_id)


async def on_config_change(_revision: int, _device_ids: Sequence[str]) -> list[ConfigPushNotice]:
    """配置保存后的下游行为之一（经 config.notifier 在组合根注册）。

    定时器重算无条件执行：服务端自己的键（阈值、名单）也在配置里，保存即生效。
    设备推送是另一个订阅者（devices.push.on_config_change）——两个职责两个模块，
    删掉 sessions 不影响配置推送，反之亦然。参数是订阅者协议的统一形状（推送
    订阅者要用），本订阅者只重载定时器，不消费它们。
    """
    await reload()
    return []


async def reschedule(device_id: str) -> None:
    """重算该设备的定时器。配置保存、一次执行跑完之后都调它。

    **只管定时器**：未闭环的意图由 [on_frame] 与 [reconcile_once] 推——若放在这里，
    一次"前置还不满足"的分配会在 worker 收尾时再触发一次刷新、再排一次，转成
    自触发的死循环。
    """
    if not _running:
        return
    planned, _history_rows, _now, open_ids = await run_in_threadpool(
        _load_plan, device_id, asyncio.get_running_loop().time(), _device_attempted(device_id)
    )
    _forget_attempted(device_id, open_ids)
    _apply_plan(device_id, planned)


async def reconcile_once() -> None:
    """对账轮：core/background 每 [RECONCILE_INTERVAL_S] 调一轮。

    帧是边沿、不保证到达，而补分配的时限是时钟——这一轮兜住"没有下一帧"的失效：
    结算已成功却等不到门空帧的意图，在这里被补上、或按时限记放弃。与帧路径共用
    同一派生（[_open_intents]）与同一执行器；重复入队由执行器的同 key 合并与
    领域层前置挡住。设备不在此枚举：按意图行的 device_id 分组，离线/未信任设备
    的命令由领域层守卫拒绝、终局落库即闭环。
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
    """把计划落到定时器上：不在计划里的取消，计划里的重挂。纯内存操作，不碰库。"""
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
    """会话结束时把它在 `_attempted` 里的记录清掉。

    留着只会让集合一直长；清掉是安全的——那一场不会再触发（它已经结束），重新开的那一场
    有自己的 `session_id`。
    """
    _forget_attempted(device_id, {item.session_id for item in doors_service.open_sessions(session, device_id)})


def _forget_attempted(device_id: str, open_ids: set[int]) -> None:
    """在事件循环上清理已结束会话的 `_attempted` 记录（集合只由循环线程修改）。"""
    for key in [item for item in _attempted if item[0] == device_id and item[1] not in open_ids]:
        _attempted.discard(key)


def snapshot() -> list[dict[str, object]]:
    """调度器此刻的即时计划：每个已排定的到点，连同"为什么是这一刻"的细节。

    给运维可见性用（概览页的后台任务卡）：**只读**——计划由 `reschedule` 维护，这里只
    把它报出来、不做任何判断，判据不会被第二处引用。每行带上门现态、会话号、判据的
    起算时刻与阈值，面板能直接回答"在等谁、等到什么时候、为什么"；到点是循环的单调
    时刻，换算成服务端 RFC 3339 便于直接显示；`time.monotonic()` 与 `loop.time()` 同源
    （asyncio 默认循环的内部钟就是它），所以同步路由的线程池里也能换算。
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
        # 本轮链的用量上限随功能而定（预约续期有、其余没有）；连同起算时刻一起给，
        # 面板才能回答"这一轮什么时候到头"。上限收编为常量后这里不再读配置。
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
    """在事件循环上起一个任务并保留强引用，完成即摘除。"""
    task: asyncio.Task[None] = asyncio.get_running_loop().create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_on_task_done)


def _on_task_done(task: asyncio.Task[None]) -> None:
    """任务结束：摘除引用；未预期异常记录日志，不静默丢弃。"""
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
    """到点：摘定时器并起复查任务。定时器回调不直接碰数据库（ADR-0029）。"""
    _worker(device_id).timers.pop(candidate.door_no, None)
    _spawn(_fire_async(device_id, candidate, trigger))


async def _fire_async(device_id: str, candidate: Candidate, trigger: Trigger) -> None:
    """到点复查 → 入队。数据库取数在线程池，入队留在事件循环。"""
    config, fresh = await run_in_threadpool(_recheck_state, device_id, candidate.session_id)
    reason = recheck(fresh, expected=candidate, trigger=trigger, config=config, now=now_rfc3339())
    if reason is not None:
        await run_in_threadpool(
            _record,
            "skipped",
            "到点复查未通过，放弃这一次",
            _SettleJob(candidate=candidate, job=trigger.job, threshold_s=trigger.threshold_s),
            reason=reason,
        )
        await reschedule(device_id)
        return

    _enqueue_settle(fresh or candidate, trigger.job, trigger.threshold_s)


def _enqueue_settle(candidate: Candidate, job: str, threshold_s: int) -> None:
    """把一次结算排进该设备的共享执行器。同一喷头已在途就不再排。"""
    worker = _worker(candidate.device_id)
    if candidate.door_no in worker.busy:
        return
    worker.busy.add(candidate.door_no)
    settle = _SettleJob(candidate=candidate, job=job, threshold_s=threshold_s)
    key = f"session:{candidate.session_id}:{job}:{candidate.door_no}"
    if not device_automation.submit(candidate.device_id, key, _settle_factory(settle)):
        worker.busy.discard(candidate.door_no)


def _enqueue_assign(job: _AssignJob) -> None:
    worker = _worker(job.device_id)
    if job.door_no in worker.busy:
        return
    worker.busy.add(job.door_no)
    key = f"session:{job.session_id}:{job.job}:assign:{job.door_no}"
    if not device_automation.submit(job.device_id, key, _assign_factory(job)):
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
    """结算一次。失败即停，不重试。

    **走领域层**：`sessions.service` 的 `perform_settle` 是"所有调用方共用"的那个入口，
    它自带前置检查；在这里另写一份就等于同一个判据有两个出处。
    """
    candidate = job.candidate
    job_name = job.job
    _attempted.add((candidate.device_id, candidate.session_id, job_name))

    config = await run_in_threadpool(_effective_config, candidate.device_id)
    still = still_allowed(candidate.cert_no, job_name, config)
    if still is not None:
        await run_in_threadpool(_record, "skipped", "下单前复查未通过，放弃这一次", job, reason=still)
        return

    password = password_of(config, job_name, candidate.cert_no)
    if not password:
        # 名单里有他、却没有他的凭证：动作发不出去。属于配置漏项，要人看见。
        await run_in_threadpool(_record, "no-password", "名单里有这个学号，但没有他的凭证", job, level="ERROR")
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
        "续期已结算，等门空闲后补分配" if JOBS_BY_KEY[job_name].two_step else "自动结算已下发",
        job,
    )
    # 两步功能的"待补分配"到此已登记完毕：上面这行 `settled` 落库的那一刻就是意图
    # 登记的时刻，与结算成功同事务、进程重启不丢。补分配由帧与对账轮从 `job_runs`
    # 派生接上（[_flush_intents]），这里不再挂进程内待办。
    if not JOBS_BY_KEY[job_name].two_step:
        return


async def _perform_assign(job: _AssignJob) -> None:
    """补上那一次分配。**只下一次**，不重试——它是否真成了，下一帧看得出来。"""
    try:
        result = await sessions_service.perform_assign(
            job.device_id, AssignRequest(door_no=job.door_no, cert_no=job.cert_no, password=job.password)
        )
    except ApiProblemError as error:
        if error.problem.code in _WAIT_PROBLEMS:
            # 门还没空、或他名下还有未结束的会话：命令**根本没下发**，所以留意图等下一帧
            # 不是"重试"——重试指的是把同一条命令再发一遍。
            await run_in_threadpool(
                _record, "assign-waiting", "还轮不到分配，等下一帧", job, problem=error.problem.code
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
    """领域层的前置检查拒了。分清"现在还不该做"与"真出问题了"。

    前者（门还被占着、他还有会话、他已经走了）是正常情形，记 INFO 就够了；后者要人看见
    ——它意味着这次后台任务没做成，而喷头会一直占着，直到浴室端自己释放。
    """
    code = error.problem.code
    expected = code in _WAIT_PROBLEMS or code in _DONE_PROBLEMS
    _record(
        "not-applicable" if expected else "rejected",
        "现在还不该做，跳过" if expected else "领域层拒绝了这次后台任务，请人工确认",
        subject,
        level="INFO" if expected else "WARNING",
        problem=code,
        detail=error.detail,
    )


def _report_outcome(result: CommandOutcome, subject: _Auditable) -> None:
    """命令发出去了但没成。

    只认命令结果（见模块注释）——命令报 ok 也可能被浴室端拒了，而那种"没帮上忙"我们不
    追究。真失败的（设备半路卡住、超时）要人看见。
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
    """帧与对账轮共用的推进：未闭环的补分配意图，到时限的放弃，其余排进执行器。

    **这里不判"门空没空"**：那是 `perform_assign` 自己的前置（`_require_assignable_door`
    与 `_reject_duplicate_session`），在别处再写一遍就是同一个判据有两个出处。所以这里
    只管排进队列，前置满不满足由领域层说了算——它拒成 `assign-waiting` 就留给下一帧
    或下一轮（见 `_perform_assign`），那时**命令根本没下发**，不算重试。

    同一意图重复入队是安全的：执行器的 key 含会话与功能（排队中合并），领域层前置
    挡住执行中的重放；闭环由终局行落库表达，内存里不留待办。凭证现查名单——
    结算到补分配之间名单可能已改，`still_allowed` 的语义由名单本身表达：学号被
    移除即查不到凭证，按配置漏项记 `no-password` 闭环（与 [_perform_settle] 同语义）。
    """
    if not _running:
        return

    config = await run_in_threadpool(_effective_config, device_id)

    for row in intents:
        occurred = parse_rfc3339(row["occurred_at"])
        if occurred is not None and (now - occurred).total_seconds() > ASSIGN_PENDING_TIMEOUT_S:
            await run_in_threadpool(
                _record, "assign-expired", "等门空闲超时，放弃这次分配", _intent_job(row), level="WARNING"
            )
            continue

        password = password_of(config, row["job"], row["cert_no"] or "")
        if not password:
            await run_in_threadpool(
                _record, "no-password", "名单里有这个学号，但没有他的凭证", _intent_job(row), level="ERROR"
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
        message = "caps 提供器未装配：先经 register_caps_provider 注入（组合根职责），否则续期阈值会静默退回默认值"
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
