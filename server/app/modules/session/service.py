"""会话域服务：分配与结算的领域入口（HTTP 与后台任务共用）。

从 routes 下沉的原因：scheduler（自动结算与续期）与 power（重分配）
复用同一套"预检、下发与过载拒绝"流程，领域入口不应位于 HTTP 层，否则
scheduler 与其他模块的 service 会反向导入 routes，导入顺序脆弱且易产生循环。

命令传输（下发、排队、审计与等待）与过载转换（reject_overloaded）位于
devices.actions：该部分属于设备 I/O，不归属于单个业务功能。
"""

import time
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.contracts import CommandOutcome, DoorState
from app.core import actions, outcomes, reason_codes
from app.core.config import settings
from app.core.logging import log_event
from app.core.problems import (
    DOOR_NOT_FOUND,
    DOOR_NOT_FREE,
    DOOR_NOT_RELEASABLE,
    DUPLICATE_SESSION,
    NO_OCCUPIED_DOOR,
    ApiProblemError,
)
from app.db.session import run_with_session
from app.modules.auth.dependencies import require_trusted_online_device
from app.modules.device import commands as device_actions
from app.modules.door import service as doors_service
from app.modules.door.schemas import state_label
from app.modules.session.schemas import AssignRequest, ReleaseRequest, SessionSettled, SettleRequest

#: 结算成功后的跨域订阅者（power 用于取消该学号的 hold 重分配）。
#: 订阅关系由组合根装配；本模块不 import 任何业务模块。
_settled_subscribers: list[Callable[[SessionSettled], None]] = []


def subscribe_settled(callback: Callable[[SessionSettled], None]) -> None:
    if callback not in _settled_subscribers:
        _settled_subscribers.append(callback)


def _notify_settled(event: SessionSettled) -> None:
    for callback in list(_settled_subscribers):
        try:
            callback(event)
        except Exception as exc:  # noqa: BLE001 - 订阅者失败不得回滚已完成的结算
            log_event(
                "ERROR",
                "session.settle-notify-failed",
                "结算通知订阅者失败",
                device_id=event.device_id,
                error=str(exc),
            )


def _state_text(raw_state: str) -> str:
    try:
        return state_label(DoorState(raw_state))
    except ValueError:
        return raw_state


def _require_assignable_door(session: Session, device_id: str, door_no: int) -> None:
    """返回分配前的喷头当前状态预检结果。

    两类失败分别处理：喷头从未上报返回 404（编号不存在），状态不可分配返回 409。
    判据位于 doors 域，本函数仅负责转换为领域异常；喷头编号不硬编码，当前喷头以设备上报为准。
    """
    found = doors_service.can_assign(session, device_id, door_no)
    if found is None:
        raise ApiProblemError(DOOR_NOT_FOUND, f"{door_no} 号喷头从未被上报")
    assignable, raw_state = found
    if not assignable:
        raise ApiProblemError(DOOR_NOT_FREE, f"{door_no} 号喷头当前状态：{_state_text(raw_state)}")


def _reject_duplicate_session(session: Session, device_id: str, cert_no: str) -> None:
    """同一学号已有活跃会话时拒绝分配。"""
    door_no = doors_service.open_session_door(session, device_id, cert_no)
    if door_no is not None:
        raise ApiProblemError(DUPLICATE_SESSION, f"该学号已在 {door_no} 号喷头有进行中的会话")


#: 分配命令结束后继续保留租约的观察宽限（秒）。命令结果与帧派生之间存在窗口：
#: 2026-12-10 23:48 的重复分配中，第二条命令在第一条结束 3 毫秒后下发，首次
#: 分配产生的会话记录在 253 毫秒后才写入数据库。租约必须覆盖该窗口，否则第二个调用方
#: 会读取到"没有会话"的旧状态。
ASSIGN_OBSERVE_GRACE_S = 3.0

#: (设备, 资源类型, 资源值) → 租约到期时刻（time.monotonic()）。
#: 资源类型为 door（喷头正在被分配）与 cert（学号已有分配在执行）。
_pending_assigns: dict[tuple[str, str, str], float] = {}


