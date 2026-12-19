"""电源计划域：上报事实、今晚延长服务（hold）与钟面校正的统一对账器。

## 行业原型

- **计划与例外**：BACnet Schedule；常规夜由设备上报的平台计划自主执行（MCU 每晚断电、
  清晨上电），hold 是仅覆盖当夜的例外。
- **用户语义**：恒温器 Hold Until / Resume Schedule；hold 仅生效一次，恢复后自动回到计划。
- **状态结构**：devices 影子行（与 AWS IoT Shadow 同型）；上报事实（reported）与
  hold 状态位于同一行，不另建表。
- **执行模型**：对账（Kubernetes controller）；每轮使实际状态收敛至期望状态，各步骤
  幂等且支持崩溃后重入。
- **时钟写入**：chrony makestep；所有写入均为绝对钟面的单次 step（校正写入准确时间、
  hold 施加写入"真实时间加偏移"），不采用增量调整。

## MCU 为钟面闹钟，hold 为覆盖整夜的布防

MCU 的 0xA1 布防将"距现在几小时几分钟"换算为布防时刻钟面的 HH:MM 截止时间，
此后钟面到达该时刻即断电（docs/device-poweroff.md：拨过截止立即断电、回拨等量推迟）。
由此得到两条约束：

1. **拨钟会缩短钟面距离**。布防写入发生在拨钟之前（此时墙钟等于真实时间轴），拨钟将墙钟提前
   offset_s，布防截止对应的真实时间随之提前 offset_s。因此截止目标必须按偏置后的钟面计算
   （2026-11-20 事故：六台设备因截止预补偿少计一个偏移量，在施加时刻加租期内集体断电）。
2. **滚动续写与钟面检查冲突**。每次续写的截止时间可能不晚于当前已生效的截止，写入后要么
   被忽略，要么提前断电。因此 hold 仅执行一次布防：截止时间等于次日 auto_close_time
   （覆盖整夜），此后不再下发任何布防。即使服务端不可用，截止时间仍会正常到达，
   这是期望终态，无需额外设置失效安全窗口。

## 状态机

- **intent**：hold_started_at 写入数据库，offset_s 为空。触发窗外为 pending（手动提前操作
  在此等待），close 已过则作废，触发窗内执行施加。意图不要求设备在线：离线时在施加阶段等待重连，
  close 前仍未施加时由作废校验清除并记录审计。
- **applied**：执行一次整夜覆盖布防（截止时间为次日 auto_close_time）与一次拨钟（至恢复
  时刻），started_at 记录施加时刻。剩余仅两项：提前掉线的可见性（布防可能被 MCU 静默丢弃）
  与恢复时刻的恢复。
- **resumed**：恢复时刻已过且喷头空闲时，写入准确时间（hold 自身的第二步，无条件执行，不依赖
  time_sync 开关），随后清除 hold 列。整夜覆盖布防的截止时间（次日 auto_close_time）使设备
  运行至次日自然关闭，日夜节奏恢复正常。恢复时刻前的手动 resume 为尽力取消：将钟面写入
  当前时刻加 1.5 分钟后断电，随后清除状态。
- **intent 取消**：尚未施加的意图没有拨钟，也没有需要写回的偏置；恢复操作仅清除状态，不发送
  任何命令（离线也可取消）。已写入布防但未完成拨钟的（`arming_deadline` 非空）不适用，
  因为清除状态会使整夜覆盖布防保留在 MCU 上，须等待对账完成施加后走已施加路径。

## 偏置期间状态时间正确性

墙钟提前 offset 后，测量偏差变为 −offset 加真实漂移；`to_server(设备读数) = 设备读数 + 测量偏差`
恒等于真实时刻。偏差测量天然吸收偏置，doors 的全部推导（逐读数平移、交叉校验）无需修改。
写钟后的第一帧即收敛：gateway 先使用本帧自带的 `device_clock` 与 `captured_at` 更新偏差，
再执行派生（见 gateway 的 door.snapshot 分支），不存在漂移窗口。

## 状态先行，审计后置

hold 意图先写入数据库（devices 行），随后执行动作；审计（job_runs）独立提交，失败不回滚
状态。状态迁移被审计的数据库约束打断，正是本域重写的直接原因。

## 与校正的关系

校正（[_correct_clock]）仅在 following_schedule 状态下执行：hold 期间的偏差是有意设置的。
互斥关系显式依赖 hold 列的读取，不采用隐式域间约定。校正依赖上报的时区与 open/close
（目标钟面与重布判定均按这些值换算）；facts 未到达的设备既不校正也不执行 hold，默认行为为
不执行任何操作。
"""

from __future__ import annotations

import time as time_module
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta, timezone
from typing import Any, cast

from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from app.contracts import CommandOrigin, CommandOutcome, HoldSource, JobOutcome
from app.core import actions, device_automation, device_clock, outcomes, problems, reason_codes
from app.core.clock import format_rfc3339, parse_rfc3339
from app.core.connections import manager
from app.core.logging import log_event
from app.core.problems import DEVICE_NOT_FOUND, ApiProblemError
from app.core.protocol import JsonObject
from app.db.base import utcnow
from app.db.session import run_with_session, session_scope
from app.modules.config import store as config_store
from app.modules.config.spec import HOLD_ENABLED_KEY, HOLD_STUDENTS_KEY, parse_time
from app.modules.device import commands as device_actions
from app.modules.device import crud as devices_crud
from app.modules.device import service as devices_service
from app.modules.device.schemas import DeviceFacts
from app.modules.door import service as doors_service
from app.modules.power.schemas import DoorAssignment, HoldState, HoldStatus, ResumeOutcome, ResumeResult
from app.modules.session import service as sessions_service
from app.modules.session.policies import students_of
from app.modules.session.schemas import AssignRequest, SessionSettled
from app.persistence import audit as audit_store

#: 对账间隔（秒）。触发窗（close 前 10 分钟至 close）按 30 秒一轮约有二十次执行机会。
TICK_INTERVAL_S = 30.0

#: 单台设备一轮对账在共享执行器中的排队与执行预算（秒）。一轮最多两条命令
#: （布防与拨钟，各 30 秒），预留排队余量；超时仅影响本轮，下一轮重试。
RECONCILE_TIMEOUT_S = 120.0

#: 分配命令成功后等待观测到会话的时限（秒）。命令返回 ok 仅表示浴室 App 的 UI
#: 流程完成，实际结果以会话记录为准；超过该时限仍未观测到会话则记录失败，不再重试。
ASSIGN_OBSERVE_TIMEOUT_S = 15.0

#: hold 触发提前量（分钟）：浴室 App 的新用户分配限制位于 close 前 8 分钟，触发线
#: 再提前 2 分钟，使布防与拨钟两条命令在该窗口内完成。该值为相对余量（策略），
#: 不表示固定时刻。
HOLD_TRIGGER_MARGIN_MIN = 10

