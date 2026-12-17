"""电源计划域：上报事实、今晚延长服务（hold）与钟面校正的统一对账器。

## 行业原型

- **计划与例外**：BACnet Schedule——常规夜由设备上报的平台计划自持（MCU 每晚断电、
  清晨上电），hold 是一条只覆盖当夜的例外；
- **用户语义**：恒温器 Hold Until / Resume Schedule——hold 一次性，恢复自动回计划；
- **状态形状**：devices 影子行（AWS IoT Shadow 同型）——上报事实（reported）与
  hold 状态同 row，不另立表；
- **执行模型**：对账（Kubernetes controller）——每 tick 使实际收敛于期望，每一步
  幂等、崩溃重入安全；
- **钟写**：chrony makestep——所有写入都是绝对钟面的一次性 step（校正写准、hold
  施加写"真实+偏移"），永不增量拨。

## MCU 是钟面闹钟，hold 是一次覆盖整夜的布防

MCU 的 0xA1 布防把"距现在几小时几分钟"换算成**布防那刻钟面的一个 HH:MM 截止**，
此后钟面走到那个时刻即断电（docs/device-poweroff.md：拨过截止立即断电、
回拨等量推迟）。由此两条铁律：

1. **拨钟会缩短钟面距离**。布防写在拨钟前（此刻墙钟=真实轴），拨钟把墙钟推前
   offset_s，布防截止的真实映射随之提前 offset_s——截止目标必须按偏置后钟面计算
   （2026-11-20 事故：六台因截止预补偿少算一个偏移量，在施加+租期集体断电）。
2. **滚动续写与钟面检查冲突**。每次续写的截止可能不晚于已在位的那个，写下去要么
   被忽略、要么把断电拉前。所以 hold 的布防**只有一次**：截止 = 次日
   auto_close_time（覆盖整夜），此后不再下发任何布防。服务端消失，截止照常到点
   ——那正是期望终态，无需另设失效安全窗口。

## 状态机

- **intent**：hold_started_at 落库、offset_s 为空。触发窗外 pending（手动提前点击
  在此等待），close 已过作废，窗内施加。意图不要求设备在线：离线在施加阶段等回连，
  close 前仍未施加由作废守卫清掉并留审计行。
- **applied**：一次整夜覆盖布防（截止 = 次日 auto_close_time）+ 一次拨钟（到恢复
  时刻），started_at 就位为施加时刻。余下只有两件事：提前掉线的可见性（布防可能
  被 MCU 静默丢弃）与恢复时刻的恢复。
- **resumed**：恢复时刻已过且喷头空闲 → 写准（hold 自己的第二步，无条件——不依赖
  time_sync 开关）→ 清 hold 列。整夜覆盖布防的截止（次日 auto_close_time）让设备
  运行到次日自然关闭，日夜节奏随之恢复正常。恢复时刻前的手动 resume 是尽力取消：
  写准后的表盘此刻 + 1.5 分钟断电，随后清状态。
- **intent 取消**：尚未施加的意图没有拨钟、没有要写回的偏置；恢复只清状态、不发
  任何命令（离线也可取消）。布防已写入而拨钟未完成的（`arming_deadline` 非空）
  不在此列——清状态会把整夜覆盖布防留在 MCU 上，等对账补完施加后走已施加路径。

## 为什么偏置期间状态时间仍然正确

墙钟被拨快 offset 后，测量偏差随之变为 −offset + 真实漂移；`to_server(设备读数) =
设备读数 + 测量偏差` 恒等于真实时刻——偏差测量天然吸收偏置，doors 的全部推导
（逐读数平移、交叉校验）不需要任何修改。写钟后的第一帧即收敛：gateway 先用本帧
自带的 `device_clock` + `captured_at` 更新偏差、再派生（见 gateway 的 door.snapshot
分支），不存在漂移窗口。

## 状态先行，审计后置

hold 意图先落库（devices 行），动作随后；审计（job_runs）独立提交，失败绝不回滚
状态——状态迁移被审计的 DB 约束打断，正是本域重写的直接动因。

## 与校正的关系

校正（[_correct_clock]）只在 following_schedule 下进行：hold 期间的偏差是故意的。
互斥是显式的（读 hold 列），不是隐式的域间约定。校正依赖上报的时区与 open/close
（目标钟面与重布判定都按它们换算）；facts 未到的设备既不校正也不 hold——缺省动作
是不动手。
"""

