"""后台任务的调度与执行：定时器编排、复查、单次执行、串行队列与待补分配。

数据读取与命令下发均通过 monkeypatch 替换；本层验证的是**编排逻辑**，不涉及 SQL 与协议。
全部用例运行于真实 asyncio 事件循环，因为定时器与队列均依赖事件循环。

终态记录（`_record`）不在替换范围内：日志与审计表双写是其全部意义，替换它会使测试偏离被测对象。
因此所有到达终态的用例均使用 `fresh_db`，审计记录写入本用例的临时数据库；
conftest 的 `_isolate_default_db` 确保未使用 `fresh_db` 的用例不会访问仓库中的真实数据库。
"""

import asyncio
import re
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from tests import device_link, door_link

from app.contracts import CommandOrigin, CommandOutcome, DoorState
from app.core import device_automation, device_clock, outcomes, problems
from app.core.clock import now_rfc3339, parse_rfc3339, rfc3339_ago, shift_rfc3339
from app.core.problems import ApiProblemError, Problem
from app.core.protocol import JsonObject
from app.db.base import utcnow
from app.db.session import session_scope
from app.modules.device import commands as device_actions
from app.modules.power import service as power_service
from app.modules.session import scheduler
from app.modules.session.policies import (
    JOB_AUTO_SETTLE,
    JOB_RENEW_SESSION,
    JOB_RENEW_WAIT,
    Candidate,
)
from app.modules.session.schemas import AssignRequest, SettleRequest
from app.persistence import audit as audit_repository


def _read_snapshots(device_id: str) -> list:
    """直接调用 `_snapshots` 的短会话包装，供测试调用。"""
    with session_scope() as session:
        return scheduler._snapshots(session, device_id, scheduler.DeviceCaps())


def _queued(device_id: str) -> int:
    """返回该设备在共享执行器中的排队任务数；执行器 worker 尚未创建时返回 0。"""
    worker = device_automation._workers.get(device_id)
    return 0 if worker is None else worker.queue.qsize()


SCHEDULER_PATH = Path(scheduler.__file__)
POWER_PATH = Path(power_service.__file__)
AUDIT_PATH = Path(audit_repository.__file__)

#: 本层测试**编排逻辑**，因此将时长上限设为极大值：测试夹具中常见"一小时前分配"的场景，
#: 若使用真实默认值（900 秒），判据会首先停止，测试结果将表示"未执行操作"而非"编排是否正确"。
#: 时长上限本身由 test_policies.py 的专用用例覆盖。
CONFIG: dict[str, object] = {
    "renew_wait_enabled": True,
    "renew_wait_students": {"9999999001": "000000"},
    "renew_session_enabled": True,
    "renew_session_students": {"9999999001": "000000"},
    "auto_settle_enabled": True,
    "auto_settle_students": {"9999999001": "000000"},
}

# 候选时刻基于"相对导入时刻"构造，**不写入固定绝对值**：预约续期的链上限（夹具 CONFIG
# 中的 24 小时）按真实时钟比较，固定时刻跨过一天会使上限判据判定为无触发
# （2026-10-06 深夜实测：午夜后整批用例随钟点失败）。十分钟前表示早已超过触发时刻、必然排入，
# 同时远在链上限之内。
_WAITING_AT = rfc3339_ago(600)

WAITING = Candidate(
    session_id=7,
    device_id="dev-1",
    door_no=3,
    cert_no="9999999001",
    state=DoorState.WAITING,
    assigned_at=_WAITING_AT,
    paused_at="",
    run_started_at=_WAITING_AT,
)


@pytest.fixture
def anchored() -> None:
    """给测试设备建立偏差记录。

    `door_live` 的三个时间字段（`open_time` / `in_time` / `close_time`）要经钟偏差换算，
    **没有记录时是空的**。真实设备连上后一个往返内就有（网关在 `link.hello` 之后立刻
    主动 ping），而且偏差跨重启持久化——不建立它，测的就不是线上的样子。
    """
    device_clock.load("dev-1", 0.0)


@pytest.fixture(autouse=True)
def _clean_scheduler() -> Iterator[None]:
    """每条之后清干净：这些是模块级状态，留着会串台。"""
    yield
    scheduler._workers.clear()
    scheduler._attempted.clear()
    scheduler._dirty_devices.clear()
    scheduler._running_devices.clear()
    scheduler._tasks.clear()
    scheduler._running = False


def _seed_session(candidate: Candidate) -> None:
    """给桩出来的候选会话落真实行：审计行的 session_id 是真外键（door_sessions）。

    id 显式给、与候选一致；登记设备满足外键；其余列给不参与判定的合法值。
    未声明数据库（该用例不写入数据库）时直接跳过；审计也不会发生，无需种子。
    """
    from datetime import datetime

    from sqlalchemy import text
    from sqlalchemy.exc import OperationalError

    from app.modules.door.models import DoorSession

    with session_scope() as session:
        try:
            session.execute(text("SELECT 1 FROM devices LIMIT 1"))
        except OperationalError:
            return
    device_link.register_trusted_device(candidate.device_id)
    with session_scope() as session:
        assigned = datetime.fromisoformat(candidate.assigned_at.replace("Z", "+00:00"))
        if session.get(DoorSession, candidate.session_id) is None:
            session.add(
                DoorSession(
                    id=candidate.session_id,
                    device_id=candidate.device_id,
                    door_no=candidate.door_no,
                    cert_no=candidate.cert_no,
                    assigned_at=assigned,
                    assigned_source="observed",
                    last_seen_at=assigned,
                )
            )
            session.commit()


def _prepare(
    monkeypatch: pytest.MonkeyPatch,
    candidates: list[Candidate],
    sent: list[tuple[str, str, dict[str, object]]] | None = None,
) -> list[tuple[str, str, dict[str, object]]]:
    """把取数与**领域层的两个入口**换成可控的桩，返回记录下来的命令。

    这一层要验的是编排：定时器、队列、到点复查、单次执行。领域入口自身的真实性（前置
    检查、命令往返）不归这里管——那由 `test_job_runs.py`（真库 +
    真前置）与项目原有的 `test_sessions.py` 覆盖。所以这里连入口一起换掉，每条测试只
    验一层。
    """
    monkeypatch.setattr(scheduler.config_store, "effective", lambda _session, _device_id: CONFIG)
    monkeypatch.setattr(scheduler, "_snapshots", lambda _session, _device_id, _caps: candidates)
    # WAITING 无条件落种子：它只是桩（_snapshots 只认 candidates），但手动 _fire 它的
    # 用例（如"会话已没了"）的审计行同样要过真外键——FK 完整与判定桩是两件事。
    _seed_session(WAITING)
    for candidate in candidates:
        _seed_session(candidate)
    calls = sent if sent is not None else []

    async def fake_settle(device_id: str, req: SettleRequest) -> CommandOutcome:
        calls.append((device_id, "session.settle", {"cert_no": req.cert_no, "password": req.password}))
        return CommandOutcome(status=outcomes.OK.value, reason_code="", terminal_message="", data=None)

    async def fake_assign(device_id: str, req: AssignRequest) -> CommandOutcome:
        calls.append(
            (
                device_id,
                "session.assign",
                {"door_no": req.door_no, "cert_no": req.cert_no, "password": req.password},
            )
        )
        return CommandOutcome(status=outcomes.OK.value, reason_code="", terminal_message="", data=None)

    monkeypatch.setattr(scheduler.sessions_service, "perform_settle", fake_settle)
    monkeypatch.setattr(scheduler.sessions_service, "perform_assign", fake_assign)
    return calls