#: 恢复时刻为午夜后该余量（分钟）：跳过 App 的日期边界，避免其 autoCloseTime 变为
#: 约 24 小时后，导致整夜触发"新用户分配限制"与"关机前释放用户"。偏移量按施加时刻的
#: 钟面实时计算；close 位于凌晨的跨午夜情形（close 早于上报的 open）恢复时刻改为 close 加该值，
#: 见 [_resume_offset_s]。
RESUME_AFTER_MIDNIGHT_MIN = 10

#: 校正阈值（秒）：设备时钟晶振日漂移为秒级，累积数日才达到 60 秒，避免因小偏差频繁拨钟。
TIME_SYNC_THRESHOLD_S = 60

#: 同设备同事件的 WARNING 限频（秒）：对账每轮重试，避免失败日志大量重复。
WARN_THROTTLE_S = 60.0

#: OTA 自安装的重启宽限（秒）：设备上报 ota.progress/installing 后进程重启并重连，
#: 实测为 6–20 秒。宽限内的掉线属于安装重启的预期行为，不属于"布防可能未生效"。
#: 安装状态由 gateway 的 ota.progress 分支写入（[note_install_started]），保存在进程内；
#: 重启丢失仅影响一个窗口的告警豁免，方向安全。
OTA_INSTALL_REBOOT_GRACE_S = 300.0

#: 同设备同事件的 WARNING 限频标记（事件循环单调时钟）。进程级存储：重启后的首轮会多记录一次
#: 内容相同的幂等记录。
_last_warn_at: dict[str, float] = {}

#: OTA 自安装进入 installing 的时刻（事件循环单调时钟）：[_watch_armed] 据此豁免宽限内的
#: 掉线。键始终为在册设备 id，集合有限；stop 时清空。
_install_reboot_at: dict[str, float] = {}

_running = False


def _record(outcome: str, message: str, device_id: str, *, level: str = "INFO", **extra: object) -> None:
    """记录电源计划终态：委托 audit 的统一写入路径（outcome 为事件名后缀）。"""
    audit_store.record_job_run(
        event=f"power.{outcome}",
        message=message,
        level=level,
        device_id=device_id,
        job="power",
        outcome=JobOutcome(outcome),
        extra=extra,
    )


def _warn_once(device_id: str, key: str, event: str, message: str, **extra: object) -> bool:
    """对同一设备同一事件的 WARNING 日志限频，并返回是否实际发送。

    需要与日志同节奏写入审计记录的调用方据此判定。

        首次判定以"没有记录"为准：单调时钟的原点为机器启动，刚启动时读数小于窗口，
        使用 0.0 作为哨兵会导致首轮告警被视为"刚刚发送"而被忽略。
    """
    now = time_module.monotonic()
    last = _last_warn_at.get(f"{device_id}:{key}")
    if last is not None and now - last < WARN_THROTTLE_S:
        return False
    _last_warn_at[f"{device_id}:{key}"] = now
    log_event("WARNING", event, message, device_id=device_id, **extra)
    return True


# ── 原语：全库仅有的两个钟面/布防入口 ──────────────────────────────────────


async def _clock_write(device_id: str, target_wall: str, *, rearm: bool) -> CommandOutcome:
    """墙钟写入的原始结果；供 resume 将失败映射为 HTTP problem。"""
    result = await device_actions.send_command_and_wait(
        device_id, actions.CLOCK_SET, {"datetime": target_wall, "rearm": rearm}
    )
    if result.get("status") != outcomes.OK.value:
        _warn_once(
            device_id,
            f"step:{target_wall}",
            "power.step-failed",
            "墙钟写入失败",
            target=target_wall,
            reason_code=str(result.get("reason_code") or "-"),
        )
        return result
    device_clock.forget(device_id)  # 原偏差对应旧钟面，已失效，等待下一帧重新收敛。
    log_event("INFO", "power.step-applied", "设备墙钟已按绝对目标写准", device_id=device_id, target=target_wall)
    return result


async def _step_wall_clock(device_id: str, target_wall: str, *, rearm: bool) -> bool:
    """将设备墙钟一次性写入绝对钟面（chrony makestep 语义）。

    [target_wall] 为设备钟面应显示的时刻（`YYYY-MM-DD HH:MM:SS`）。目标始终由服务端时间轴计算，
    与设备当前读数无关；重复写入结果一致，误差不累积。
    [rearm] 由调用方按营业时段判定（见 [_correct_clock]），表示设备端写钟后是否按本地
    事实重新布防 MCU 常规计划；hold 施加时传入 false（其自身布防已生效）。
    """
    result = await _clock_write(device_id, target_wall, rearm=rearm)
    return result.get("status") == outcomes.OK.value


async def _arm_mcu(device_id: str, off_at: str, on_at: str, day_offset: int = 0) -> bool:
    """将一组断电/上电目标（设备钟面 HH:MM）写入 MCU 并返回是否成功。

    设备端使用自身时钟换算相对延时：断电延时从命令生效起算并加 [day_offset] 个整日
    顺延（整夜覆盖布防传入 1，表示断电目标为次日 auto_close_time）；上电延时从断电时刻
    起算，若目标时刻已过则顺延至次日（表示"下一个"目标时刻）。写入行为与重布语义见
    docs/device-poweroff.md。
    """
    result = await device_actions.send_command_and_wait(
        device_id, actions.POWER_SCHEDULE, {"off_at": off_at, "on_at": on_at, "off_day_offset": day_offset}
    )
    if result.get("status") != outcomes.OK.value:
        _warn_once(
            device_id,
            f"arm:{off_at}",
            "power.arm-failed",
            "MCU 布防失败",
            off_at=off_at,
            on_at=on_at,
            reason_code=str(result.get("reason_code") or "-"),
        )
        return False
    log_event("INFO", "power.armed", "MCU 已布防", device_id=device_id, off_at=off_at, on_at=on_at)
    return True


# ── 换算辅助 ──────────────────────────────────────────────────────────────


def _now_utc() -> datetime:
    """返回当前 UTC 时间（aware）。

    作为模块级函数而非散落的 datetime.now 调用，测试注入时间的唯一入口即位于此
    （hold 施加与恢复的判定均基于该函数）。"""
    return datetime.now(UTC)


def _fact_minute(text: str) -> int:
    """解析上报事实的时刻（`HH:MM`，close 与 open 均适用），返回当天分钟数。

    该时刻已在网关入口按 HH:MM 校验（device.status 分支），此处的非 None 属于入口
    校验的推论；assert 用于显式声明该不变式，不属于失效保护。
    """
    minute = parse_time(text)
    assert minute is not None, f"事实时刻形状损坏（网关入口应已拦截）：{text!r}"
    return minute