from __future__ import annotations

import time as time_module
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta, timezone
from typing import Any, cast

from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from app.contracts import CommandOutcome, HoldSource, JobOutcome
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

#: 对账间隔（秒）。触发窗（close − 10 分钟起、到 close 止）按 30 秒一轮有约二十次机会。
TICK_INTERVAL_S = 30.0

#: 单台设备一轮对账在共享执行器里的排队 + 执行预算（秒）。一轮最多两条命令
#: （布防 + 拨钟，各 30 秒），留出排队余量；超时只影响本轮，下一轮重试。
RECONCILE_TIMEOUT_S = 120.0

#: 分配命令成功之后等待会话被观察到的时限（秒）。命令 ok 只说明浴室 App 的 UI
#: 流程走完，真正的事实是会话行；超过这个时限仍看不到会话就记为失败，不再重试。
ASSIGN_OBSERVE_TIMEOUT_S = 15.0

#: hold 触发提前量（分钟）：浴室 App 自己的新人分配闸门在 close − 8 分钟，触发线
#: 再提前 2 分钟——布防与拨钟两条命令在这段窗内从容完成。是相对余量（策略），
#: 不是自定时刻。
HOLD_TRIGGER_MARGIN_MIN = 10

#: 恢复时刻 = 午夜后这个余量（分钟）：跳过 App 的一天边界，它的 autoCloseTime 变成
#: 约 24 小时后，整夜不再触发「新人分配闸门」与「关机前放人」。偏移量按施加时刻的
#: 表盘现算；close 在凌晨的晚关门（close 早于上报的 open）恢复时刻改为 close + 此值，
#: 见 [_resume_offset_s]。
RESUME_AFTER_MIDNIGHT_MIN = 10

#: 校正阈值（秒）：设备钟晶振日漂移秒级，累积数日才到 60 秒——避免为小偏差频繁拨钟。
TIME_SYNC_THRESHOLD_S = 60

#: 同设备同事件的 WARNING 限频（秒）：对账每轮重试，失败日志不刷屏。
WARN_THROTTLE_S = 60.0

#: OTA 自安装的重启宽限（秒）：设备上报 ota.progress/installing 后进程重启回连，
#: 实测 6-20 秒。宽限内的掉线是安装重启的预期表现，不是「布防可能未生效」。
#: 安装中状态由 gateway 的 ota.progress 分支写入（[note_install_started]），进程内
#: 持有——重启丢失只影响一窗告警豁免，方向安全。
OTA_INSTALL_REBOOT_GRACE_S = 300.0

#: 同设备同事件的 WARNING 限频标记（循环单调钟）。进程级：重启后的首轮多做一次
#: 幂等留痕（内容相同），注释即承诺。
_last_warn_at: dict[str, float] = {}

#: OTA 自安装进入 installing 的时刻（循环单调钟）：[_watch_armed] 据此豁免宽限内的
#: 掉线。键恒为在册设备 id，集合有限；stop 时清空。
_install_reboot_at: dict[str, float] = {}

_running = False


def _record(outcome: str, message: str, device_id: str, *, level: str = "INFO", **extra: object) -> None:
    """电源计划的一次终局：日志与 job_runs 同一条路（outcome 即事件名后缀）。"""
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
    """同一设备同一件事的 WARNING 限频（60 秒一条）。返回是否真的发了——
    需要与日志同节奏落审计行的调用方据此判定。

    首次判定以「没有记录」为准：单调钟的原点是机器启动，刚启动时读数小于窗口，
    用 0.0 当哨兵会把首轮告警当成「刚刚说过」吞掉。"""
    now = time_module.monotonic()
    last = _last_warn_at.get(f"{device_id}:{key}")
    if last is not None and now - last < WARN_THROTTLE_S:
        return False
    _last_warn_at[f"{device_id}:{key}"] = now
    log_event("WARNING", event, message, device_id=device_id, **extra)
    return True


# ── 原语：全库仅有的两个钟面/布防入口 ──────────────────────────────────────


async def _clock_write(device_id: str, target_wall: str, *, rearm: bool) -> CommandOutcome:
    """墙钟写入的原始结果：供 resume 把失败映射成 HTTP problem。"""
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
    device_clock.forget(device_id)  # 旧偏差描述的是旧钟面：作废，等下一帧重新收敛
    log_event("INFO", "power.step-applied", "设备墙钟已按绝对目标写准", device_id=device_id, target=target_wall)
    return result


