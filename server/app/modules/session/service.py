"""会话域服务：分配、结算的领域入口（HTTP 与后台任务共用）。

从 routes 下沉的原因：scheduler（自动结算/续期）与 power（重分配）
复用同一套「预检 + 下发 + 过载拒绝」，领域入口不该住在 HTTP 层里——否则
scheduler 与他模块的 service 反向 import routes，导入顺序脆弱且有循环。

命令传输（下发、排队、审计、等待）与过载转换（reject_overloaded）都在
devices.actions：那是设备 I/O，不属于任何单个业务功能。
"""

import time
from collections.abc import Callable

from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.contracts import CommandOutcome
from app.core import actions, outcomes
from app.core.config import settings
from app.core.logging import log_event
from app.core.problems import (
    DOOR_NOT_FOUND,
    DOOR_NOT_FREE,
    DUPLICATE_SESSION,
    NO_OCCUPIED_DOOR,
    ApiProblemError,
)
from app.db.session import run_with_session
from app.modules.auth.dependencies import require_trusted_online_device
from app.modules.device import commands as device_actions
from app.modules.door import service as doors_service
from app.modules.session.schemas import AssignRequest, SessionSettled, SettleRequest

#: 结算成功后的跨域订阅者（power 用它取消该学号的 hold 重分配）。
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


def _require_assignable_door(session: Session, device_id: str, door_no: int) -> None:
    """分配前的喷头现态预检。

    两种失败分开报：喷头从未上报过是 404（编号不存在），状态不可分配是 409。
    判据在 doors 域——那扇门此刻能不能分配是它的事，这里只负责转成领域异常；
    喷头编号不硬编码，存在哪些喷头是设备上报的事实。
    """
    found = doors_service.can_assign(session, device_id, door_no)
    if found is None:
        raise ApiProblemError(DOOR_NOT_FOUND, f"喷头 {door_no} 从未被上报")
    assignable, raw_state = found
    if not assignable:
        raise ApiProblemError(DOOR_NOT_FREE, f"喷头 {door_no} 当前状态：{raw_state}")


def _reject_duplicate_session(session: Session, device_id: str, cert_no: str) -> None:
    """同一学号已有活跃会话则拒绝。"""
    door_no = doors_service.open_session_door(session, device_id, cert_no)
    if door_no is not None:
        raise ApiProblemError(DUPLICATE_SESSION, f"该学号已在喷头 {door_no} 有进行中的会话")


#: 分配命令结束后继续占住租约的观察宽限（秒）。命令结果与帧派生之间有窗口：
#: 2026-12-10 23:48 的重复分配里，第二条命令在第一条结束 3 毫秒后下发，而第一次
#: 分配产生的会话行在 253 毫秒后才落库。租约必须覆盖这个窗口，否则第二个调用方
#: 会看到「没有会话」的旧现态。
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
    """在途分配租约检查：覆盖命令已下发、会话行尚未派生出来的窗口。"""
    _prune_pending()
    if (device_id, "door", str(door_no)) in _pending_assigns:
        raise ApiProblemError(DOOR_NOT_FREE, f"喷头 {door_no} 正在分配中")
    if (device_id, "cert", cert_no) in _pending_assigns:
        raise ApiProblemError(DUPLICATE_SESSION, "该学号已有分配正在执行")


def _claim_assign(
    device_id: str,
    door_no: int,
    cert_no: str,
    timeout_s: float,
) -> tuple[tuple[str, str, str], ...]:
    """登记在途分配租约；到期时刻覆盖整条命令的预算。"""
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
    """该设备是否有分配正在进行（含刚结束、等待帧派生的观察宽限）。

    power 的 hold 施加、恢复与自动校时会清空喷头；在途分配必须先让路，否则
    刚分配的会话会被跳钟清掉且不在 hold 的重分配名单里。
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