def _local_now(device_id: str, zone_offset_minutes: int) -> datetime:
    """返回设备表盘当前的当地读数。

    调用方必须先通过 device_clock.has 判断是否存在偏差记录（无记录时无法换算）；此处不重复判空——
    存在性判断与换算分离，类型上不存在 None。"""
    now_utc = _now_utc() - timedelta(seconds=device_clock.get(device_id))
    return now_utc.astimezone(timezone(timedelta(minutes=zone_offset_minutes)))


def _wall_text(moment_local: datetime) -> str:
    """将表盘时刻（由 [to_local] 生成的 aware datetime）转换为设备墙钟文本。

    to_local 的本地字段即表盘读数，直接读取字段；不得经 format_rfc3339 转回 UTC
    再格式化，否则会把墙钟表示为 UTC 字面值，导致时区偏差（开发阶段曾出现该问题）。
    """
    return moment_local.strftime("%Y-%m-%d %H:%M:%S")


def _resume_offset_s(local_now: datetime, close_minute: int, open_minute: int) -> int:
    """计算偏移量（秒），即表盘当前时刻至恢复时刻的间隔。

    恢复时刻为午夜后 [RESUME_AFTER_MIDNIGHT_MIN] 分钟（午夜前后触发均适用：
    23:49 触发偏移 21 分钟至 00:10；00:05 触发偏移 5 分钟同样至 00:10）。
    对于 close 位于凌晨的跨午夜情形（close 早于上报的 open，且已越过午夜加 10 分钟），
    恢复时刻改为 close 加 [RESUME_AFTER_MIDNIGHT_MIN]：恢复时刻必须晚于被跳过的 close，
    此时午夜加 10 分钟已属于过去，按其计算会产生接近一整天的跳变。
    """
    minute_of_day = local_now.hour * 60 + local_now.minute
    if close_minute < open_minute and close_minute > RESUME_AFTER_MIDNIGHT_MIN:
        return ((close_minute + RESUME_AFTER_MIDNIGHT_MIN - minute_of_day) % (24 * 60)) * 60
    return ((24 * 60 - minute_of_day + RESUME_AFTER_MIDNIGHT_MIN) % (24 * 60)) * 60


def _hold_due(now_local: datetime, close_minute: int) -> bool:
    """判断当前本地时间是否处于触发窗口。

    触发窗为 [close − 触发提前量, close)。close 早于提前量时窗口跨午夜
    （如 close=00:05 → 窗口 23:56–00:05），按模一天计算。"""
    trigger_minute = (close_minute - HOLD_TRIGGER_MARGIN_MIN) % (24 * 60)
    minute_of_day = now_local.hour * 60 + now_local.minute
    if trigger_minute <= close_minute:
        return trigger_minute <= minute_of_day < close_minute
    return minute_of_day >= trigger_minute or minute_of_day < close_minute


def _skipped_close_moment(hold_started_at: datetime, close_minute: int, zone_offset_minutes: int) -> datetime:
    """返回被跳过的断电时刻（真实当地轴）：hold 建立后首次到达的 autoCloseTime。

    意图过期以该时刻为界。day_offset=1 的候选必然晚于建立时刻，因此总是存在返回值，
    无需做 None 判断。
    """
    started_local = hold_started_at.astimezone(timezone(timedelta(minutes=zone_offset_minutes)))
    # 若当日候选早于建立时刻（hold 建立当晚 close 已过），次日同一时刻必然晚于该时刻
    # （日期严格后移一天），因此循环始终有返回值，无需失效安全分支。
    for day_offset in (0, 1):
        moment = started_local.replace(
            hour=close_minute // 60, minute=close_minute % 60, second=0, microsecond=0
        ) + timedelta(days=day_offset)
        if moment > started_local:
            return moment
    return moment


# ── 对账器 ────────────────────────────────────────────────────────────────


async def tick_once() -> None:
    """对账入口：由 core/background 每 [TICK_INTERVAL_S] 调用一轮。

    每台设备的一轮对账是完整的"读取状态 → 判定 → 下发"任务，提交至共享执行器；
    与调度器的续期、power 的帧驱动重分配、手动分配/结算共用同一串行边界。
    上一轮尚未结束时本轮跳过（coalesce），不产生重复对账。
    """
    records = await run_with_session(devices_service.list_devices)
    device_ids = [str(record["device_id"]) for record in records if not record["retired"]]
    for device_id in device_ids:
        try:
            await device_automation.run(
                device_id,
                "power.reconcile",
                _reconcile_factory(device_id),
                timeout_s=RECONCILE_TIMEOUT_S,
                origin=CommandOrigin.POWER_RECONCILE,
                coalesce=True,
            )
        except device_automation.QueueFullError:
            _warn_once(device_id, "automation-queue", "power.queue-full", "设备自动化队列已满，本轮跳过")
        except device_automation.JobTimeoutError:
            _warn_once(device_id, "automation-timeout", "power.reconcile-timeout", "对账任务超时，下一轮重试")


def _reconcile_factory(device_id: str) -> Callable[[device_automation.JobContext], Awaitable[None]]:
    async def run(_context: device_automation.JobContext) -> None:
        await _reconcile_device(device_id)

    return run


async def _reconcile_device(device_id: str) -> None:
    """对单台设备执行对账，使影子行状态收敛至期望状态；每一步幂等，失败记录后等待下一轮。"""
    facts = await run_with_session(devices_service.device_facts, device_id)
    if facts is None:
        _warn_once(device_id, "facts", "power.facts-missing", "设备尚未上报开关机计划，本轮跳过")
        return
    close, zone = facts.auto_close_time, facts.zone_offset_minutes
    config = await run_with_session(config_store.effective, device_id)
    hold = await run_with_session(devices_crud.get_hold, device_id)

    if hold is None:
        await _correct_clock(device_id, config, facts)
        if config[HOLD_ENABLED_KEY]:
            await _maybe_request_automated_hold(device_id, config, close, zone)
        hold = await run_with_session(devices_crud.get_hold, device_id)
        if hold is None:
            return

    if hold["offset_s"] is None:
        await _apply_hold(device_id, config, hold, facts)
        return
    await _watch_armed(device_id, hold)
    # 帧驱动的重分配之外，对账也补一次：丢帧或瞬时前置拒绝都能在下一轮收敛。
    # 有分配正在执行时让路——命令结果到帧派生之间不能拿旧现态再判一次。
    if _has_pending_assignments(hold) and not _session_work_pending(device_id):
        students = students_of(config, HOLD_STUDENTS_KEY)
        sessions = await run_with_session(doors_service.open_sessions, device_id)
        occupying = {item.cert_no: item for item in sessions}
        await _reassign(device_id, hold, students, occupying)
    await _resume_if_due(device_id, hold)