async def _step_wall_clock(device_id: str, target_wall: str, *, rearm: bool) -> bool:
    """把设备墙钟一次性写到一个绝对钟面（chrony makestep 语义）。

    [target_wall] 是设备表盘上该显示的时刻（`YYYY-MM-DD HH:MM:SS`）。目标永远由
    服务端轴计算，与设备当前读数无关——重复写结果一致，误差不可能累积。
    [rearm] 由调用方按营业时段判定（见 [_correct_clock]）：设备端写钟后是否按本地
    事实重布 MCU 常规计划。hold 施加传 false（它自己的布防已经就位）。
    """
    result = await _clock_write(device_id, target_wall, rearm=rearm)
    return result.get("status") == outcomes.OK.value


async def _arm_mcu(device_id: str, off_at: str, on_at: str, day_offset: int = 0) -> bool:
    """把一对断电/上电目标（设备表盘 HH:MM）写给 MCU；返回是否成功。

    设备端用自己的钟换算相对延时：断电延时从命令落地起算并加 [day_offset] 个整日
    顺延（整夜覆盖布防传 1——断电目标 = 次日 auto_close_time），上电延时从断电时刻
    起算，目标已过就落到次日（"下一个"）。写入行为与重布语义见 docs/device-poweroff.md。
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
    """当前时刻（UTC，aware）。模块级函数而非散落的 datetime.now：测试注入时间
    的唯一入口（hold 施加/恢复的判定都在它上面）。"""
    return datetime.now(UTC)


def _fact_minute(text: str) -> int:
    """上报事实的时刻（`HH:MM`，close/open 都用）→ 当天分钟数。

    事实在网关入口已按 HH:MM 校验（device.status 分支），此处的非 None 是入口
    校验的推论；assert 只是把这条不变式写在明面上，不是失效保护。"""
    minute = parse_time(text)
    assert minute is not None, f"事实时刻形状损坏（网关入口应已拦截）：{text!r}"
    return minute


def _local_now(device_id: str, zone_offset_minutes: int) -> datetime:
    """设备表盘此刻的当地读数。调用方必须先用 device_clock.has 把门（无偏差记录即
    无从换算）；此处不再判空——门与换算分离，类型上就没有 None 可言。"""
    now_utc = _now_utc() - timedelta(seconds=device_clock.get(device_id))
    return now_utc.astimezone(timezone(timedelta(minutes=zone_offset_minutes)))


def _wall_text(moment_local: datetime) -> str:
    """表盘时刻（[to_local] 产出的 aware datetime）→ 设备墙钟文本。

    to_local 的本地字段就是表盘读数，直接取字段——不要经 format_rfc3339 绕回
    UTC 再格式化，那会把墙钟写成 UTC 字面（差一个时区；演绎阶段真实踩过）。
    """
    return moment_local.strftime("%Y-%m-%d %H:%M:%S")


def _resume_offset_s(local_now: datetime, close_minute: int, open_minute: int) -> int:
    """偏移量（秒）：从表盘此刻到恢复时刻。

    恢复时刻 = 午夜后 [RESUME_AFTER_MIDNIGHT_MIN] 分钟（午夜前后的触发都成立：
    23:49 触发偏移 21 分钟到 00:10；00:05 触发偏移 5 分钟同样到 00:10）。
    close 在凌晨的晚关门（close 早于上报的 open，且已越过午夜+10）改用
    close + [RESUME_AFTER_MIDNIGHT_MIN]：恢复时刻必须落在被跳过的 close 之后，
    午夜+10 在此刻已是过去，按它会拨出近一整天的跳变。
    """
    minute_of_day = local_now.hour * 60 + local_now.minute
    if close_minute < open_minute and close_minute > RESUME_AFTER_MIDNIGHT_MIN:
        return ((close_minute + RESUME_AFTER_MIDNIGHT_MIN - minute_of_day) % (24 * 60)) * 60
    return ((24 * 60 - minute_of_day + RESUME_AFTER_MIDNIGHT_MIN) % (24 * 60)) * 60


def _hold_due(now_local: datetime, close_minute: int) -> bool:
    """触发窗：[close − 触发提前量, close)。close 早于提前量时窗口跨午夜
    （如 close=00:05 → 窗口 23:56–00:05），按模一天处理。"""
    trigger_minute = (close_minute - HOLD_TRIGGER_MARGIN_MIN) % (24 * 60)
    minute_of_day = now_local.hour * 60 + now_local.minute
    if trigger_minute <= close_minute:
        return trigger_minute <= minute_of_day < close_minute
    return minute_of_day >= trigger_minute or minute_of_day < close_minute


def _skipped_close_moment(hold_started_at: datetime, close_minute: int, zone_offset_minutes: int) -> datetime:
    """被跳过的断电时刻（真实当地轴）：hold 建立之后第一次到来的 autoCloseTime。

    意图过期以它为界。day_offset=1 的候选必然晚于建立时刻，因此恒有返回值
    （不必 None 判空）。
    """
    started_local = hold_started_at.astimezone(timezone(timedelta(minutes=zone_offset_minutes)))
    # 当日候选若早于建立时刻（hold 建立当晚 close 已过），次日的同一时刻必然晚于它
    # ——日期严格后移一天。因此循环恒有返回，不需要失效安全分支。
    for day_offset in (0, 1):
        moment = started_local.replace(
            hour=close_minute // 60, minute=close_minute % 60, second=0, microsecond=0
        ) + timedelta(days=day_offset)
        if moment > started_local:
            return moment
    return moment


# ── 对账器 ────────────────────────────────────────────────────────────────


async def tick_once() -> None:
    """对账入口：core/background 每 [TICK_INTERVAL_S] 调一轮。

    每台设备一轮对账是一个完整的「读状态 → 决定 → 下发」任务，提交到共享执行器；
    与调度器的续期、power 的帧驱动重分配、手动分配/结算共用同一条串行边界。
    上一轮尚未结束时本轮直接跳过（coalesce），不堆积重复对账。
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
    """一台设备的对账：使影子行状态收敛于期望。每一步幂等，失败留痕等下一轮。"""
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
    """名单里的学生还在占用，且到了触发窗 → 建立 hold 意图（状态先行）。

    设备在线不是请求阶段的前置条件：意图先落库，施加阶段在设备离线时静默等待
    回连；close 前仍未施加由作废守卫清掉并留审计行。设备离线属于连接域的事实，
    不在这里按每分钟一次的轮询写成"触发窗失败"告警。
    """
    if not device_clock.has(device_id):
        return  # 首次 pong 之前表盘算不出：触发窗无法判定
    local_now = _local_now(device_id, zone)
    if not _hold_due(local_now, _fact_minute(close)):
        return
    students = students_of(config, HOLD_STUDENTS_KEY)
    sessions = await run_with_session(doors_service.open_sessions, device_id)
    occupying = [item for item in sessions if item.cert_no in students]
    if not occupying:
        return  # 没人在用，不必 hold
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
    """施加偏置：一次整夜覆盖布防（截止 = 次日 auto_close_time）+ 一次拨钟（到恢复时刻）。

    顺序硬约束：**布防先于拨钟**——墙钟被拨过旧布防的截止（今晚 23:58）即当场断电
    （docs/device-poweroff.md 的实测记录），必须先把截止推到拨后钟面之外（次日）。
    """
    close, open_at, zone = facts.auto_close_time, facts.auto_open_time, facts.zone_offset_minutes
    students = students_of(config, HOLD_STUDENTS_KEY)
    skipped_close = _skipped_close_moment(hold["started_at"], _fact_minute(close), zone)
    now_real_local = _now_utc().astimezone(timezone(timedelta(minutes=zone)))
    if now_real_local > skipped_close:
        if hold["arming_deadline"] is not None:
            # 布防已在 MCU 上、拨钟没完成就跨过了 close：清状态会把整夜覆盖留在设备上
            # 而失去跟踪，也违背 resume 对 arming 的判定。保留到布防截止——那时这轮
            # 布防要么已断电、要么已被 MCU 丢弃，再清不会留下无人跟踪的今晚延长服务。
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
                _record, "skipped", "布防周期已走完，作废残留的今晚延长服务意图", device_id, level="WARNING"
            )
            return
        # close 已过（离线错过整窗、或意图拖到次日）：作废本轮 hold，不无意义拨钟
        await run_with_session(devices_crud.clear_hold, device_id)
        await run_in_threadpool(_record, "skipped", "关机时刻已过，今晚延长服务意图作废", device_id, level="WARNING")
        return
    if not _hold_due(now_real_local, _fact_minute(close)):
        return  # 触发窗未到：意图保持到窗内再施加（手动提前点击在此等待）

    if not manager.is_online(device_id):
        return  # 离线发不出命令：不发、不落审计行，上线后下一轮自动施加
    if not device_clock.has(device_id):
        _warn_once(device_id, "no-skew", "power.no-skew", "还没有钟偏差记录，暂缓施加")
        return
    if _session_work_pending(device_id):
        # 跳钟会清空喷头；此刻有会话命令在途或排队（含命令已结束、帧尚未派生的
        # 宽限），先让这一轮过去，下一轮再施加。意图保留在影子行上。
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

    # ① 整夜覆盖布防：断电目标 = 次日 auto_close_time（off_day_offset=1 顺延一天），
    # 上电延时随同一布防写入（断电后次日 auto_open_time）。布防写在拨钟前（此刻表盘
    # = 真实轴），拨钟把表盘推过午夜进入次日——布防截止在表盘轴上是次日 23:58，偏置
    # 存续期与写准回退后都不会在今晚触发。恢复时的墙钟写回把表盘拨回真实轴，截止的
    # 真实映射随之固定为真实次日 23:58。
    close_minute = _fact_minute(close)
    close_today_real = now_real_local + timedelta(
        minutes=(close_minute - now_real_local.hour * 60 - now_real_local.minute) % (24 * 60)
    )
    arming_deadline = (close_today_real + timedelta(hours=24)).astimezone(UTC)
    if not await _arm_mcu(device_id, close, open_at, day_offset=1):
        await run_in_threadpool(_record, "hold-failed", "整夜覆盖布防没成功，下一轮重试", device_id, level="WARNING")
        return
    # 布防已在位：先落截止再拨钟。拨钟失败时意图仍是 pending，但这一行让恢复能
    # 分辨「尚未发命令」与「布防已在位」——后者不能只清状态（见 resume）。
    await run_with_session(devices_crud.mark_hold_armed, device_id, arming_deadline)
    # ② 写钟到恢复时刻（绝对钟面；目标与设备当前读数无关，重复写结果一致）
    if not await _step_wall_clock(device_id, _wall_text(local_now + timedelta(seconds=offset_s)), rearm=False):
        await run_in_threadpool(_record, "hold-failed", "墙钟写入没成功，下一轮重试", device_id, level="WARNING")
        return
    # ③ 施加结果落库 + 审计（意图已在状态先行步落库）。started_at 就位为施加时刻：
    # 恢复时刻 = 施加时刻 + 偏移，恢复判定与看板都按这条轴算。布防截止的真实轴时刻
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
    """gateway 通知：该设备的 OTA 自安装进入 installing，随后进程重启掉线是预期。"""
    _install_reboot_at[device_id] = time_module.monotonic()


