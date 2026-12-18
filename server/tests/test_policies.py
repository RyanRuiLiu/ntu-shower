"""后台任务判据：三个功能的起算点、次数上限与触发复查。

判据为纯函数，因此本文件无需数据库与事件循环；每项均为"给定当前状态与配置，
是否应执行操作及何时执行"的直接断言。
"""

from dataclasses import replace

from app.contracts import DoorState
from app.modules.session.policies import (
    JOB_AUTO_SETTLE,
    JOB_RENEW_SESSION,
    JOB_RENEW_WAIT,
    Candidate,
    Trigger,
    decide,
    password_of,
    recheck,
    still_allowed,
    students_of,
)

#: 基准时刻：所有判据时刻均为服务端轴的 RFC 3339 时间。
NOW = "2026-10-05T12:00:00.000Z"

BASE_CONFIG: dict[str, object] = {
    "renew_wait_enabled": True,
    "renew_wait_students": {"9999999001": "000000", "9999000002": "111111"},
    "renew_session_enabled": True,
    "renew_session_students": {"9999999001": "000000"},
    "auto_settle_enabled": True,
    "auto_settle_students": {"9999999001": "000000"},
}


def candidate(**overrides: object) -> Candidate:
    """基准候选：未出水的用户，于 11:55 完成分配。"""
    base = Candidate(
        session_id=7,
        device_id="dev-1",
        door_no=3,
        cert_no="9999999001",
        state=DoorState.WAITING,
        assigned_at="2026-10-05T11:55:00.000Z",
        paused_at="",
        run_started_at="2026-10-05T11:55:00.000Z",
    )
    return replace(base, **overrides)  # type: ignore[arg-type]


# ── 名单与凭证 ──


def test_roster_reads_the_map_and_trims_the_id_only() -> None:
    """去除学号两端空格（粘贴时常见），**密码保持原样**；密码为凭证，静默修改其空白比保留空格更危险。

    配置页侧两者均已去除空格，因此此处仅覆盖"直接调用接口"的情形。
    """
    assert students_of({"k": {"1001": "pw"}}, "k") == {"1001": "pw"}
    assert students_of({"k": {" 1001 ": "pw"}}, "k") == {"1001": "pw"}
    assert students_of({"k": {}}, "k") == {}
    assert students_of({}, "k") == {}


def test_roster_tolerates_a_wrong_shape() -> None:
    """名单为配置值，人工修改错误时不应导致整个功能抛出异常。"""
    assert students_of({"k": "1001,pw"}, "k") == {}
    assert students_of({"k": ["1001"]}, "k") == {}


def test_password_of_comes_from_that_tasks_own_roster() -> None:
    """凭证随名单存储：同一名单中"是否在名单内"与"是否具备密码"为同一条件。

    因此不存在"名单中存在该用户但缺少密码"而静默不执行的情况；代价是同一学号启用两个功能
    须分别在两份名单中配置。
    """
    assert password_of(BASE_CONFIG, JOB_RENEW_WAIT, "9999999001") == "000000"
    assert password_of(BASE_CONFIG, JOB_RENEW_WAIT, "9999000002") == "111111"
    # 9999000002 仅启用预约续期，因此会话续期名单中不含该用户。
    assert password_of(BASE_CONFIG, JOB_RENEW_SESSION, "9999000002") == ""
    assert password_of(BASE_CONFIG, JOB_AUTO_SETTLE, "9999") == ""


# ── 预约续期 ──


def test_renew_wait_counts_from_assignment_not_from_valve() -> None:
    """起算点为分配时刻：浴室 App 的 300 秒无水上限也基于该时刻计算。

    此处分配时刻为 11:55、当前为 12:00：270 秒触发时刻已过（−30），因此返回已过点的触发。
    """
    trigger = decide(candidate(), BASE_CONFIG, NOW)

    assert trigger == Trigger(JOB_RENEW_WAIT, delay_s=-30.0, threshold_s=270)


def test_renew_wait_fires_past_due_with_negative_delay() -> None:
    """已超过触发时刻时仍返回触发：触发仅表示需要复查，是否成立由 recheck 判定。"""
    trigger = decide(candidate(assigned_at="2026-10-05T11:00:00.000Z"), BASE_CONFIG, NOW)

    assert trigger is not None
    assert trigger.delay_s < 0