# ── 生命周期 ──


def test_start_and_stop_are_idempotent() -> None:
    async def body() -> None:
        scheduler.start()
        scheduler.start()
        assert scheduler._running is True

        await scheduler.stop()
        await scheduler.stop()
        assert scheduler._running is False

    asyncio.run(body())


def test_hooks_do_nothing_before_start() -> None:
    """未启动时不应创建 worker，也不应操作定时器。"""

    async def body() -> None:
        await scheduler.on_frame("dev-1")
        await scheduler.reload()
        await scheduler.reschedule("dev-1")

    asyncio.run(body())
    assert scheduler._workers == {}


# ── 定时器编排 ──


def test_each_door_gets_exactly_one_timer(monkeypatch: pytest.MonkeyPatch, fresh_db: str) -> None:
    """每个喷头仅保留一个定时器；已暂停的喷头由自动结算匹配。

    重排需读取意图历史（job_runs），因此使用 fresh_db 访问真实数据路径；否则
    测试行为与生产环境不一致。
    """

    async def body() -> None:
        scheduler.start()
        paused = Candidate(
            session_id=7,
            device_id="dev-1",
            door_no=3,
            cert_no="9999999001",
            state=DoorState.PAUSED,
            assigned_at="2026-10-05T11:00:00.000Z",
            paused_at="2026-10-05T11:00:00.000Z",
            run_started_at="2026-10-05T11:00:00.000Z",
        )
        _prepare(monkeypatch, [paused])
        await scheduler.reschedule("dev-1")
        handles = scheduler._workers["dev-1"].timers

        assert list(handles) == [3]
        # 三个功能的状态互不相交，因此"已暂停"仅由自动结算匹配。
        with session_scope() as session:
            assert (
                next(iter(scheduler._plan(session, "dev-1", scheduler.DeviceCaps(), set()).values()))[2].job
                == JOB_AUTO_SETTLE
            )

    asyncio.run(body())


def test_timer_is_dropped_when_the_session_ends(monkeypatch: pytest.MonkeyPatch, fresh_db: str) -> None:
    async def body() -> None:
        scheduler.start()
        _prepare(monkeypatch, [WAITING])
        await scheduler.reschedule("dev-1")
        assert list(scheduler._workers["dev-1"].timers) == [3]

        _prepare(monkeypatch, [])  # 会话已结束。
        await scheduler.reschedule("dev-1")

        assert scheduler._workers["dev-1"].timers == {}

    asyncio.run(body())


def test_attempted_session_is_not_scheduled_again(monkeypatch: pytest.MonkeyPatch, fresh_db: str) -> None:
    """单次执行：已执行操作的会话不再安排任务，失败也不重试。"""

    async def body() -> None:
        scheduler.start()
        _prepare(monkeypatch, [WAITING])
        scheduler._attempted.add((WAITING.device_id, WAITING.session_id, JOB_RENEW_WAIT))
        await scheduler.reschedule("dev-1")

        assert scheduler._workers["dev-1"].timers == {}

    asyncio.run(body())


def test_closed_sessions_are_forgotten_without_touching_other_devices(monkeypatch: pytest.MonkeyPatch) -> None:
    """会话结束时清除其记录，避免集合持续增长。

    会话 id 在全库自增，因此**仅清除本设备的记录**；否则设备 B 的帧会同时清除设备 A 的记录，
    导致该会话被重复执行操作。
    """
    monkeypatch.setattr(scheduler.doors_service, "open_sessions", lambda _session, _device_id: [])
    scheduler._attempted.add(("dev-1", 7, JOB_RENEW_WAIT))
    scheduler._attempted.add(("dev-2", 8, JOB_RENEW_WAIT))

    with session_scope() as session:
        scheduler._forget_closed_sessions(session, "dev-1")

    assert ("dev-1", 7, JOB_RENEW_WAIT) not in scheduler._attempted
    assert ("dev-2", 8, JOB_RENEW_WAIT) in scheduler._attempted


# ── 到点 ──