async def _maybe_request_automated_hold(
    device_id: str,
    config: JsonObject,
    close: str,
    zone: int,
) -> None:
    """名单内用户仍在占用且到达触发窗时，建立 hold 意图（状态先行）。

    设备在线不是请求阶段的前置条件：意图先写入数据库，施加阶段在设备离线时静默等待
    重连；close 前仍未施加时由作废校验清除并记录审计。设备离线属于连接域事实，
    不在此处按每分钟一次的轮询记录为"触发窗失败"告警。
    """
    if not device_clock.has(device_id):
        return  # 首次 pong 到达前无法计算表盘时间，触发窗无法判定。
    local_now = _local_now(device_id, zone)
    if not _hold_due(local_now, _fact_minute(close)):
        return
    students = students_of(config, HOLD_STUDENTS_KEY)
    sessions = await run_with_session(doors_service.open_sessions, device_id)
    occupying = [item for item in sessions if item.cert_no in students]
    if not occupying:
        return  # 当前无占用，无需建立 hold。
    await run_with_session(devices_crud.start_hold, device_id, HoldSource.AUTOMATED)
    log_event(
        "INFO",
        "power.hold-requested",
        "名单内学生仍在占用，建立今晚延长服务",
        device_id=device_id,
        students=len(occupying),
    )


async def _apply_hold(
    device_id: str,
    config: JsonObject,
    hold: dict[str, Any],
    facts: DeviceFacts,
) -> None:
    """施加偏置：执行一次整夜覆盖布防（截止时间为次日 auto_close_time）与一次拨钟（至恢复时刻）。

    严格顺序约束：**布防必须先于时钟调整**。墙钟被调整至超过旧布防的截止时刻（今晚 23:58）
    会立即断电（docs/device-poweroff.md 的实测记录），因此必须先将截止时间推迟至拨钟后的钟面之外（次日）。
    """
    close, open_at, zone = facts.auto_close_time, facts.auto_open_time, facts.zone_offset_minutes
    students = students_of(config, HOLD_STUDENTS_KEY)
    skipped_close = _skipped_close_moment(hold["started_at"], _fact_minute(close), zone)
    now_real_local = _now_utc().astimezone(timezone(timedelta(minutes=zone)))
    if now_real_local > skipped_close:
        if hold["arming_deadline"] is not None:
            # 布防已写入 MCU、拨钟未完成便越过 close：清除状态会使整夜覆盖布防保留在设备上却失去跟踪，
            # 也违反 resume 对 arming 状态的判定。保留至布防截止时刻——届时该轮布防要么已断电、
            # 要么已被 MCU 丢弃，再清除不会留下未被跟踪的今晚延长服务。
            if _now_utc() < hold["arming_deadline"]:
                if _warn_once(
                    device_id,
                    "armed-close-passed",
                    "power.armed-close-passed",
                    "关机时刻已过但整夜覆盖布防已在位，今晚延长服务保留待人工确认",
                ):
                    await run_in_threadpool(
                        _record,
                        "hold-failed",
                        "关机时刻已过但整夜覆盖布防已在位，请人工确认今晚是否延长",
                        device_id,
                        level="WARNING",
                    )
                return
            await run_with_session(devices_crud.clear_hold, device_id)
            await run_in_threadpool(
                _record, "skipped", "布防周期已结束，作废残留的今晚延长服务意图", device_id, level="WARNING"
            )
            return
        # close 已过（离线错过完整触发窗，或意图延续至次日）：作废本轮 hold，不执行无意义的拨钟。
        await run_with_session(devices_crud.clear_hold, device_id)
        await run_in_threadpool(_record, "skipped", "关机时刻已过，今晚延长服务意图作废", device_id, level="WARNING")
        return
    if not _hold_due(now_real_local, _fact_minute(close)):
        return  # 触发窗未到：意图保留至窗内再施加（手动提前操作在此等待）。

    if not manager.is_online(device_id):
        return  # 设备离线无法下发命令：不下发、不记录审计，重新上线后下一轮自动施加。
    if not device_clock.has(device_id):
        _warn_once(device_id, "no-skew", "power.no-skew", "还没有钟偏差记录，暂缓施加")
        return
    if _session_work_pending(device_id):
        # 跳钟会清空喷头；当前有会话命令正在执行或排队（含命令已结束、帧尚未派生的宽限），
        # 先等待本轮结束，下一轮再施加。意图保留在影子行上。
        log_event("INFO", "power.hold-waiting-assign", "有会话命令在途，本轮不施加今晚延长服务", device_id=device_id)
        return
    local_now = _local_now(device_id, zone)
    offset_s = _resume_offset_s(local_now, _fact_minute(close), _fact_minute(open_at))
    sessions = await run_with_session(doors_service.open_sessions, device_id)
    assignments = [
        {"door_no": item.door_no, "cert_no": item.cert_no, "done": False, "failed": False}
        for item in sessions
        if item.cert_no in students
    ]

    # ① 整夜覆盖布防：断电目标为次日 auto_close_time（off_day_offset=1 顺延一天），
    # 上电延时由同一次布防写入（断电后次日 auto_open_time）。布防写入位于拨钟之前（此时表盘
    # 等于真实时间轴），拨钟将表盘推过午夜进入次日；布防截止在表盘轴上为次日 23:58，
    # 偏置存续期间与写准回退后均不会在今晚触发。恢复时墙钟写回将表盘拨回真实时间轴，截止的
    # 真实映射随之固定为真实次日 23:58。
    close_minute = _fact_minute(close)
    close_today_real = now_real_local + timedelta(
        minutes=(close_minute - now_real_local.hour * 60 - now_real_local.minute) % (24 * 60)
    )
    arming_deadline = (close_today_real + timedelta(hours=24)).astimezone(UTC)
    if not await _arm_mcu(device_id, close, open_at, day_offset=1):
        await run_in_threadpool(_record, "hold-failed", "整夜覆盖布防失败，下一轮重试", device_id, level="WARNING")
        return
    # 布防已生效：先写入截止时间，再拨钟。拨钟失败时意图仍为 pending，但该行使恢复流程能够
    # 区分"尚未发送命令"与"布防已生效"；后者不可仅清除状态（见 resume）。
    await run_with_session(devices_crud.mark_hold_armed, device_id, arming_deadline)
    # ② 写钟至恢复时刻（绝对钟面；目标与设备当前读数无关，重复写入结果一致）。
    if not await _step_wall_clock(device_id, _wall_text(local_now + timedelta(seconds=offset_s)), rearm=False):
        await run_in_threadpool(_record, "hold-failed", "墙钟写入失败，下一轮重试", device_id, level="WARNING")
        return
    # ③ 写入施加结果并记录审计（意图已在状态先行步骤写入）。started_at 记录施加时刻：
    # 恢复时刻等于施加时刻加偏移，恢复判定与看板均基于该时间轴计算。布防截止的真实时间轴时刻
    # （次日 auto_close_time）随恢复时的墙钟写回而固定。
    await run_with_session(devices_crud.mark_hold_applied, device_id, offset_s, assignments, arming_deadline)
    await run_in_threadpool(
        _record,
        "hold-applied",
        "今晚延长服务已生效（整夜覆盖布防）",
        device_id,
        offset_s=offset_s,
        students=len(assignments),
    )