def test_renew_wait_stops_at_the_duration_cap() -> None:
    """达到上限后停止，使浴室端正常释放；用户从未出水，无待结算记录。

    上限比较"本串第一场至当前时刻"，而非"续期次数"：NOW 为 12:00，1200 秒边界位于
    11:40。11:47 起步尚差七分钟，11:40 及更早则已达到触发条件。
    """
    assert decide(candidate(run_started_at="2026-10-05T11:47:00.000Z"), BASE_CONFIG, NOW) is not None
    assert decide(candidate(run_started_at="2026-10-05T11:40:00.000Z"), BASE_CONFIG, NOW) is None
    assert decide(candidate(run_started_at="2026-10-05T11:00:00.000Z"), BASE_CONFIG, NOW) is None


def test_renew_wait_only_applies_while_waiting() -> None:
    """开阀后不再执行预约续期，该状态由会话续期负责。"""
    only_wait = {**BASE_CONFIG, "renew_session_enabled": False, "auto_settle_enabled": False}

    for state in (DoorState.BATHING, DoorState.PAUSED, DoorState.FREE, DoorState.SELECTED):
        assert decide(candidate(state=state), only_wait, NOW) is None


# ── 会话续期 ──


def test_renew_session_applies_only_while_bathing() -> None:
    """仅在出水状态执行会话续期；关阀后的处理归属自动结算。

    此处关闭其余两个功能，以确保"无触发"确实表示会话续期不适用，而非被其他判据覆盖。
    """
    only_renew_session = {**BASE_CONFIG, "renew_wait_enabled": False, "auto_settle_enabled": False}

    for state in (DoorState.PAUSED, DoorState.WAITING, DoorState.FREE, DoorState.SELECTED):
        assert decide(candidate(state=state), only_renew_session, NOW) is None

    trigger = decide(candidate(state=DoorState.BATHING, assigned_at="2026-10-05T11:41:30.000Z"), BASE_CONFIG, NOW)
    assert trigger == Trigger(JOB_RENEW_SESSION, delay_s=30.0, threshold_s=1140)


def test_renew_session_has_no_duration_cap() -> None:
    """长时间使用不应因时长限制而中断，续期功能即为此存在。"""
    long_run = candidate(state=DoorState.BATHING, run_started_at="2026-10-05T08:00:00.000Z")

    trigger = decide(long_run, BASE_CONFIG, NOW)

    assert trigger is not None
    assert trigger.job == JOB_RENEW_SESSION


# ── 自动结算 ──


def test_auto_settle_counts_from_valve_close_not_from_assignment() -> None:
    """暂停时长从关阀时刻起算：分配时刻在数十分钟前，若以分配时刻计算会立即触发结算。"""
    trigger = decide(candidate(state=DoorState.PAUSED, paused_at="2026-10-05T11:59:30.000Z"), BASE_CONFIG, NOW)

    assert trigger == Trigger(JOB_AUTO_SETTLE, delay_s=60.0, threshold_s=90)


def test_auto_settle_needs_a_close_time() -> None:
    """已暂停但缺少关阀时刻：无法确定起算时刻与触发时刻，不参与判定。"""
    only_settle = {**BASE_CONFIG, "renew_session_enabled": False, "renew_wait_enabled": False}

    assert decide(candidate(state=DoorState.PAUSED, paused_at=""), only_settle, NOW) is None


# ── 名单、开关与择早 ──


def test_other_students_are_untouched() -> None:
    """名单是判断"允许对谁执行操作"的唯一来源；名单中不存在则不执行操作。"""
    assert decide(candidate(cert_no="9999000006"), BASE_CONFIG, NOW) is None


def test_disabled_task_is_not_considered() -> None:
    config = {**BASE_CONFIG, "renew_wait_enabled": False}

    assert decide(candidate(), config, NOW) is None


def test_earliest_trigger_wins() -> None:
    """每个喷头仅保留一个定时器，因此判据返回最早触发的任务。"""
    # 分配于 11:55、当前 12:00：会话续期尚需 840 秒触发（1140 − 300）。
    trigger = decide(candidate(state=DoorState.BATHING), BASE_CONFIG, NOW)

    assert trigger == Trigger(JOB_RENEW_SESSION, delay_s=840.0, threshold_s=1140)