def _install_reboot_recent(device_id: str) -> bool:
    """该设备是否处于安装重启宽限窗内（[OTA_INSTALL_REBOOT_GRACE_S]）。"""
    moment = _install_reboot_at.get(device_id)
    return moment is not None and time_module.monotonic() - moment < OTA_INSTALL_REBOOT_GRACE_S


async def _watch_armed(device_id: str, hold: dict[str, Any]) -> None:
    """已施加的 hold：提前掉线的可见性。

    布防只有一次，MCU 又可能静默丢弃（docs/device-poweroff.md 的实测记录）——设备在
    布防截止前掉线意味着"延长可能没生效"，这一条必须有人看得见。OTA 自安装的重启
    掉线是预期表现，豁免；掉线本身不触发任何补救（人不在就是断电，方向安全）；
    截止后掉线是断电的正常表现，不告警。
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
    """恢复判定：恢复时刻已过（施加时刻 + 偏移）且设备空闲 → 清 hold 列。

    恢复等**恢复时刻**，不等被跳过的 close——延长的全部意义就是越过 close，close 一过
    就恢复等于没延长（2026-11-20 事故：六台在 23:58 被恢复，午夜前后集体断电）。
    恢复本身由 [resume] 完成：写回真实墙钟（无条件，不依赖 time_sync 开关）后清 hold；
    今晚的断电由整夜覆盖布防的截止承担。
    """
    started_at = hold["started_at"]
    offset_s = hold["offset_s"]
    if started_at is None or offset_s is None:
        return
    if _now_utc() < started_at + timedelta(seconds=offset_s):
        return
    if _session_work_pending(device_id) or _has_recent_attempt(hold):
        return  # 会话命令在途/刚下发：钟跳会清掉它，下一轮再恢复
    if await run_with_session(doors_service.open_sessions, device_id):
        return  # 有人在用：钟跳会清掉会话，等人走再恢复
    if not manager.is_online(device_id):
        return  # 设备已失联（截止到点即断电）：恢复等它回连、空闲后自动进行
    try:
        await resume(device_id, origin=HoldSource.AUTOMATED)
    except ApiProblemError:
        return  # 失败终局已由 resume 记入 job_runs；对账下一轮重试


# ── 校正（following_schedule 下才进行；hold 期间的偏差是故意的）────────────


async def _correct_clock(device_id: str, config: JsonObject, facts: DeviceFacts) -> None:
    """自动校时：偏差超过阈值且无人占用时，把墙钟一次性写准（绝对钟面）。

    目标 = 真实当地钟面（服务端轴 + 上报时区）。营业时段内（open→close）写准后
    重布常规计划（rearm=true）；已过今晚 close 的校正不重布——此刻的重布把断电
    推到次日，延长的服务会被变成 24 小时，断电由既有布防截止承担。
    """
    if not config.get("time_sync_enabled"):
        return
    if not device_clock.has(device_id):
        return  # 还没有偏差记录（首次 pong 之前），无从判
    if _session_work_pending(device_id):
        return  # 会话命令在途：校钟的跳变会清掉它，下一轮再校
    if await run_with_session(doors_service.open_sessions, device_id):
        return  # 有人占用：校钟的跳变会清掉会话，等人走再校
    if not manager.is_online(device_id):
        return  # 夜间断电是常态：离线不发命令、不落审计行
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
    """帧到达：把 hold 施加那一刻被结算清场的名单学生重分配回原喷头（每人一次）。

    同步、立刻返回——帧处理路径不能等命令。真正的分配提交到共享执行器；同类
    任务按设备合并，任务开始执行时才读 hold 与会话现态。重分配标记在
    hold_assignments 的 JSON 里（done/failed），进程重启不丢。
    """
    if not _running:
        return
    device_automation.submit(device_id, "power.reassign", _reassign_factory(device_id))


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
    """结算成功：取消该学号尚未完成的 hold 重分配。

    结算代表用户主动结束（或自动结算判定他已离开），比 hold 施加时的重分配意图
    更新；不取消的话，下一次帧/对账会把他重新分配回来。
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
    """把名单里的人重分配回施加瞬间的原喷头——**每人一次**。

    - 施加后他自己重开了会话（assigned_at ≥ hold_started_at）→ 已成立，标记 done；
    - 施加前的残留会话还在（浴室端尚未清场）→ 等，不标记；
    - 前置拒（门被别人占着、他已有会话）→ 命令根本没下发，等下一帧，不算重试；
    - 命令发出去且 ok → 先记 attempted，观察到会话才 done；超过观察时限仍无会话
      → 标记 failed，不再重试；
    - 用户已显式结算 → cancelled，不再重分配。
    """
    started_at = format_rfc3339(hold["started_at"])
    for index, assignment in enumerate(hold["assignments"]):
        if assignment.get("done") or assignment.get("failed") or assignment.get("cancelled"):
            continue
        door_no = int(assignment["door_no"])
        cert_no = str(assignment["cert_no"])
        password = students.get(cert_no)
        if password is None:
            log_event("INFO", "power.students-changed", "他不在名单里了，不分配", device_id=device_id)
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
            continue  # 施加前的残留会话还没被清场：等
        attempted = assignment.get("attempted_at")
        if attempted:
            attempted_at = parse_rfc3339(str(attempted))
            if attempted_at is not None and (utcnow() - attempted_at).total_seconds() < ASSIGN_OBSERVE_TIMEOUT_S:
                continue  # 命令已下发，等待会话行从帧派生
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
                "还轮不到重分配，等下一帧",
                device_id=device_id,
                door_no=door_no,
                problem=exc.problem.code,
            )
            continue
        if result.get("status") == outcomes.OK.value:
            # 命令 ok 只代表 UI 流程走完；会话行才是事实。先记为"等待确认"，
            # 下一帧/下一轮对账观察到会话后才标记 done（见模块顶部的单写边界）。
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
                "重分配没成功，这次不再替他试",
                device_id,
                level="WARNING",
                door_no=door_no,
                cert_no=cert_no,
                reason_code=str(result.get("reason_code") or "-"),
            )