def note_install_started(device_id: str) -> None:
    """gateway 通知：该设备的 OTA 自安装进入 installing 状态，随后进程重启导致的掉线属于预期行为。"""
    _install_reboot_at[device_id] = time_module.monotonic()


def _install_reboot_recent(device_id: str) -> bool:
    """该设备是否处于安装重启宽限窗内（[OTA_INSTALL_REBOOT_GRACE_S]）。"""
    moment = _install_reboot_at.get(device_id)
    return moment is not None and time_module.monotonic() - moment < OTA_INSTALL_REBOOT_GRACE_S


async def _watch_armed(device_id: str, hold: dict[str, Any]) -> None:
    """记录已施加 hold 的掉线可见性。

    布防仅执行一次，MCU 可能静默丢弃（docs/device-poweroff.md 的实测记录）。设备在
    布防截止前掉线表示延长服务可能未生效，该情况必须对运维可见。OTA 自安装重启导致的
    掉线属于预期行为，予以豁免；掉线本身不触发补救操作（人员不在时断电属于安全方向）；
    截止后掉线属于断电的正常表现，不产生告警。
    """
    deadline = hold["arming_deadline"]
    if deadline is None or _now_utc() >= deadline:
        return
    if manager.is_online(device_id):
        return
    if _install_reboot_recent(device_id):
        return
    if _warn_once(device_id, "hold-offline", "power.hold-offline", "延长期间设备掉线，布防可能未生效"):
        await run_in_threadpool(
            _record, "hold-failed", "延长期间设备掉线，请人工确认今晚是否延长", device_id, level="WARNING"
        )


async def _resume_if_due(device_id: str, hold: dict[str, Any]) -> None:
    """执行恢复判定：恢复时刻已过（施加时刻加偏移）且设备空闲时清除 hold 列。

    恢复等待恢复时刻，而非被跳过的 close；延长的目的即越过 close，close 一过即恢复等同于未延长
    （2026-11-20 事故：六台设备在 23:58 被恢复，午夜前后集体断电）。
    恢复由 [resume] 完成：写回真实墙钟（无条件，不依赖 time_sync 开关）后清除 hold；
    今晚断电由整夜覆盖布防的截止时间负责。
    """
    started_at = hold["started_at"]
    offset_s = hold["offset_s"]
    if started_at is None or offset_s is None:
        return
    if _now_utc() < started_at + timedelta(seconds=offset_s):
        return
    if _session_work_pending(device_id) or _has_recent_attempt(hold):
        return  # 会话命令正在执行或刚下发：时钟跳变会清空会话，下一轮再恢复。
    if await run_with_session(doors_service.open_sessions, device_id):
        return  # 当前有用户占用：时钟跳变会清空会话，待人员离开后再恢复。
    if not manager.is_online(device_id):
        return  # 设备已离线（截止时刻到达即断电）：待重新连接且空闲后自动恢复。
    try:
        await resume(device_id, origin=HoldSource.AUTOMATED)
    except ApiProblemError:
        return  # 失败终态已由 resume 写入 job_runs；对账在下一轮重试。


# ── 校正（following_schedule 下才进行；hold 期间的偏差是故意的）────────────


async def _correct_clock(device_id: str, config: JsonObject, facts: DeviceFacts) -> None:
    """自动校时：偏差超过阈值且无用户占用时，将墙钟一次性写入准确时间（绝对钟面）。

    目标为真实当地钟面（服务端时间轴加上报时区）。营业时段内（open 至 close）写准后
    重新布防常规计划（rearm=true）；已过今晚 close 的校正不重新布防——此时重布防会将断电
    推迟至次日，使延长服务变为 24 小时，断电由既有布防截止时间负责。
    """
    if not config.get("time_sync_enabled"):
        return
    if not device_clock.has(device_id):
        return  # 尚无偏差记录（首次 pong 之前），无法判定。
    if _session_work_pending(device_id):
        return  # 会话命令正在执行：校钟跳变会清空会话，下一轮再校正。
    if await run_with_session(doors_service.open_sessions, device_id):
        return  # 当前有用户占用：校钟跳变会清空会话，待人员离开后再校正。
    if not manager.is_online(device_id):
        return  # 夜间断电属于常态：设备离线时不发送命令，不记录审计。
    skew = device_clock.get(device_id)
    if abs(skew) < TIME_SYNC_THRESHOLD_S:
        return
    close, open_at, zone = facts.auto_close_time, facts.auto_open_time, facts.zone_offset_minutes
    close_minute = _fact_minute(close)
    open_minute = _fact_minute(open_at)
    local_real = _now_utc().astimezone(timezone(timedelta(minutes=zone)))
    in_open_hours = ((local_real.hour * 60 + local_real.minute - open_minute) % 1440) < (
        (close_minute - open_minute) % 1440
    )
    log_event("INFO", "time-sync.step-pending", "设备钟偏差超阈值，写准", device_id=device_id, skew_s=round(skew, 1))
    if await _step_wall_clock(device_id, _wall_text(local_real), rearm=in_open_hours):
        log_event("INFO", "time-sync.corrected", "设备钟偏差已校正", device_id=device_id, skew_s=round(skew, 1))
    else:
        _warn_once(device_id, "correct", "time-sync.correction-failed", "设备钟偏差校正失败，下一轮重试")


# ── 重分配（帧驱动）──────────────────────────────────────────────────────


def on_frame(device_id: str) -> None:
    """处理帧到达事件：将 hold 施加时因结算被清除的名单内用户重新分配回原喷头（每人一次）。

    同步执行并立即返回，帧处理路径不得等待命令。实际分配提交至共享执行器；同类
    任务按设备合并，任务开始执行时才读取 hold 与会话当前状态。重分配标记保存在
    hold_assignments 的 JSON 中（done/failed），进程重启不丢失。
    """
    if not _running:
        return
    device_automation.submit(
        device_id,
        "power.reassign",
        _reassign_factory(device_id),
        origin=CommandOrigin.POWER_REASSIGN,
    )


def _reassign_factory(device_id: str) -> Callable[[device_automation.JobContext], Awaitable[None]]:
    async def run(_context: device_automation.JobContext) -> None:
        await _on_frame_task(device_id)

    return run


async def _on_frame_task(device_id: str) -> None:
    hold = await run_with_session(devices_crud.get_hold, device_id)
    if hold is None or hold["offset_s"] is None or not hold["assignments"]:
        return
    config = await run_with_session(config_store.effective, device_id)
    students = students_of(config, HOLD_STUDENTS_KEY)
    sessions = await run_with_session(doors_service.open_sessions, device_id)
    occupying = {item.cert_no: item for item in sessions}
    await _reassign(device_id, hold, students, occupying)