def _pending_keys(device_id: str, door_no: int, cert_no: str) -> tuple[tuple[str, str, str], ...]:
    return ((device_id, "door", str(door_no)), (device_id, "cert", cert_no))


def _prune_pending(now: float | None = None) -> None:
    moment = time.monotonic() if now is None else now
    for key, expires_at in list(_pending_assigns.items()):
        if expires_at <= moment:
            _pending_assigns.pop(key, None)


def _reject_pending_assign(device_id: str, door_no: int, cert_no: str) -> None:
    """进行中分配租约检查：覆盖命令已下发、会话记录尚未派生的窗口。"""
    _prune_pending()
    if (device_id, "door", str(door_no)) in _pending_assigns:
        raise ApiProblemError(DOOR_NOT_FREE, f"{door_no} 号喷头正在分配中")
    if (device_id, "cert", cert_no) in _pending_assigns:
        raise ApiProblemError(DUPLICATE_SESSION, "该学号已有分配正在执行")


def _claim_assign(
    device_id: str,
    door_no: int,
    cert_no: str,
    timeout_s: float,
) -> tuple[tuple[str, str, str], ...]:
    """登记进行中分配租约；到期时刻覆盖整条命令的预算。"""
    expires_at = time.monotonic() + timeout_s + ASSIGN_OBSERVE_GRACE_S
    keys = _pending_keys(device_id, door_no, cert_no)
    for key in keys:
        _pending_assigns[key] = expires_at
    return keys


def _release_assign(keys: tuple[tuple[str, str, str], ...], *, completed: bool) -> None:
    """命令正常收尾后只保留观察宽限；被取消时保留完整租约（设备端可能仍在执行）。"""
    if not completed:
        return
    expires_at = time.monotonic() + ASSIGN_OBSERVE_GRACE_S
    for key in keys:
        _pending_assigns[key] = expires_at


def has_inflight_assign(device_id: str) -> bool:
    """判断该设备是否存在进行中的分配（含刚结束、等待帧派生的观察宽限）。

    power 的 hold 施加、恢复与自动校时会清空喷头，进行中的分配必须先行避让，否则
    刚分配的会话会被时钟跳变清空且不在 hold 的重分配名单中。
    """
    _prune_pending()
    return any(key[0] == device_id for key in _pending_assigns)


def _precheck_assign(session: Session, device_id: str, door_no: int, cert_no: str) -> None:
    require_trusted_online_device(device_id, session)
    _require_assignable_door(session, device_id, door_no)
    _reject_duplicate_session(session, device_id, cert_no)


def _precheck_settle(session: Session, device_id: str, cert_no: str) -> None:
    require_trusted_online_device(device_id, session)
    if not doors_service.is_occupied(session, device_id, cert_no):
        raise ApiProblemError(NO_OCCUPIED_DOOR, "该学号没有正在使用的喷头")


async def perform_assign(
    device_id: str,
    req: AssignRequest,
    *,
    timeout_s: float | None = None,
) -> CommandOutcome:
    """分配喷头的领域逻辑，所有调用方共用。

    在预检查与命令之间登记在途租约：命令结果先于帧派生到达时，第二个调用方
    看到的是「分配正在执行」，而不是「喷头空闲、学号无会话」的旧现态。
    数据库预检在线程池的短会话内完成，不持有跨 await 的会话（ADR-0029）。
    """
    await run_with_session(_precheck_assign, device_id, req.door_no, req.cert_no)
    _reject_pending_assign(device_id, req.door_no, req.cert_no)
    budget = settings.assign_timeout_s if timeout_s is None else timeout_s
    claimed = _claim_assign(device_id, req.door_no, req.cert_no, budget)
    completed = False
    try:
        result = await device_actions.send_command_and_wait(
            device_id,
            actions.SESSION_ASSIGN,
            {"door_no": req.door_no, "cert_no": req.cert_no, "password": req.password},
            timeout_s=budget,
        )
        completed = True
        return device_actions.reject_overloaded(result)
    finally:
        _release_assign(claimed, completed=completed)