def test_paused_belongs_to_auto_settle_alone() -> None:
    """「已暂停」仅由自动结算处理。

    关阀后再次开阀需要重新分配，因此该状态下的处置仅为"达到阈值后结算"，不得执行续期。
    """
    trigger = decide(candidate(state=DoorState.PAUSED, paused_at="2026-10-05T11:59:00.000Z"), BASE_CONFIG, NOW)

    assert trigger == Trigger(JOB_AUTO_SETTLE, delay_s=30.0, threshold_s=90)


def test_a_session_nearly_full_that_just_closed_the_valve_still_settles() -> None:
    """生产环境案例：会话接近 20 分钟时关阀，处置仍为结算而非续期。

    修复前此处"续期先执行"：续期触发时刻正好在当前时刻，结算仍需等待 50 秒，两条判据均匹配
    `PAUSED` 并取最早触发项，导致关阀后的会话被续为下一场，喷头未释放，延长服务时间也因
    "仍有未结束会话"迟迟未恢复（生产环境延迟至 00:33 才恢复）。本用例固定该边界，
    防止后续回归为"续期优先"。
    """
    just_closed = candidate(
        state=DoorState.PAUSED,
        assigned_at="2026-10-05T11:41:00.000Z",  # 续期触发时刻为当前时刻。
        paused_at="2026-10-05T11:59:50.000Z",  # 结算仍需等待 50 秒。
    )

    assert decide(just_closed, BASE_CONFIG, NOW) == Trigger(JOB_AUTO_SETTLE, delay_s=80.0, threshold_s=90)


# ── 到点复查 ──


def test_recheck_passes_when_nothing_moved() -> None:
    expected = candidate()
    trigger = Trigger(JOB_RENEW_WAIT, delay_s=0.0, threshold_s=270)

    assert recheck(expected, expected, trigger, BASE_CONFIG, NOW) is None


def test_recheck_refuses_when_the_duration_cap_ran_out_while_the_timer_waited() -> None:
    """安排定时器时未达上限，触发时已超过上限，此时必须放弃本次执行。

    生产环境曾出现：`renew_wait` 定时器在会话运行 19 分钟时创建（上限 20 分钟），50 秒后
    触发执行，此时已运行 23 分钟，仍执行结算与分配。仅比较"当前状态是否变化"无法识别"上限已用尽"
    （该值不在当前状态字段中），因此触及时须重新计算完整适用性。
    """
    armed = candidate(run_started_at="2026-10-05T11:41:00.000Z")  # 12:01:00 达到 1200 秒。
    trigger = Trigger(JOB_RENEW_WAIT, delay_s=60.0, threshold_s=270)
    fired_late = "2026-10-05T12:05:00.000Z"  # 已到触发时刻，本串已运行 24 分钟。

    assert recheck(armed, armed, trigger, BASE_CONFIG, NOW) is None
    assert recheck(armed, armed, trigger, BASE_CONFIG, fired_late) == "判据已不适用（起算点为空或时长上限用尽）"


def test_recheck_reports_every_kind_of_change() -> None:
    expected = candidate()
    trigger = Trigger(JOB_RENEW_WAIT, delay_s=0.0, threshold_s=270)

    assert recheck(None, expected, trigger, BASE_CONFIG, NOW) == "会话已结束"
    assert recheck(candidate(session_id=8), expected, trigger, BASE_CONFIG, NOW) == "会话已变更"
    assert recheck(candidate(cert_no="9999000002"), expected, trigger, BASE_CONFIG, NOW) == "用户已变更"
    assert recheck(candidate(state=DoorState.BATHING), expected, trigger, BASE_CONFIG, NOW) == (
        "状态已变更（waiting → bathing）"
    )
    assert recheck(expected, expected, trigger, {**BASE_CONFIG, "renew_wait_enabled": False}, NOW) == "功能已关闭"
    assert recheck(expected, expected, trigger, {**BASE_CONFIG, "renew_wait_students": {}}, NOW) == "不在名单中"


def test_still_allowed_is_the_same_question_asked_before_sending() -> None:
    """复查与下发之间包含数据读取与排队，因此下发前须再次校验。"""
    assert still_allowed("9999999001", JOB_RENEW_WAIT, BASE_CONFIG) is None
    assert still_allowed("9999999001", JOB_AUTO_SETTLE, BASE_CONFIG) is None
    assert still_allowed("9999", JOB_RENEW_WAIT, BASE_CONFIG) == "不在名单中"