def _has_pending_assignments(hold: dict[str, Any]) -> bool:
    """hold 里是否还有未完成的分配（done/failed/cancelled 都不再动）。"""
    return any(
        not item.get("done") and not item.get("failed") and not item.get("cancelled")
        for item in hold.get("assignments") or []
    )


def _session_work_pending(device_id: str) -> bool:
    """该设备是否有会话命令在途或排队。

    租约覆盖「命令已结束、帧尚未派生」的窗口；执行器队列覆盖「会话命令已提交、
    但还没轮到执行」的窗口（手动分配/结算、调度器续期）。两者任一成立时，
    power 的写钟/恢复都必须让路。
    """
    return sessions_service.has_inflight_assign(device_id) or device_automation.has_pending(device_id, "session:")


def _has_recent_attempt(hold: dict[str, Any]) -> bool:
    """是否有刚下发、尚在观察时限内的分配：写钟/恢复必须先等它落定。"""
    now = utcnow()
    for item in hold.get("assignments") or []:
        if item.get("done") or item.get("failed") or item.get("cancelled"):
            continue
        attempted_at = parse_rfc3339(str(item.get("attempted_at") or ""))
        if attempted_at is not None and (now - attempted_at).total_seconds() < ASSIGN_OBSERVE_TIMEOUT_S:
            return True
    return False


def on_session_settled(event: SessionSettled) -> None:
    """处理结算成功事件：取消该学号尚未完成的 hold 重分配。

    结算表示用户主动结束会话（或自动结算判定用户已离开），优先级高于 hold 施加时的重分配意图；
    若不取消，下一次帧或对账会将其重新分配。
    """
    with session_scope() as session:
        hold = devices_crud.get_hold(session, event.device_id)
        if hold is None or hold["offset_s"] is None:
            return
        for index, assignment in enumerate(hold.get("assignments") or []):
            if str(assignment.get("cert_no")) != event.cert_no:
                continue
            if assignment.get("done") or assignment.get("failed") or assignment.get("cancelled"):
                continue
            devices_crud.cancel_assignment(session, event.device_id, index)
            _record(
                "skipped",
                "用户已结算，取消今晚延长服务的重分配",
                event.device_id,
                cert_no=event.cert_no,
            )


async def _reassign(
    device_id: str,
    hold: dict[str, Any],
    students: dict[str, str],
    occupying: dict[str, Any],
) -> None:
    """将名单内用户重新分配回施加瞬间的原喷头，每人仅执行一次。

    - 施加后用户重新创建会话（assigned_at ≥ hold_started_at）：已成立，标记为 done。
    - 施加前的残留会话仍存在（浴室端尚未清除）：等待，不标记。
    - 前置检查拒绝（喷头被他人占用、用户已有会话）：命令未下发，等待下一帧，不计为重试。
    - 命令已下发且返回 ok：先记录 attempted，观测到会话后标记 done；超过观测时限仍无会话
      则标记 failed，不再重试。
    - 用户已显式结算：标记 cancelled，不再重分配。
    """
    started_at = format_rfc3339(hold["started_at"])
    for index, assignment in enumerate(hold["assignments"]):
        if assignment.get("done") or assignment.get("failed") or assignment.get("cancelled"):
            continue
        door_no = int(assignment["door_no"])
        cert_no = str(assignment["cert_no"])
        password = students.get(cert_no)
        if password is None:
            log_event("INFO", "power.students-changed", "该用户已不在名单中，不执行分配", device_id=device_id)
            await run_with_session(devices_crud.mark_assignment, device_id, index, done=True)
            continue
        door_session = occupying.get(cert_no)
        if door_session is not None and str(door_session.assigned_at) >= started_at:
            await run_with_session(devices_crud.mark_assignment, device_id, index, done=True)  # 已成立
            await run_in_threadpool(
                _record,
                "reassigned",
                "已重分配回原喷头",
                device_id,
                door_no=door_no,
                cert_no=cert_no,
            )
            continue
        if door_session is not None:
            continue  # 施加前的残留会话尚未清除，等待下一帧。
        attempted = assignment.get("attempted_at")
        if attempted:
            attempted_at = parse_rfc3339(str(attempted))
            if attempted_at is not None and (utcnow() - attempted_at).total_seconds() < ASSIGN_OBSERVE_TIMEOUT_S:
                continue  # 命令已下发，等待从帧派生会话记录。
            await run_with_session(devices_crud.mark_assignment, device_id, index, done=False)
            await run_in_threadpool(
                _record,
                "reassign-failed",
                "分配命令已下发但未观察到会话，记为失败",
                device_id,
                level="WARNING",
                door_no=door_no,
                cert_no=cert_no,
            )
            continue
        try:
            result = await sessions_service.perform_assign(
                device_id, AssignRequest(door_no=door_no, cert_no=cert_no, password=password)
            )
        except ApiProblemError as exc:
            log_event(
                "INFO",
                "power.reassign-waiting",
                "当前不满足重分配条件，等待下一帧",
                device_id=device_id,
                door_no=door_no,
                problem=exc.problem.code,
            )
            continue
        if result.get("status") == outcomes.OK.value:
            # 命令返回 ok 仅表示 UI 流程完成，实际结果以会话记录为准。先记录为"等待确认"，
            # 下一帧或下一轮对账观测到会话后才标记 done（见模块顶部的单写边界）。
            await run_with_session(devices_crud.mark_assignment_attempted, device_id, index, format_rfc3339(utcnow()))
            await run_in_threadpool(
                _record,
                "assign-waiting",
                "分配命令已下发，等待会话确认",
                device_id,
                door_no=door_no,
                cert_no=cert_no,
            )
        else:
            await run_with_session(devices_crud.mark_assignment, device_id, index, done=False)
            await run_in_threadpool(
                _record,
                "reassign-failed",
                "重分配失败，不再重试",
                device_id,
                level="WARNING",
                door_no=door_no,
                cert_no=cert_no,
                reason_code=str(result.get("reason_code") or "-"),
            )


# ── 端点核心与看板 ────────────────────────────────────────────────────────