async def perform_settle(
    device_id: str,
    req: SettleRequest,
    *,
    timeout_s: float | None = None,
) -> CommandOutcome:
    """结算的领域逻辑。"""
    await run_with_session(_precheck_settle, device_id, req.cert_no)
    budget = settings.settle_timeout_s if timeout_s is None else timeout_s
    result = await device_actions.send_command_and_wait(
        device_id,
        actions.SESSION_SETTLE,
        {"cert_no": req.cert_no, "password": req.password},
        timeout_s=budget,
    )
    outcome = device_actions.reject_overloaded(result)
    if outcome.get("status") == outcomes.OK.value:
        # 订阅者（power 取消 hold 重分配）写数据库：放线程池执行，不占事件循环
        await run_in_threadpool(_notify_settled, SessionSettled(device_id=device_id, cert_no=req.cert_no))
    return outcome


def release_timeout_message(door_no: int) -> str:
    """释放命令超时时的提示：设备端可能已写入提前的关阀时间且不会恢复。"""
    return (
        f"{door_no} 号喷头未在时限内确认释放结果；若命令已到达设备，"
        "提前写入的关阀时间可能已保留，设备恢复后可能继续自动结算"
    )


@dataclass(frozen=True)
class _ReleaseTarget:
    cert_no: str
    params: dict[str, object]


def _precheck_release(session: Session, device_id: str, door_no: int) -> _ReleaseTarget:
    """释放前固化服务端现态快照；仅 paused 与 waiting(bathTime=0) 允许。"""
    require_trusted_online_device(device_id, session)
    live = doors_service.door_live(session, device_id, door_no)
    if live is None:
        raise ApiProblemError(DOOR_NOT_FOUND, f"{door_no} 号喷头从未被上报")
    state = live["state"]
    if state is DoorState.WAITING:
        if live["bath_time_s"] != 0:
            raise ApiProblemError(DOOR_NOT_RELEASABLE, f"{door_no} 号喷头的等待态数据不一致")
    elif state is DoorState.PAUSED:
        if live["bath_time_s"] <= 0:
            raise ApiProblemError(DOOR_NOT_RELEASABLE, f"{door_no} 号喷头的暂停态数据不一致")
    else:
        raise ApiProblemError(DOOR_NOT_RELEASABLE, f"{door_no} 号喷头当前状态：{state_label(state)}")
    if live["status_raw"] != 0 or live["card_no"] != 0:
        raise ApiProblemError(DOOR_NOT_RELEASABLE, f"{door_no} 号喷头不是无卡正常状态")
    cert_no = live["cert_no"]
    acc_no = live["acc_no"]
    if not cert_no or not acc_no:
        raise ApiProblemError(DOOR_NOT_RELEASABLE, f"{door_no} 号喷头缺少占用者信息")
    return _ReleaseTarget(
        cert_no=cert_no,
        params={
            "door_no": door_no,
            "expected_state": state.value,
            "expected_cert_no": cert_no,
            "expected_acc_no": acc_no,
            "expected_bath_time_s": live["bath_time_s"],
            "expected_status_raw": live["status_raw"],
        },
    )


async def perform_release(
    device_id: str,
    req: ReleaseRequest,
    *,
    timeout_s: float | None = None,
) -> CommandOutcome:
    """释放喷头的领域逻辑：成功判定与结算一致，不等待后续帧。"""
    target = await run_with_session(_precheck_release, device_id, req.door_no)
    budget = settings.settle_timeout_s if timeout_s is None else timeout_s
    result = await device_actions.send_command_and_wait(
        device_id,
        actions.SESSION_RELEASE,
        target.params,
        timeout_s=budget,
    )
    outcome = device_actions.reject_overloaded(result)
    if (
        outcome.get("status") == outcomes.TIMEOUT.value
        and outcome.get("reason_code") == reason_codes.DEADLINE_EXCEEDED.code
    ):
        outcome = CommandOutcome(
            status=outcomes.TIMEOUT.value,
            reason_code=reason_codes.SESSION_RELEASE_TIMEOUT.code,
            terminal_message=release_timeout_message(req.door_no),
            data=outcome.get("data"),
        )
    if outcome.get("status") == outcomes.OK.value:
        await run_in_threadpool(_notify_settled, SessionSettled(device_id=device_id, cert_no=target.cert_no))
    return outcome