def test_frame_schedule_is_coalesced_and_never_blocks_the_caller(
    fresh_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """帧驱动的重算异步执行、按设备合并（ADR-0029）：调用方立即返回，执行期间到达的帧在本轮结束后再执行。"""

    async def body() -> None:
        scheduler.start()
        entered = asyncio.Event()
        release = asyncio.Event()
        calls: list[str] = []

        async def fake_on_frame(device_id: str) -> None:
            calls.append(device_id)
            entered.set()
            await release.wait()

        monkeypatch.setattr(scheduler, "on_frame", fake_on_frame)

        scheduler.schedule_on_frame("dev-1")
        scheduler.schedule_on_frame("dev-1")
        assert calls == []  # 同步返回，不等待重算执行。
        await entered.wait()
        assert calls == ["dev-1"]

        scheduler.schedule_on_frame("dev-1")  # 执行期间再次到达帧：标记为待执行，本轮结束后再执行一轮。
        release.set()
        await _wait_until(lambda: calls == ["dev-1", "dev-1"])
        await _settle_tasks()

    asyncio.run(body())


def test_fire_skips_when_recheck_fails(monkeypatch: pytest.MonkeyPatch, fresh_db: str) -> None:
    """触发时刻仅表示需要复查；当前状态变更时跳过，且**不产生告警**。"""

    async def body() -> None:
        scheduler.start()
        _prepare(monkeypatch, [])  # 会话不存在。
        scheduler._fire("dev-1", WAITING, scheduler.Trigger(JOB_RENEW_WAIT, delay_s=0.0, threshold_s=270))
        await _settle_tasks()

        assert _queued("dev-1") == 0

    asyncio.run(body())


def test_fire_enqueues_a_settle(monkeypatch: pytest.MonkeyPatch, fresh_db: str) -> None:
    async def body() -> None:
        scheduler.start()
        calls = _prepare(monkeypatch, [WAITING])
        scheduler._fire("dev-1", WAITING, scheduler.Trigger(JOB_RENEW_WAIT, delay_s=0.0, threshold_s=270))
        await _wait_until(lambda: len(calls) == 1)

        assert calls == [("dev-1", "session.settle", {"cert_no": "9999999001", "password": "000000"})]

    asyncio.run(body())


THRESHOLDS = {JOB_RENEW_WAIT: 270, JOB_RENEW_SESSION: 1140, JOB_AUTO_SETTLE: 60}


def _settle_job(job: str = JOB_RENEW_WAIT) -> scheduler._SettleJob:
    """`_record` 所需字段（见 `_Auditable`）；使用结算待办作为载体最为简洁。"""
    return scheduler._SettleJob(candidate=WAITING, job=job, threshold_s=THRESHOLDS[job])


def _assign_job(door_no: int = 3) -> scheduler._AssignJob:
    """构造补分配待办；`session_id` 使用 WAITING 会话标识，续期两步流程共用该标识以便追踪。"""
    return scheduler._AssignJob(
        device_id="dev-1",
        door_no=door_no,
        cert_no="9999999001",
        password="000000",
        job=JOB_RENEW_WAIT,
        session_id=WAITING.session_id,
        threshold_s=THRESHOLDS[JOB_RENEW_WAIT],
    )


def test_queued_jobs_declare_scheduler_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    """调度器提交的后台任务携带对应功能的模块.任务来源，命令审计据此区分具体任务。"""
    captured: list[str] = []

    def fake_submit(device_id: str, key: str, factory: object, *, origin: str) -> bool:
        captured.append(origin)
        return True

    monkeypatch.setattr(scheduler.device_automation, "submit", fake_submit)
    scheduler._enqueue_settle(WAITING, JOB_AUTO_SETTLE, 600)
    scheduler._enqueue_assign(_assign_job(4))
    assert captured == [
        CommandOrigin.SESSION_SCHEDULER_AUTO_SETTLE,
        CommandOrigin.SESSION_SCHEDULER_RENEW_WAIT,
    ]


def test_terminal_outcomes_are_recorded_on_one_path() -> None:
    """终态仅允许通过 `_record` 记录：日志与数据表写入**为同一操作**，分散写入会导致只完成其一。

    此处采用源码级检查，不依赖行为测试覆盖：行为测试仅覆盖有限路径，而"新增终态记录却
    遗漏写入数据表"的情况恰好发生在未覆盖路径上。`started` 与 `stopped` 属于生命周期事件，不属于终态，
    因此直接写日志；下方白名单列出这些事件，新增项须在此明确说明。
    """
    source = SCHEDULER_PATH.read_text(encoding="utf-8")
    power_source = POWER_PATH.read_text(encoding="utf-8")
    audit_source = AUDIT_PATH.read_text(encoding="utf-8")

    literals = sorted(re.findall(r'"job\.([a-z-]+)"', source))
    assert literals == ["started", "stopped"], f"存在其他位置直接写终态日志：{literals}"
    # 统一写入后的形态：两个域均委托 audit.record_job_run，全项目数据表写入恰好一处。
    assert source.count("insert_job_run(") == 0, "本文件不得直接写入数据表（统一委托 audit.record_job_run）"
    assert power_source.count("insert_job_run(") == 0, "电源计划不得直接写入数据表（统一委托 audit.record_job_run）"
    assert audit_source.count("def insert_job_run(") == 1, "全项目数据表写入定义必须恰好一处（audit.record_job_run）"


def test_settle_lands_in_the_audit_table_with_its_own_fields(monkeypatch: pytest.MonkeyPatch, fresh_db: str) -> None:
    """每次结算写入一行记录，字段完整，使审计表能够独立解释事件。

    重点为 `threshold_s`：配置不保留历史，事后无法查询当时生效的阈值，而该记录
    须能说明"为何在该时刻触发"。
    """

    async def body() -> None:
        _prepare(monkeypatch, [WAITING])
        await scheduler._perform_settle(_settle_job(JOB_RENEW_WAIT))

    asyncio.run(body())

    with session_scope() as session:
        rows = audit_repository.list_job_runs(session)
    assert [row["outcome"] for row in rows] == ["settled"]
    row = rows[0]
    assert row["job"] == JOB_RENEW_WAIT
    assert row["action"] == "session.settle"
    assert row["session_id"] == WAITING.session_id
    assert row["cert_no"] == WAITING.cert_no
    assert row["threshold_s"] == THRESHOLDS[JOB_RENEW_WAIT]
    assert row["reason"] is None  # 成功时无需记录原因。


def test_a_rejected_settle_is_recorded_with_its_reason(monkeypatch: pytest.MonkeyPatch, fresh_db: str) -> None:
    """领域层拒绝时同样记录一行并携带原因；"未执行操作"同样属于需要记录的审计事实。"""

    async def body() -> None:
        _prepare(monkeypatch, [WAITING])

        async def reject(_device_id: str, _req: object) -> object:
            raise ApiProblemError(problems.NO_OCCUPIED_DOOR, "已经没有占用中的喷头了")

        monkeypatch.setattr(scheduler.sessions_service, "perform_settle", reject)
        await scheduler._perform_settle(_settle_job(JOB_AUTO_SETTLE))

    asyncio.run(body())

    with session_scope() as session:
        rows = audit_repository.list_job_runs(session)
    assert [row["outcome"] for row in rows] == ["not-applicable"]
    assert rows[0]["job"] == JOB_AUTO_SETTLE
    assert rows[0]["action"] == "session.settle"
    assert rows[0]["threshold_s"] == THRESHOLDS[JOB_AUTO_SETTLE]


def test_same_door_is_not_queued_twice(monkeypatch: pytest.MonkeyPatch, fresh_db: str) -> None:
    async def body() -> None:
        scheduler.start()
        _prepare(monkeypatch, [WAITING])
        scheduler._enqueue_settle(WAITING, JOB_RENEW_WAIT, THRESHOLDS[JOB_RENEW_WAIT])
        scheduler._enqueue_settle(WAITING, JOB_RENEW_WAIT, THRESHOLDS[JOB_RENEW_WAIT])

        assert _queued("dev-1") == 1

    asyncio.run(body())


# ── 执行 ──


def test_settle_stops_when_there_is_no_password(monkeypatch: pytest.MonkeyPatch, fresh_db: str) -> None:
    """名单里有他却没有他的凭证：发不出去，也不能假装发了。"""

    async def body() -> None:
        calls = _prepare(monkeypatch, [WAITING], sent=[])
        monkeypatch.setattr(
            scheduler.config_store,
            "effective",
            lambda _session, _device_id: {**CONFIG, "renew_wait_students": {}},
        )
        await scheduler._perform_settle(_settle_job(JOB_RENEW_WAIT))

        assert calls == []

    asyncio.run(body())


def test_only_two_step_jobs_register_an_intent(monkeypatch: pytest.MonkeyPatch, fresh_db: str) -> None:
    """续期类结算后留下未闭环意图；自动结算没有第二步，不进派生窗口。"""

    async def body() -> None:
        _prepare(monkeypatch, [WAITING])
        await scheduler._perform_settle(_settle_job(JOB_RENEW_WAIT))
        assert [row["job"] for row in _open_of("dev-1")] == [JOB_RENEW_WAIT]

        await scheduler._perform_settle(_settle_job(JOB_AUTO_SETTLE))
        assert [row["job"] for row in _open_of("dev-1")] == [JOB_RENEW_WAIT]

    asyncio.run(body())


def test_settle_records_the_attempt_before_sending(monkeypatch: pytest.MonkeyPatch, fresh_db: str) -> None:
    """先去重记录再发送，否则失败后重新计算的触发时刻仍相同，会导致循环重试。"""

    async def body() -> None:
        _prepare(monkeypatch, [WAITING])
        await scheduler._perform_settle(_settle_job(JOB_RENEW_WAIT))

        assert (WAITING.device_id, WAITING.session_id, JOB_RENEW_WAIT) in scheduler._attempted

    asyncio.run(body())


def test_settle_stops_when_the_roster_changed_underneath(monkeypatch: pytest.MonkeyPatch, fresh_db: str) -> None:
    """复查与下发之间包含数据读取与排队，因此下发前须再次校验名单。"""

    async def body() -> None:
        calls = _prepare(monkeypatch, [WAITING], sent=[])
        monkeypatch.setattr(
            scheduler.config_store,
            "effective",
            lambda _session, _device_id: {**CONFIG, "renew_wait_enabled": False},
        )
        await scheduler._perform_settle(_settle_job(JOB_RENEW_WAIT))

        assert calls == []

    asyncio.run(body())


def test_domain_rejections_are_split_into_normal_and_noteworthy(fresh_db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """领域层拒绝分为正常与需关注两类：门仍被占用、用户仍有会话、用户已离开属于正常，"设备离线"等不属于。

    两类误判均会产生不良后果：将正常情况视为失败会产生大量告警，将故障视为正常则无法发现维护失败。
    因此本用例**校验日志级别**，不重复描述集合内容，否则可能因错误原因通过。

    日志观测采用依赖替换而非全局 logger 钩子，依据如下：
    - pytest 官方文档「How to use the monkeypatch fixture」：monkeypatch 为官方
      测试工具，替换依赖对象后由用例结束自动还原（docs.pytest.org 的
      monkeypatch 章节）。
    - xUnit Test Patterns（Gerard Meszaros）的 Test Stub：观测点是被测代码对
      依赖（log_event）的调用，而非全局 logging 状态，后者与测试执行顺序耦合。
    - 实测证据：caplog（挂载根 logger）与 assertLogs（替换目标 logger handlers）
      均为官方工具，但与本应用 lifespan 中的 configure_logging（重建 handlers、
      propagate=False）相互干扰，在并行与 CI 环境中实际丢失记录；依赖替换不修改
      全局 logging 状态，CI 实测通过。
    """
    _seed_session(WAITING)  # 审计记录的 session_id 为真实外键。

    events: list[tuple[str, str]] = []
    monkeypatch.setattr(
        audit_repository,
        "record_job_run",
        lambda **kw: events.append((kw.get("level", "INFO"), kw["event"])),
    )

    def problem(code: str) -> ApiProblemError:
        return ApiProblemError(Problem(code, 409, "x"), "细节")

    normal = (problems.DOOR_NOT_FREE.code, problems.DUPLICATE_SESSION.code, problems.NO_OCCUPIED_DOOR.code)
    for code in normal:
        scheduler._report_problem(problem(code), _settle_job(JOB_AUTO_SETTLE))
    assert [level for level, _event in events] == ["INFO", "INFO", "INFO"]

    events.clear()
    scheduler._report_problem(problem(problems.DEVICE_OFFLINE.code), _settle_job(JOB_AUTO_SETTLE))
    assert [level for level, _event in events] == ["WARNING"]


def test_assign_is_sent_exactly_once(monkeypatch: pytest.MonkeyPatch, fresh_db: str) -> None:
    """单次执行：失败也不重发。"""

    async def body() -> None:
        calls = _prepare(monkeypatch, [])
        await scheduler._perform_assign(_assign_job(3))

        assert len(calls) == 1
        assert calls[0][1] == "session.assign"

    asyncio.run(body())


# ── 意图派生与补分配 ──


def _seed_intent(seconds_ago: float = 0.0) -> None:
    """落一行 `settled`（renew_wait，WAITING 那场）：这就是"等门空补分配"的意图。

    occurred_at 由用例控制——超时判定按这一行算（[scheduler.ASSIGN_PENDING_TIMEOUT_S]）。
    """
    with session_scope() as session:
        audit_repository.insert_job_run(
            session,
            device_id="dev-1",
            door_no=3,
            cert_no="9999999001",
            job=JOB_RENEW_WAIT,
            outcome=audit_repository.JobOutcome.SETTLED,
            occurred_at=utcnow() - timedelta(seconds=seconds_ago),
            action="session.settle",
            session_id=WAITING.session_id,
            threshold_s=THRESHOLDS[JOB_RENEW_WAIT],
        )
        session.commit()


def _history_rows(device_id: str) -> list:
    with session_scope() as session:
        return scheduler._history(session, device_id, utcnow())


def _open_of(device_id: str) -> list:
    """该设备当前未闭环的意图行（与生产派生同一条路）。"""
    return scheduler._open_intents(_history_rows(device_id))


async def _flush(device_id: str = "dev-1") -> None:
    """按生产的帧路径推一次意图：派生 → [_flush_intents]。"""
    await scheduler._flush_intents(device_id, _open_of(device_id), utcnow())


async def _settle_tasks() -> None:
    """等待调度器入口创建的后台任务全部完成（`_fire` 等不再直接占用调用栈）。"""
    while scheduler._tasks:
        await asyncio.gather(*list(scheduler._tasks))
        await asyncio.sleep(0)  # 执行一次完成回调，将已结束任务移出 _tasks。


async def _wait_until(predicate: Callable[[], bool], timeout_s: float = 5.0) -> None:
    """在事件循环内让出执行权，直到条件成立（不用固定时长等待）。"""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while not predicate():
        if loop.time() > deadline:
            msg = "条件未在限时内成立"
            raise AssertionError(msg)
        await asyncio.sleep(0)


def _assign_waiting_recorded() -> bool:
    with session_scope() as session:
        return any(row["outcome"] == "assign-waiting" for row in audit_repository.list_job_runs(session))


def _arm(monkeypatch: pytest.MonkeyPatch, seconds_ago: float = 0.0) -> None:
    """意图已在库里的编排环境：桩掉取数与领域入口，种子会话与 settled 行就位。"""
    scheduler.start()
    _prepare(monkeypatch, [])
    _seed_session(WAITING)
    _seed_intent(seconds_ago)


def test_open_intent_is_handed_to_the_domain_layer(monkeypatch: pytest.MonkeyPatch, fresh_db: str) -> None:
    """未闭环意图交由领域层处理；"门是否空闲"由领域层判定，此处不重复实现判据。

    因此即使门仍被占用，队列中也会存在一项任务表示尝试执行，结果由领域层前置检查决定。
    拒绝为 `assign-waiting` 时意图仍保持未闭环（见 [test_a_wait_rejection_keeps_the_intent_open]）。
    """

    async def body() -> None:
        _arm(monkeypatch)
        calls: list[tuple[str, str]] = []

        async def slow_assign(device_id: str, _req: AssignRequest) -> CommandOutcome:
            calls.append((device_id, "session.assign"))
            await asyncio.Event().wait()
            return CommandOutcome(status=outcomes.OK.value, reason_code="", terminal_message="", data=None)

        monkeypatch.setattr(scheduler.sessions_service, "perform_assign", slow_assign)
        await _flush()
        await _wait_until(lambda: len(calls) == 1)

        assert len(_open_of("dev-1")) == 1

    asyncio.run(body())


def test_a_wait_rejection_keeps_the_intent_open(monkeypatch: pytest.MonkeyPatch, fresh_db: str) -> None:
    """领域层返回"当前不满足条件"（门仍被占用或用户名下仍有会话）时记录 `assign-waiting`，等待下一帧。

    命令未下发，因此保留意图不属于重试（重试指重复下发同一命令）。
    意图继续存在于派生流程中：下一帧与下一轮对账均会再次推进。
    """

    async def body() -> None:
        _arm(monkeypatch)

        async def reject(_device_id: str, _req: object) -> object:
            raise ApiProblemError(problems.DOOR_NOT_FREE, "还被占着")

        monkeypatch.setattr(scheduler.sessions_service, "perform_assign", reject)
        await scheduler._perform_assign(_assign_job(3))
        assert len(_open_of("dev-1")) == 1

        await _flush()
        await _wait_until(_assign_waiting_recorded)
        assert len(_open_of("dev-1")) == 1

    asyncio.run(body())


def test_any_other_rejection_closes_the_intent(monkeypatch: pytest.MonkeyPatch, fresh_db: str) -> None:
    """其他拒绝（设备离线、通道积压等）记录 `rejected` 终态并闭环意图。

    单次执行的边界在于：等待下一帧适用于"当前不满足条件"，不适用于"下发失败"。
    """

    async def body() -> None:
        _arm(monkeypatch)

        async def reject(_device_id: str, _req: object) -> object:
            raise ApiProblemError(problems.DEVICE_OFFLINE, "设备离线")

        monkeypatch.setattr(scheduler.sessions_service, "perform_assign", reject)
        await scheduler._perform_assign(_assign_job(3))

        assert _open_of("dev-1") == []

    asyncio.run(body())


def test_the_intent_fires_once_per_submission(monkeypatch: pytest.MonkeyPatch, fresh_db: str) -> None:
    """意图未闭环时重复推进不会重复下发：执行器按 key 合并，闭环由终态记录表达。

    内存中无待办需要移除；"移除"即终态写入数据库（[scheduler._INTENT_CLOSED]）。
    """

    async def body() -> None:
        _arm(monkeypatch)
        calls: list[str] = []

        async def slow_assign(device_id: str, _req: AssignRequest) -> CommandOutcome:
            calls.append(device_id)
            await asyncio.Event().wait()
            return CommandOutcome(status=outcomes.OK.value, reason_code="", terminal_message="", data=None)

        monkeypatch.setattr(scheduler.sessions_service, "perform_assign", slow_assign)
        await _flush()
        await _wait_until(lambda: len(calls) == 1)
        await _flush()
        await _let_the_loop_run()

        assert len(calls) == 1
        assert len(_open_of("dev-1")) == 1

    asyncio.run(body())


def test_the_intent_expires_without_any_frame(monkeypatch: pytest.MonkeyPatch, fresh_db: str) -> None:
    """时限由时钟判定：意图写入后超过 30 秒未闭环则记录 `assign-expired` 并放弃。

    若无时限，设备离线数小时后重新上线会为早已离开的用户创建会话；该判定不依赖
    "是否存在下一帧"，是 2026-12-14 二楼 0052 事故的修复点。
    """

    async def body() -> None:
        _arm(monkeypatch, seconds_ago=scheduler.ASSIGN_PENDING_TIMEOUT_S + 1.0)
        await _flush()

        assert _queued("dev-1") == 0
        with session_scope() as session:
            outcomes_seen = {row["outcome"] for row in audit_repository.list_job_runs(session)}
        assert "assign-expired" in outcomes_seen

    asyncio.run(body())


def test_attempted_keys_are_derived_from_the_audit_window(monkeypatch: pytest.MonkeyPatch, fresh_db: str) -> None:
    """已执行操作的判定包含上一进程的记录：重启后保留，不会为同一会话再次下发命令。"""

    async def body() -> None:
        scheduler.start()
        _prepare(monkeypatch, [WAITING])
        _seed_intent()
        attempted = scheduler._attempted_keys(_history_rows("dev-1"))
        assert ("dev-1", WAITING.session_id, JOB_RENEW_WAIT) in attempted

        await scheduler.reschedule("dev-1")

        assert scheduler._workers["dev-1"].timers == {}

    asyncio.run(body())


# ── 串行 ──


def test_each_device_has_its_own_worker(monkeypatch: pytest.MonkeyPatch, fresh_db: str) -> None:
    """串行边界为设备：两台设备分别排队，互不等待。"""

    async def body() -> None:
        scheduler.start()
        _prepare(monkeypatch, [WAITING])
        other = replace(WAITING, device_id="dev-2", door_no=1)
        scheduler._enqueue_settle(WAITING, JOB_RENEW_WAIT, THRESHOLDS[JOB_RENEW_WAIT])
        scheduler._enqueue_settle(other, JOB_AUTO_SETTLE, THRESHOLDS[JOB_AUTO_SETTLE])

        assert set(scheduler._workers) == {"dev-1", "dev-2"}
        assert _queued("dev-1") == 1
        assert _queued("dev-2") == 1
        assert device_automation._workers["dev-1"].task is not device_automation._workers["dev-2"].task

    asyncio.run(body())


def test_worker_runs_jobs_back_to_back(monkeypatch: pytest.MonkeyPatch, fresh_db: str) -> None:
    """队列连续执行，不插入休眠：取一项执行一项。"""

    async def body() -> None:
        calls = _prepare(monkeypatch, [])
        scheduler.start()
        for door_no in (3, 4):
            scheduler._enqueue_assign(_assign_job(door_no))
        await asyncio.wait_for(device_automation.join("dev-1"), timeout=3)

        assert [call[2]["door_no"] for call in calls] == [3, 4]

    asyncio.run(body())


def test_worker_survives_a_failing_job(monkeypatch: pytest.MonkeyPatch, fresh_db: str) -> None:
    """单次失败仅影响该任务，不得终止该设备的后续处理。"""

    async def body() -> None:
        _prepare(monkeypatch, [])
        scheduler.start()

        message = "设备端发生故障"

        async def boom(_job: object) -> None:
            raise RuntimeError(message)

        monkeypatch.setattr(scheduler, "_perform_settle", boom)
        scheduler._enqueue_settle(WAITING, JOB_RENEW_WAIT, THRESHOLDS[JOB_RENEW_WAIT])
        await asyncio.wait_for(device_automation.join("dev-1"), timeout=3)

        assert scheduler._workers["dev-1"].busy == set()
        executor_worker = device_automation._workers["dev-1"]
        assert executor_worker.task is not None
        assert not executor_worker.task.done()

    asyncio.run(body())


def test_reload_reschedules_every_known_device(monkeypatch: pytest.MonkeyPatch) -> None:
    """配置保存即生效：所有已创建 worker 的设备均按新值重新计算。"""

    async def body() -> None:
        scheduler.start()
        _prepare(monkeypatch, [WAITING])
        seen: list[str] = []

        async def record(device_id: str) -> None:
            seen.append(device_id)

        monkeypatch.setattr(scheduler, "reschedule", record)
        scheduler._worker("dev-1")
        scheduler._worker("dev-2")

        await scheduler.reload()

        assert sorted(seen) == ["dev-1", "dev-2"]

    asyncio.run(body())


def test_stop_clears_timers_and_scheduler_state(monkeypatch: pytest.MonkeyPatch, fresh_db: str) -> None:
    """停机时清除调度器自身的定时器与状态；执行器 worker 由执行器的 stop 负责。"""

    async def body() -> None:
        scheduler.start()
        _prepare(monkeypatch, [WAITING])
        await scheduler.reschedule("dev-1")
        scheduler._enqueue_settle(WAITING, JOB_RENEW_WAIT, THRESHOLDS[JOB_RENEW_WAIT])
        worker = scheduler._workers["dev-1"]
        assert worker.timers

        await scheduler.stop()

        assert worker.timers == {}
        assert scheduler._workers == {}

    asyncio.run(body())


# ── 取数（真实库）──


def _frame(captured_at: str = "2026-10-05T11:00:00.000Z", **door: object) -> JsonObject:
    """构造单帧数据，仅填写判据所需字段。

    `captured_at` 必须与门上报时刻同步变化：`_assigned_at` 包含"起点不晚于本帧"
    的自洽检验，若采集时刻不同步，新分配起点会被拒绝并回退至本帧时刻。
    """
    return {
        "snapshot_id": uuid.uuid4().hex,
        "source": "db_watch",
        "captured_at": captured_at,
        "doors": [{"door_no": 3, "cert_no": "9999999001", **door}],
    }


def test_snapshots_reads_only_the_derived_layer(fresh_db: str) -> None:
    """取数仅读取 `usage_session` 与 `door_live`，不读取原始帧。"""
    door_link.feed("dev-1", _frame(card_no=1001, open_time="2026-10-05T11:00:00.000Z"))

    found = _read_snapshots("dev-1")

    assert len(found) == 1
    assert found[0].state is DoorState.WAITING
    assert found[0].door_no == 3
    assert found[0].cert_no == "9999999001"
    assert found[0].assigned_at == "2026-10-05T11:00:00.000Z"
    assert found[0].run_started_at == "2026-10-05T11:00:00.000Z"
    assert found[0].session_id > 0


def test_snapshots_skips_a_session_without_a_live_row(fresh_db: str) -> None:
    """会话仍存在但门当前状态缺失：不判定，等待下一帧。"""
    door_link.feed("dev-1", _frame(card_no=1001, open_time="2026-10-05T11:00:00.000Z"))
    door_link.clear_live("dev-1")

    assert _read_snapshots("dev-1") == []


def test_run_started_at_is_the_first_session_of_the_run(fresh_db: str) -> None:
    """本串起点为用户自身的首次分配；续期产生的每次会话均不得将其后移。"""
    door_link.feed(
        "dev-1", _frame(captured_at="2026-10-05T11:00:00.000Z", card_no=1001, open_time="2026-10-05T11:00:00.000Z")
    )
    assert _read_snapshots("dev-1")[0].run_started_at == "2026-10-05T11:00:00.000Z"

    # 续期生成的会话：门释放后紧接着被分配回同一喷头。
    door_link.feed("dev-1", _frame(captured_at="2026-10-05T11:05:00.000Z"))
    door_link.feed(
        "dev-1", _frame(captured_at="2026-10-05T11:05:04.000Z", card_no=1001, open_time="2026-10-05T11:05:04.000Z")
    )

    # 已切换会话，起点仍为第一场；时长上限从第一场计算，后移起点会使上限永远无法达到。
    assert _read_snapshots("dev-1")[0].run_started_at == "2026-10-05T11:00:00.000Z"


def test_run_started_at_moves_after_a_real_break(fresh_db: str) -> None:
    """喷头空闲超过 300 秒表示该用户的占用已实际结束，计时重新开始。"""
    door_link.feed(
        "dev-1", _frame(captured_at="2026-10-05T11:00:00.000Z", card_no=1001, open_time="2026-10-05T11:00:00.000Z")
    )
    door_link.feed("dev-1", _frame(captured_at="2026-10-05T11:05:00.000Z"))
    # 中间空闲一小时后才被重新分配。
    door_link.feed(
        "dev-1", _frame(captured_at="2026-10-05T12:05:00.000Z", card_no=1001, open_time="2026-10-05T12:05:00.000Z")
    )

    assert _read_snapshots("dev-1")[0].run_started_at == "2026-10-05T12:05:00.000Z"


# ── 接缝：一帧进来，到命令出、再到补上分配 ────────────────────────────────


def _ago(seconds: int) -> str:
    """返回相对当前时刻向前偏移的 RFC 3339 时间。

    "经过时长"基于**服务端当前时刻**计算，因此使用固定日期会在机器时钟不同时变为
    未来时刻，导致触发时刻尚未到达而无法等待到命令发出。
    """
    past = shift_rfc3339(now_rfc3339(), -seconds)
    assert past is not None
    return past


async def _let_the_loop_run(ticks: int = 20) -> None:
    """让事件循环运行若干轮，使触发回调与 worker 获得执行机会。

    **不得仅 `await queue.join()`**：队列为空时该调用立即返回，不让出控制权，`call_at`
    安排的回调不会执行。触发时刻为过去某时刻，因此首轮即应执行。
    """
    for _ in range(ticks):
        await asyncio.sleep(0)


def _lift_renew_wait_cap(monkeypatch: pytest.MonkeyPatch, seconds: int = 86_400) -> None:
    """renew_wait 的时长上限固定为常量（1200 秒）后，注入"1 小时前"会话的用例需要
    提高该上限；旧实现依赖 CONFIG 中的 renew_wait_max_duration_s，键删除后改为 patch
    判据表。"""
    from dataclasses import replace

    import app.modules.session.policies as policies

    jobs = tuple(
        replace(spec, max_duration_s=seconds) if spec.key == JOB_RENEW_WAIT else spec for spec in policies.JOBS
    )
    monkeypatch.setattr(policies, "JOBS", jobs)
    monkeypatch.setattr(policies, "JOBS_BY_KEY", {s.key: s for s in jobs})
    monkeypatch.setattr(scheduler, "JOBS_BY_KEY", {s.key: s for s in jobs})


def test_a_frame_ends_in_a_settle_then_an_assign(
    fresh_db: str, client: TestClient, admin_headers: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """全链路：帧 → 安排触发 → 触发复查 → 结算 → 门空闲帧 → 补分配。

    这是判据与机制之间的衔接：分段测试之后，仍需验证组合后能够实际发出命令。
    数据读取与前置检查使用真实数据库（领域层两个入口也真实执行），仅命令下发替换为可控桩。

    设备必须**已受信且在线**：领域层首先执行该检查，缺少该条件时会以"设备未受信"
    结束，而断言观察到的是"未发生任何操作"，导致测试未验证目标路径。
    """
    _lift_renew_wait_cap(monkeypatch)
    calls: list[tuple[str, JsonObject]] = []

    async def fake_send(_device_id: str, action: str, params: JsonObject, **_kw: object) -> object:
        calls.append((action, params))
        return {"status": outcomes.OK.value, "reason_code": "", "terminal_message": "", "data": None}

    monkeypatch.setattr(scheduler.config_store, "effective", lambda _session, _device_id: CONFIG)
    monkeypatch.setattr(device_actions, "send_command_and_wait", fake_send)

    # 一小时前分配且一直未开阀：预约续期的 270 秒阈值已超过。
    door_link.feed("dev-1", _frame(captured_at=_ago(3600), card_no=1001, open_time=_ago(3600)))

    async def body() -> None:
        session_id = _read_snapshots("dev-1")[0].session_id
        scheduler.start()
        await scheduler.on_frame("dev-1")  # 网关的挂钩点
        await _wait_until(lambda: len(calls) == 1 and len(_open_of("dev-1")) == 1)

        # 结算命令已下发，意图（settled 行）写入数据库，等待门空闲帧执行补分配。
        assert [action for action, _params in calls] == ["session.settle"]
        assert calls[0][1] == {"cert_no": "9999999001", "password": "000000"}
        assert ("dev-1", session_id, JOB_RENEW_WAIT) in scheduler._attempted
        assert [row["job"] for row in _open_of("dev-1")] == [JOB_RENEW_WAIT]

        # 门释放帧：会话结束，意图继续执行补分配。
        door_link.feed("dev-1", _frame(captured_at=_ago(3000)))
        await scheduler.on_frame("dev-1")
        await _wait_until(lambda: len(calls) == 2 and _open_of("dev-1") == [])

        assert [action for action, _params in calls] == ["session.settle", "session.assign"]
        assert calls[1][1] == {"door_no": 3, "cert_no": "9999999001", "password": "000000"}
        assert _open_of("dev-1") == []

    with device_link.trusted_online(client, "dev-1", admin_headers):
        asyncio.run(body())


def test_the_same_session_is_settled_only_once(
    fresh_db: str, client: TestClient, admin_headers: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """单次执行：帧重复到达也不会为同一会话再次下发命令。"""
    _lift_renew_wait_cap(monkeypatch)
    calls: list[tuple[str, JsonObject]] = []

    async def fake_send(_device_id: str, action: str, params: JsonObject, **_kw: object) -> object:
        calls.append((action, params))
        return {"status": outcomes.OK.value, "reason_code": "", "terminal_message": "", "data": None}

    monkeypatch.setattr(scheduler.config_store, "effective", lambda _session, _device_id: CONFIG)
    monkeypatch.setattr(device_actions, "send_command_and_wait", fake_send)
    door_link.feed("dev-1", _frame(captured_at=_ago(3600), card_no=1001, open_time=_ago(3600)))

    async def body() -> None:
        scheduler.start()
        for _ in range(3):
            await scheduler.on_frame("dev-1")
            await _wait_until(lambda: len(calls) == 1)

        assert [action for action, _params in calls] == ["session.settle"]

    with device_link.trusted_online(client, "dev-1", admin_headers):
        asyncio.run(body())


def test_auto_settle_only_settles_and_never_reassigns(
    fresh_db: str, anchored: None, client: TestClient, admin_headers: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """自动结算仅执行前半步：结算完成后不执行补分配。

    会话续期仅适用于淋浴中状态，而本场已关阀两分钟（超过 60 秒阈值），因此执行操作为
    自动结算。暂停时刻取自 `door_live.close_time`，因此该设备需存在偏差记录。
    """
    calls: list[tuple[str, JsonObject]] = []

    async def fake_send(_device_id: str, action: str, params: JsonObject, **_kw: object) -> object:
        calls.append((action, params))
        return {"status": outcomes.OK.value, "reason_code": "", "terminal_message": "", "data": None}

    monkeypatch.setattr(scheduler.config_store, "effective", lambda _session, _device_id: CONFIG)
    monkeypatch.setattr(device_actions, "send_command_and_wait", fake_send)
    door_link.feed(
        "dev-1", _frame(captured_at=_ago(120), card_no=1001, open_time=_ago(300), close_time=_ago(120), bath_time_s=120)
    )

    async def body() -> None:
        scheduler.start()
        await scheduler.on_frame("dev-1")
        await _wait_until(lambda: len(calls) == 1)

        assert [action for action, _params in calls] == ["session.settle"]
        assert _open_of("dev-1") == []

    with device_link.trusted_online(client, "dev-1", admin_headers):
        asyncio.run(body())


def test_a_student_outside_the_roster_is_never_touched(
    fresh_db: str, client: TestClient, admin_headers: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """名单是判断"允许对谁执行操作"的唯一来源：不在名单中时，单帧处理不产生任何操作。

    设备同样必须**已受信且在线**，否则"未发生任何操作"可能仅因为设备未受信，
    使该测试未验证目标路径。
    """
    _lift_renew_wait_cap(monkeypatch)
    calls: list[tuple[str, JsonObject]] = []

    async def fake_send(_device_id: str, action: str, params: JsonObject, **_kw: object) -> object:
        calls.append((action, params))
        return {"status": outcomes.OK.value, "reason_code": "", "terminal_message": "", "data": None}

    monkeypatch.setattr(scheduler.config_store, "effective", lambda _session, _device_id: CONFIG)
    monkeypatch.setattr(device_actions, "send_command_and_wait", fake_send)
    door_link.feed("dev-1", _frame(captured_at=_ago(3600), card_no=1001, cert_no="9999000006", open_time=_ago(3600)))

    async def body() -> None:
        scheduler.start()
        await scheduler.on_frame("dev-1")

        assert calls == []
        assert scheduler._workers["dev-1"].timers == {}

    with device_link.trusted_online(client, "dev-1", admin_headers):
        asyncio.run(body())


def test_snapshot_reports_scheduled_timers(fresh_db: str) -> None:
    """只读输出：将内存中的定时器转换为可显示记录，并将触发时刻换算为服务端 RFC 3339。

    该接口为概览页后台任务卡中"已排定的动作"的数据来源；判据仍仅在 reschedule 一处定义，
    读取过程不执行判断。
    """
    candidate = Candidate(
        session_id=1,
        device_id="dev-snap-status",
        door_no=3,
        cert_no="9999999001",
        state=DoorState.BATHING,
        assigned_at="2026-10-05T12:00:00.000Z",
        paused_at="",
        run_started_at="2026-10-05T12:00:00.000Z",
    )
    trigger = scheduler.Trigger(job="renew_session", delay_s=5.0, threshold_s=1140)

    async def body() -> None:
        loop = asyncio.get_running_loop()
        worker = scheduler._worker("dev-snap-status")
        worker.timers[3] = scheduler._Planned(
            at=time.monotonic() + 5.0,
            candidate=candidate,
            trigger=trigger,
            handle=loop.call_later(5.0, lambda: None),
        )
        try:
            rows = scheduler.snapshot()
        finally:
            worker.timers.clear()
        assert rows == [
            {
                "device_id": "dev-snap-status",
                "door_no": 3,
                "cert_no": "9999999001",
                "job": "renew_session",
                "at": rows[0]["at"],
                "state": "bathing",
                "session_id": 1,
                "started_at": "2026-10-05T12:00:00.000Z",
                "threshold_s": 1140,
                "run_started_at": "2026-10-05T12:00:00.000Z",
                "max_duration_s": None,
            }
        ]
        assert parse_rfc3339(str(rows[0]["at"])) is not None

    asyncio.run(body())


# ── 对账轮 ──


def test_reconcile_closes_the_intent_without_any_frame(monkeypatch: pytest.MonkeyPatch, fresh_db: str) -> None:
    """对账轮覆盖"无下一帧"场景：结算已成功但门空闲帧丢失时，意图仍可被执行。

    2026-12-14 二楼 0052 事故形态：门在结算命令执行期间已空闲，该帧发生在意图
    登记之前，此后门持续空闲且无新帧，旧模型中补分配永远无法触发。对账轮从
    job_runs 重放窗口并实时计算未闭环意图，在时限内完成补分配。
    """

    async def body() -> None:
        calls = _prepare(monkeypatch, [])
        scheduler.start()
        _seed_session(WAITING)
        _seed_intent()
        await scheduler.reconcile_once()
        await asyncio.wait_for(device_automation.join("dev-1"), timeout=3)

        assert [call[1] for call in calls] == ["session.assign"]
        with session_scope() as session:
            outcomes_seen = [row["outcome"] for row in audit_repository.list_job_runs(session)]
        assert sorted(outcomes_seen) == ["assigned", "settled"]

    asyncio.run(body())


def test_reconcile_expires_the_intent_when_past_the_deadline(monkeypatch: pytest.MonkeyPatch, fresh_db: str) -> None:
    """对账轮按时钟判定时限：意图写入后超过 30 秒未闭环即放弃，不再执行补分配。"""

    async def body() -> None:
        calls = _prepare(monkeypatch, [])
        scheduler.start()
        _seed_session(WAITING)
        _seed_intent(seconds_ago=scheduler.ASSIGN_PENDING_TIMEOUT_S + 1.0)
        await scheduler.reconcile_once()
        await asyncio.wait_for(device_automation.join("dev-1"), timeout=3)

        assert calls == []
        with session_scope() as session:
            outcomes_seen = [row["outcome"] for row in audit_repository.list_job_runs(session)]
        assert sorted(outcomes_seen) == ["assign-expired", "settled"]

    asyncio.run(body())


def test_reconcile_rebuilds_the_intent_after_a_restart(monkeypatch: pytest.MonkeyPatch, fresh_db: str) -> None:
    """重启后重建：意图仅保存在 job_runs 中，内存清空后首轮对账仍可继续推进。

    结算成功后进程重启（定时器、worker 与 `_attempted` 均为空），job_runs 中的 settled
    记录仍存在；重启后的首轮对账据此派生未闭环意图并执行补分配，不依赖任何进程内存。
    """

    async def body() -> None:
        calls = _prepare(monkeypatch, [])
        scheduler.start()
        _seed_session(WAITING)
        _seed_intent()
        await scheduler.stop()
        scheduler.start()
        await scheduler.reconcile_once()
        await asyncio.wait_for(device_automation.join("dev-1"), timeout=3)

        assert [call[1] for call in calls] == ["session.assign"]
        with session_scope() as session:
            outcomes_seen = [row["outcome"] for row in audit_repository.list_job_runs(session)]
        assert sorted(outcomes_seen) == ["assigned", "settled"]

    asyncio.run(body())


def test_start_refuses_without_a_caps_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    """caps 提供器是装配契约：未注入即拒绝启动，不静默退回默认值。"""
    monkeypatch.setattr(scheduler, "_caps_provider", None)

    with pytest.raises(RuntimeError, match="设备上限提供器未装配"):
        scheduler.start()