def request_hold(session: Session, device_id: str) -> HoldStatus:
    """手动延长服务（manual hold）：建立意图，由对账器在触发窗内施加。

    已处于 hold 中时幂等返回当前状态；主开关关闭时拒绝。不要求设备在线——意图持久保存，
    离线错过触发窗时由对账器的作废校验处理；触发窗前的请求在对账器中保持 pending 直至进入窗口。
    """
    record = devices_service.get_device(session, device_id)
    if record is None:
        raise ApiProblemError(DEVICE_NOT_FOUND, f"设备 {device_id} 不在档案里")
    if record["retired"]:
        raise ApiProblemError(problems.DEVICE_RETIRED, f"设备 {device_id} 已停用")
    config = config_store.effective(session, device_id)
    if not config.get(HOLD_ENABLED_KEY):
        raise ApiProblemError(problems.HOLD_DISABLED, "今晚延长服务已停用")
    existing = devices_crud.get_hold(session, device_id)
    if existing is None:
        devices_crud.start_hold(session, device_id, HoldSource.MANUAL)
        log_event("INFO", "power.hold-requested", "运维手动建立今晚延长服务", device_id=device_id)
        existing = devices_crud.get_hold(session, device_id)
    assert existing is not None  # start_hold 刚建立了它；设备不在册的早一步被守卫挡下
    return _hold_view(session, device_id, existing)


def hold_status(session: Session, device_id: str) -> HoldStatus:
    """今晚延长服务的只读状态（GET /hold）：未建立意图时返回 404。

    纯读取操作：不建立、不清除、不施加。意图登记通过 POST /hold，恢复通过 POST /resume；
    返回结构与派生判据同源（[_hold_view]），与看板的 holds 列表逐字段一致。
    """
    if devices_service.get_device(session, device_id) is None:
        raise ApiProblemError(DEVICE_NOT_FOUND, f"设备 {device_id} 不在档案里")
    hold = devices_crud.get_hold(session, device_id)
    if hold is None:
        raise HTTPException(status_code=404, detail=f"设备 {device_id} 未建立今晚延长服务")
    return _hold_view(session, device_id, hold)


def _clock_failure_problem(outcome: CommandOutcome) -> problems.Problem:
    """把墙钟写入的失败结果映射为 HTTP problem。"""
    if str(outcome.get("reason_code") or "") == reason_codes.DEVICE_OFFLINE.code:
        return problems.DEVICE_OFFLINE
    if str(outcome.get("status") or "") == outcomes.TIMEOUT.value:
        return problems.DEVICE_TIMEOUT
    if str(outcome.get("status") or "") == outcomes.REJECTED.value:
        return problems.SERVER_OVERLOADED  # 下发队列满：与 actions.reject_overloaded 同一语义
    return problems.DEVICE_COMMAND_FAILED


def _clock_failure_detail(outcome: CommandOutcome) -> str:
    message = str(outcome.get("terminal_message") or "").strip()
    return message or "设备未确认时间写入请求"


async def resume(device_id: str, *, origin: HoldSource) -> ResumeResult:
    """恢复电源计划状态（Resume Schedule）。

    将墙钟写回真实时刻（hold 自身的第二步，无条件执行，不依赖 time_sync 开关：若偏置未写回，表盘会持续偏移，下一晚的恢复
    时刻计算将被破坏），清除 hold 列，并回到 following_schedule 状态。

        恢复时刻前的手动恢复同时作为尽力取消：将钟面写至当前时刻加 1.5 分钟后断电，使设备
    按操作者意图尽早停机；恢复时刻后的自动恢复不执行取消，整夜覆盖布防的截止时间（次日
    auto_close_time）使设备运行至次日自然关闭。写准后原偏差失效，表盘回到真实时间轴，
    布防截止的真实映射随之固定。

    **尚未施加的意图**（hold_offset_s 为空）没有拨钟，也没有需要写回的偏置：仅清除状态，
    不发送任何命令，设备离线时也可取消。已写入布防但未完成拨钟（arming_deadline 非空）
    是唯一例外：清除状态会使整夜覆盖布防保留在 MCU 上，因此抛出 `hold-arming-pending`，
    等待对账完成施加后走已施加路径。

    origin 区分两类调用方：后台对账的自动恢复记录至 job_runs（后台任务审计主体）；
    运维通过 API 的手动恢复不作为后台任务记录，其审计已体现在接口调用与命令流水
    （POST /resume 与由此下发的 clock.set），仅输出 stdout 日志。

    返回 `ResumeResult` 仅覆盖成功类结果：`resumed`、`cancelled`、`not-holding`。
    失败情形（离线、超时、事实缺失、正在写入设备、布防已写入但拨钟未完成）一律抛出
    problem+json，通过 HTTP 状态码与 problem type 表达，不以 `resumed=false` 混合表示。
    """
    if await run_with_session(devices_service.get_device, device_id) is None:
        raise ApiProblemError(problems.DEVICE_NOT_FOUND, f"设备 {device_id} 不在档案里")
    hold = await run_with_session(devices_crud.get_hold, device_id)
    if hold is None:
        return {
            "device_id": device_id,
            "previous_state": None,
            "outcome": ResumeOutcome.NOT_HOLDING,
            "clock_restored": False,
        }
    if hold["offset_s"] is None:
        if hold["arming_deadline"] is not None:
            log_event(
                "WARNING",
                "power.resume-blocked",
                "整夜覆盖布防已写入但拨钟未完成，不能只清状态",
                device_id=device_id,
            )
            raise ApiProblemError(
                problems.HOLD_ARMING_PENDING,
                "整夜覆盖布防已写入，拨钟尚未完成，请稍后重试",
                headers={"Retry-After": str(int(TICK_INTERVAL_S))},
            )
        facts = await run_with_session(devices_service.device_facts, device_id)
        if facts is not None:
            real_local = _now_utc().astimezone(timezone(timedelta(minutes=facts.zone_offset_minutes)))
            close_minute = _fact_minute(facts.auto_close_time)
            expired = real_local > _skipped_close_moment(hold["started_at"], close_minute, facts.zone_offset_minutes)
            if (
                not expired
                and manager.is_online(device_id)
                and device_clock.has(device_id)
                and _hold_due(real_local, close_minute)
            ):
                # 触发窗内且设备在线：对账器可能正在施加（命令 await 期间状态仍为 pending）。
                # 允许其完成本轮执行，下一轮再按 applied/arming 路径恢复。
                log_event("INFO", "power.resume-deferred", "今晚延长服务正在写入设备，暂缓取消", device_id=device_id)
                raise ApiProblemError(
                    problems.HOLD_APPLYING,
                    "今晚延长服务正在写入设备，请稍后重试",
                    headers={"Retry-After": str(int(TICK_INTERVAL_S))},
                )
        await run_with_session(devices_crud.clear_hold, device_id)
        log_event("INFO", "power.resumed", "运维取消尚未生效的今晚延长服务（未下发任何命令）", device_id=device_id)
        return {
            "device_id": device_id,
            "previous_state": HoldState.PENDING,
            "outcome": ResumeOutcome.CANCELLED,
            "clock_restored": False,
        }
    if _session_work_pending(device_id) or _has_recent_attempt(hold):
        log_event("WARNING", "power.resume-deferred-assign", "有会话命令在途或尚未确认，暂缓恢复", device_id=device_id)
        raise ApiProblemError(
            problems.HOLD_APPLYING,
            "设备正在执行分配或等待确认，请稍后重试",
            headers={"Retry-After": str(int(TICK_INTERVAL_S))},
        )
    facts = await run_with_session(devices_service.device_facts, device_id)
    if facts is None:
        if origin is HoldSource.AUTOMATED:
            await run_in_threadpool(_record, "resume-failed", "上报事实缺失，无法写回墙钟", device_id, level="WARNING")
        else:
            log_event("WARNING", "power.resume-failed", "上报事实缺失，无法写回墙钟", device_id=device_id)
        raise ApiProblemError(problems.HOLD_FACTS_MISSING, "设备未上报开关机计划，暂时无法恢复常规时间设置")
    real_local = _now_utc().astimezone(timezone(timedelta(minutes=facts.zone_offset_minutes)))
    outcome = await _clock_write(device_id, _wall_text(real_local), rearm=False)
    if outcome.get("status") != outcomes.OK.value:
        if origin is HoldSource.AUTOMATED:
            await run_in_threadpool(
                _record, "resume-failed", "墙钟写回失败，hold 保持，下一轮重试", device_id, level="WARNING"
            )
        else:
            log_event("WARNING", "power.resume-failed", "墙钟写回失败，hold 保持，下一轮重试", device_id=device_id)
        raise ApiProblemError(_clock_failure_problem(outcome), _clock_failure_detail(outcome))
    await _cancel_arming_if_pending(device_id, hold, facts.auto_open_time, real_local)
    await run_with_session(devices_crud.clear_hold, device_id)
    if origin is HoldSource.AUTOMATED:
        await run_in_threadpool(_record, "resumed", "已恢复常规电源计划", device_id)
    else:
        log_event("INFO", "power.resumed", "运维手动恢复常规电源计划", device_id=device_id)
    return {
        "device_id": device_id,
        "previous_state": HoldState.APPLIED,
        "outcome": ResumeOutcome.RESUMED,
        "clock_restored": True,
    }