# ── 端点核心与看板 ────────────────────────────────────────────────────────


def request_hold(session: Session, device_id: str) -> HoldStatus:
    """今晚延长服务（manual hold）：建立意图，对账器在触发窗内施加。

    已在 hold 中时幂等返回现状；主开关关闭时拒绝。不要求设备在线——意图持久，
    离线错过触发窗由对账器的作废守卫处理；触发窗前的点击在对账器里 pending 到窗内。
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
    """今晚延长服务的只读现状（GET /hold）：未建立意图时 404。

    纯读：不建立、不清除、不施加——意图登记走 POST /hold，恢复走 POST /resume；
    形状与派生判据同源（[_hold_view]），与看板的 holds 列表逐字段一致。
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
    """恢复（Resume Schedule）：墙钟写回真实时刻（hold 自己的第二步，无条件执行
    ——不依赖 time_sync 开关：偏置若不写回，表盘永远快一个偏移量，下一晚的恢复
    时刻算术即被破坏），清 hold 列，回到 following_schedule。

    恢复时刻前的手动恢复同时是**尽力取消**：写准后的表盘此刻 + 1.5 分钟断电，让设备
    按操作者意图尽早停机；恢复时刻后的自动恢复不取消——整夜覆盖布防的截止（次日
    auto_close_time）让设备运行到次日自然关闭。写准即偏差纪元作废，表盘回到真实轴，
    布防截止的真实映射随之固定。

    **尚未施加的意图**（hold_offset_s 为空）没有拨钟、没有要写回的偏置：只清状态、
    不发任何命令，设备离线也能取消。布防已写入而拨钟未完成（arming_deadline 非空）
    是唯一例外——清状态会把整夜覆盖布防留在 MCU 上，抛 `hold-arming-pending`，等
    对账补完施加后走已施加路径。

    origin 区分两类调用方：后台对账的自动恢复记入 job_runs（后台任务审计的本体）；
    运维经 API 的手动恢复不冒充后台任务——它在接口调用与命令流水里已各有审计行
    （POST /resume 与由此下发的 clock.set），只留 stdout 日志。

    返回 `ResumeResult` 只覆盖成功族：`resumed` / `cancelled` / `not-holding`。
    失败（离线、超时、事实缺失、正在写入设备、布防已写入但拨钟未完成）一律抛
    problem+json，由 HTTP 状态码与 problem type 表达，不再用 `resumed=false` 混装。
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
                # 触发窗内且设备在线：对账器可能正在施加（命令 await 期间状态仍是
                # pending）。让它跑完这一轮，下一轮再按 applied/arming 的路径恢复。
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
                _record, "resume-failed", "墙钟写回没成功，hold 保持，下一轮重试", device_id, level="WARNING"
            )
        else:
            log_event("WARNING", "power.resume-failed", "墙钟写回没成功，hold 保持，下一轮重试", device_id=device_id)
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
    """恢复时刻前的尽力取消：重布一个更早的截止。

    只在布防已在位、恢复时刻未到、设备在线时尝试；任何前提不满足就跳过（清状态
    照常，断电由既有截止承担）。墙钟刚写回真实轴，截止取"真实此刻 + 1.5 分钟"
    ——比此刻晚、比恢复时刻早，且避免与同分钟的 0 延时重合。上电目标随常规计划
    （恢复时刻后的断电之后，次日 auto_open_time 照常上电）。
    """
    if hold["offset_s"] is None or hold["started_at"] is None:
        return
    if _now_utc() >= hold["started_at"] + timedelta(seconds=hold["offset_s"]):
        return  # 恢复时刻已过：断电本来就到点了
    if not manager.is_online(device_id):
        return
    await _arm_mcu(device_id, (real_local + timedelta(seconds=90)).strftime("%H:%M"), open_at)


def holds(session: Session) -> list[HoldStatus]:
    """看板：全部 hold 中的设备与恢复条件两项（恢复时刻已过 / 喷头空闲）。"""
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
            # 恢复时刻已过 = 恢复条件之一（另一项是喷头空闲）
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

    恢复会写墙钟；分配在途时写钟会清掉刚建立的会话，因此必须排在同一队列里，
    且由 [resume] 在锁内再检查一次在途租约。
    """

    async def job(_context: device_automation.JobContext) -> ResumeResult:
        return await resume(device_id, origin=origin)

    try:
        result = await device_automation.run(
            device_id,
            f"power.resume:{origin.value}",
            job,
            timeout_s=RECONCILE_TIMEOUT_S,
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