async def _cancel_arming_if_pending(
    device_id: str,
    hold: dict[str, Any],
    open_at: str,
    real_local: datetime,
) -> None:
    """恢复时刻前的尽力取消：重新布防更早的截止时间。

    仅在布防已生效、恢复时刻未到且设备在线时执行；任一前提不满足则跳过（状态照常清除，
    断电由既有截止时间负责）。墙钟刚写回真实时间轴，截止时间取"真实当前时刻加 1.5 分钟"，
    晚于当前时刻且早于恢复时刻，并避免与同分钟的 0 延时重合。上电目标随常规计划设置
    （恢复时刻后的断电之后，次日 auto_open_time 正常上电）。
    """
    if hold["offset_s"] is None or hold["started_at"] is None:
        return
    if _now_utc() >= hold["started_at"] + timedelta(seconds=hold["offset_s"]):
        return  # 恢复时刻已过，断电时刻已到达。
    if not manager.is_online(device_id):
        return
    await _arm_mcu(device_id, (real_local + timedelta(seconds=90)).strftime("%H:%M"), open_at)


def holds(session: Session) -> list[HoldStatus]:
    """看板数据：全部 hold 中的设备及其两项恢复条件（恢复时刻已过或喷头空闲）。"""
    result: list[HoldStatus] = []
    for record in devices_service.list_devices(session):
        if record["retired"]:
            continue
        device_id = str(record["device_id"])
        hold = devices_crud.get_hold(session, device_id)
        if hold is None:
            continue
        result.append(_hold_view(session, device_id, hold))
    return result


def _hold_view(session: Session, device_id: str, hold: dict[str, Any]) -> HoldStatus:
    idle = not doors_service.open_sessions(session, device_id)
    resume_at = ""
    past_close = False
    if hold["offset_s"] is not None:
        state = HoldState.APPLIED
        if hold["started_at"] is not None:
            moment = hold["started_at"] + timedelta(seconds=hold["offset_s"])
            resume_at = format_rfc3339(moment)
            # 恢复时刻已过属于恢复条件之一（另一项为喷头空闲）。
            past_close = _now_utc() >= moment
    elif hold["arming_deadline"] is not None:
        state = HoldState.ARMING
    else:
        state = HoldState.PENDING
    assignments = hold["assignments"] or []
    pending: list[DoorAssignment] = [
        {"door_no": int(item["door_no"]), "cert_no": str(item["cert_no"])}
        for item in assignments
        if not item.get("done") and not item.get("failed") and not item.get("cancelled")
    ]
    return {
        "device_id": device_id,
        "state": state,
        "hold_source": str(hold["source"].value) if hold["source"] else "",
        "hold_started_at": format_rfc3339(hold["started_at"]) if hold["started_at"] else "",
        "hold_offset_s": hold["offset_s"],
        "resume_at": resume_at,
        "arming_deadline": format_rfc3339(hold["arming_deadline"]) if hold["arming_deadline"] else "",
        "total": len(assignments),
        "reassigned_count": sum(1 for item in assignments if item.get("done")),
        "pending": pending,
        "past_close": past_close,
        "idle": idle,
    }


async def resume_serialized(device_id: str, *, origin: HoldSource) -> ResumeResult:
    """手动恢复的串行入口：与分配、续期、对账共用每设备执行器。

    恢复操作会写入墙钟；分配进行中时写钟会清空刚建立的会话，因此必须排在同一队列，
    且由 [resume] 在锁内再次检查进行中的操作。
    """

    async def job(_context: device_automation.JobContext) -> ResumeResult:
        return await resume(device_id, origin=origin)

    try:
        result = await device_automation.run(
            device_id,
            f"power.resume:{origin.value}",
            job,
            timeout_s=RECONCILE_TIMEOUT_S,
            origin=CommandOrigin.API,
        )
    except device_automation.QueueFullError as exc:
        raise ApiProblemError(problems.SERVER_OVERLOADED, "设备自动化队列已满，请稍后重试") from exc
    except device_automation.JobTimeoutError as exc:
        raise ApiProblemError(problems.DEVICE_TIMEOUT, "设备自动化排队超时，请稍后重试") from exc
    return cast(ResumeResult, result)


# ── 生命周期 ──────────────────────────────────────────────────────────────


def start() -> None:
    global _running
    _running = True
    log_event("INFO", "power.started", "电源计划对账已启动")


async def stop() -> None:
    global _running
    _running = False
    _last_warn_at.clear()
    _install_reboot_at.clear()


__all__ = [
    "HOLD_TRIGGER_MARGIN_MIN",
    "OTA_INSTALL_REBOOT_GRACE_S",
    "RESUME_AFTER_MIDNIGHT_MIN",
    "TICK_INTERVAL_S",
    "holds",
    "note_install_started",
    "on_frame",
    "on_session_settled",
    "request_hold",
    "resume",
    "resume_serialized",
    "start",
    "stop",
    "tick_once",
]
