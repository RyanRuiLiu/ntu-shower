"""设备命令与配置推送的统一传输通道：排队、下发、审计与 Future 回填。

独立为模块的原因：sessions 的领域入口（分配与结算）、power 的钟面与布防、
devices 的远程操作共用同一"下发并等待结果"路径。传输属于设备 I/O，归属设备域；
此前位于 sessions 导致 devices 的校验逻辑反向依赖 sessions（包级循环），
下沉后依赖方向单一：业务模块 → 本模块。

排队语义：设备端将命令分配至数条互不阻塞的执行通道（core/actions 的执行通道），
服务端按同一划分排队：同一通道内每台设备串行，跨通道并行；限流仅针对过载，
不用于串行，串行由通道锁负责。

时间预算只有一份：等锁与等结果共用同一截止时刻。排队等待属于命令延迟的实际
组成部分，将其排除在超时之外会导致"等待 29 秒锁后仅余 1 秒执行"的命令必然超时
却按完整预算投递。

拒绝语义仅有两档：预检拒绝（能力集不含、通道已满）在命令未下发时即确定结果，
登记后立即收尾；执行期结果（超时、失败、成功）由 [COMMAND_DISPATCH] 统一收尾。
"""

import asyncio
import uuid
from dataclasses import dataclass
from typing import TypedDict

from sqlalchemy.orm import Session

from app.contracts import CommandOutcome, CommandStatus
from app.core import actions, outcomes, protocol, reason_codes
from app.core.config import settings
from app.core.connections import manager
from app.core.logging import current_command_origin, log_event, trace_id_var
from app.core.message_types import CONFIG_UPDATE, DEVICE_COMMAND
from app.core.problems import SERVER_OVERLOADED, ApiProblemError
from app.core.protocol import JsonObject
from app.db.base import utcnow
from app.db.session import run_with_session
from app.modules.device import service as devices_service
from app.persistence import audit as command_audit

DEFAULT_TIMEOUT_S = 30.0


class ConfigPushResult(TypedDict, total=False):
    """配置推送结果；`reason` 仅在下发或设备确认失败时出现。"""

    notified: bool
    applied: bool
    reason: str


def _with_message(outcome: CommandOutcome) -> CommandOutcome:
    """设备未提供中文说明时使用登记表补齐，确保 terminal_message 可直接显示。

    仅在为空时补齐：设备端提供的具体说明比登记表的通用说明更具参考价值。
    """
    if outcome["terminal_message"] or not outcome["reason_code"]:
        return outcome
    return CommandOutcome(
        status=outcome["status"],
        reason_code=outcome["reason_code"],
        terminal_message=reason_codes.describe(outcome["reason_code"]),
        data=outcome["data"],
    )


def reject_overloaded(outcome: CommandOutcome) -> CommandOutcome:
    """通道队列已满时将拒绝结果转换为领域异常（调用方 HTTP 层转换为 409）。

    该状态不同于"设备忙"：同通道的先后命令会排队执行，仅在队列已满时拒绝。前者表示设备正忙、
    稍后可重试；后者表示积压过多、需稍后再试。判定逻辑仅在此处实现，修改语义时
    所有"下发并等待结果"的调用方需同步调整。
    """
    if outcome.get("status") == outcomes.REJECTED.value:
        raise ApiProblemError(SERVER_OVERLOADED, f"原因码：{outcome.get('reason_code')}")
    return outcome


@dataclass
class PendingResult:
    """挂起中的跨线程可回填 Future（resolve 可能来自其他线程或事件循环）。"""

    loop: asyncio.AbstractEventLoop
    future: asyncio.Future[JsonObject]

    def resolve(self, value: JsonObject) -> bool:
        if self.future.done():
            return False
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is self.loop:
            self.future.set_result(value)
        else:
            self.loop.call_soon_threadsafe(_set, self.future, value)
        return True


def _set(future: asyncio.Future[JsonObject], value: JsonObject) -> None:
    if not future.done():
        future.set_result(value)


# command_id → 挂起中的命令结果
_pending: dict[str, PendingResult] = {}

# 通道排队状态。设备端将命令分配至数条互不阻塞的路径（见 core/actions 的执行通道），
# 服务端按同一划分排队：同一通道内每台设备串行，跨通道并行。
#: (device_id, channel) → 正在等这条通道的命令数（含正在执行的那条）。
_channel_waiting: dict[tuple[str, str], int] = {}

#: (device_id, channel) → 串行锁。同通道的命令在这里排队。
_channel_locks: dict[tuple[str, str], asyncio.Lock] = {}

#: 同通道允许排队的命令数上限。队列无限增长时，后续命令必然超过客户端超时，
#: 应立即告知调用方过载，使其稍后重试。
#:
#: 取值依据：喷头最多的设备在同一帧状态迁移中可能产生 8 条分配或结算命令；
#: 低于该值会导致正常的批量会话操作被视为过载并拒绝。与设备端
#: SerialCommandQueue.DEFAULT_MAX_PENDING 取值一致。
CHANNEL_QUEUE_MAX = 8

# device_id → 挂起中的配置确认（每台设备同时至多一个待确认推送，后到覆盖先到）
_config_pending: dict[str, tuple[PendingResult, int]] = {}


def is_device_busy(device_id: str, channel: str) -> bool:
    """判断该设备在该通道上是否正在执行命令；仅用于观测与测试，限流通过排队实现。"""
    return _channel_waiting.get((device_id, channel), 0) > 0


def _lock_for(device_id: str, channel: str) -> asyncio.Lock:
    """获取该设备该通道的串行锁，不存在时创建。"""
    key = (device_id, channel)
    lock = _channel_locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _channel_locks[key] = lock
    return lock


def _supported_actions(session: Session, device_id: str) -> list[str]:
    """设备在 link.hello 中声明的能力集合；未声明或设备不存在时为空。"""
    device = devices_service.get_device(session, device_id)
    if device is None:
        return []
    capabilities = device.get("capabilities")
    return capabilities if isinstance(capabilities, list) else []


def _audit_insert(
    session: Session,
    command_id: str,
    device_id: str,
    action: str,
    params: JsonObject,
    trace_id: str,
    origin: str,
) -> None:
    command_audit.insert_command(
        session,
        command_id,
        device_id,
        action,
        utcnow(),
        trace_id=trace_id,
        origin=origin,
        params=params,
    )


def _audit_finish(
    session: Session,
    command_id: str,
    status: str,
    reason_code: str,
    terminal_message: str,
    data: dict[str, object] | None,
) -> None:
    command_audit.finish(
        session,
        command_id,
        CommandStatus(status),
        reason_code,
        terminal_message,
        utcnow(),
        data,
    )


async def _audited_rejection(
    command_id: str,
    device_id: str,
    action: str,
    params: JsonObject,
    outcome: CommandOutcome,
    origin: str,
) -> CommandOutcome:
    """预检拒绝（能力集不含 / 通道排满）：命令未下发、没有可等的结果，登记即收尾。

    登记表补齐规则对预检拒绝同样适用——审计行的 terminal_message 与函数出口
    一致，不为空。
    """
    trace_id = trace_id_var.get()

    def _record(session: Session) -> None:
        _audit_insert(session, command_id, device_id, action, params, trace_id, origin)
        _audit_finish(
            session,
            command_id,
            outcome["status"],
            outcome["reason_code"],
            outcome["terminal_message"],
            None,
        )

    await run_with_session(_record)
    return outcome


async def _audited_timeout(
    command_id: str,
    device_id: str,
    action: str,
    params: JsonObject,
    origin: str,
) -> CommandOutcome:
    """等锁与锁内预算耗尽同归这一路：命令未产生结果，审计记超时。

    等锁超时与"取得锁后预算已尽"是同一种处境（时间预算只有一份，见模块注释），
    审计行也归同一路登记，不各写一遍。terminal_message 按登记表补齐。
    """
    outcome = CommandOutcome(
        status=outcomes.TIMEOUT.value,
        reason_code=reason_codes.DEADLINE_EXCEEDED.code,
        terminal_message="",
        data=None,
    )
    trace_id = trace_id_var.get()

    def _record(session: Session) -> None:
        _audit_insert(session, command_id, device_id, action, params, trace_id, origin)
        _audit_finish(
            session,
            command_id,
            outcome["status"],
            outcome["reason_code"],
            reason_codes.describe(outcome["reason_code"]),
            None,
        )

    await run_with_session(_record)
    return outcome


async def send_command_and_wait(
    device_id: str,
    action: str,
    params: JsonObject,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> CommandOutcome:
    """下发命令并等待结果；出口保证 terminal_message 有中文，可原样显示。"""
    return _with_message(await _send_and_wait(device_id, action, params, timeout_s))


async def _send_and_wait(
    device_id: str,
    action: str,
    params: JsonObject,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> CommandOutcome:
    """下发 device.command 并等待结果或超时。

    同通道内串行排队，后来者等前面那条做完；仅当队列满时拒绝（过载信号）。
    数据库访问在线程池的短会话内完成，不持有跨 await 的会话（ADR-0029）。
    """
    command_id = str(uuid.uuid4())
    origin = current_command_origin()
    supported = await run_with_session(_supported_actions, device_id)
    # 空能力集表示设备未声明：不据此拦截，否则升级服务端会锁死在网设备
    if supported and action not in supported:
        return await _audited_rejection(
            command_id,
            device_id,
            action,
            params,
            CommandOutcome(
                status=outcomes.FAILED.value,
                reason_code=reason_codes.DEVICE_UNSUPPORTED_ACTION.code,
                terminal_message=f"设备不支持该操作：{action}",
                data=None,
            ),
            origin,
        )

    channel = actions.ACTION_CHANNELS[action]
    key = (device_id, channel)
    if _channel_waiting.get(key, 0) >= CHANNEL_QUEUE_MAX:
        log_event(
            "INFO",
            "command.rejected",
            "命令被拒：通道待处理已满",
            command_id=command_id,
            device_id=device_id,
            action=action,
            channel=channel,
        )
        return await _audited_rejection(
            command_id,
            device_id,
            action,
            params,
            CommandOutcome(
                status=outcomes.REJECTED.value,
                reason_code=reason_codes.SERVER_OVERLOADED.code,
                # 用登记表里的措辞，不自己拼：拼出来的会把内部通道名摊给用户
                terminal_message=reason_codes.SERVER_OVERLOADED.message,
                data=None,
            ),
            origin,
        )

    _channel_waiting[key] = _channel_waiting.get(key, 0) + 1
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    try:
        # 等锁计入同一份预算。wait_for 自 3.12 起以 asyncio.timeout 重实现
        # （Python 官方文档 Changed in version 3.12），取消与超时的边界不再忽略取消，
        # 无需手写获取任务管理；取消时锁不会被持有（Lock.acquire 被取消即不入锁）。
        await asyncio.wait_for(_lock_for(device_id, channel).acquire(), timeout=deadline - loop.time())
        try:
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise TimeoutError
            return await _dispatch(command_id, device_id, action, params, remaining, origin)
        finally:
            _lock_for(device_id, channel).release()
    except TimeoutError:
        return await _audited_timeout(command_id, device_id, action, params, origin)
    finally:
        left = _channel_waiting.get(key, 1) - 1
        if left > 0:
            _channel_waiting[key] = left
        else:
            _channel_waiting.pop(key, None)


async def _dispatch(
    command_id: str,
    device_id: str,
    action: str,
    params: JsonObject,
    timeout_s: float,
    origin: str,
) -> CommandOutcome:
    """真正下发并等结果。调用方已持有该通道的锁，同通道不会并发进来。"""
    loop = asyncio.get_running_loop()
    pending = PendingResult(loop, loop.create_future())
    _pending[command_id] = pending
    started_at = loop.time()
    trace_id = trace_id_var.get()
    # 协程被取消时它是最终状态：审计记为 aborted，不留永不收尾的记录
    outcome = CommandOutcome(
        status=outcomes.FAILED.value,
        reason_code=reason_codes.COMMAND_ABORTED.code,
        terminal_message="",
        data=None,
    )

    try:
        envelope = protocol.envelope(
            DEVICE_COMMAND,
            {
                "action": action,
                "params": params,
                # 相对时长而非绝对时刻：设备无 NTP，传绝对时刻会让设备时钟偏差直接
                # 导致所有命令被判过期。设备按"从收到算起"判定，挡住的是在设备侧
                # 队列里等太久的命令。
                "timeout_ms": int(timeout_s * 1000),
            },
            frame_id=command_id,
        )
        await run_with_session(_audit_insert, command_id, device_id, action, params, trace_id, origin)
        if not await manager.send_to(device_id, envelope):
            log_event(
                "WARNING",
                "command.dropped-offline",
                "设备离线，命令未投出",
                command_id=command_id,
                device_id=device_id,
                action=action,
            )
            outcome = CommandOutcome(
                status=outcomes.TIMEOUT.value,
                reason_code=reason_codes.DEVICE_OFFLINE.code,
                terminal_message="设备离线",
                data=None,
            )
            return outcome

        log_event(
            "INFO",
            "command.sent",
            "命令已投出",
            command_id=command_id,
            device_id=device_id,
            action=action,
            timeout_s=timeout_s,
        )
        try:
            result = await asyncio.wait_for(pending.future, timeout=timeout_s)
        except TimeoutError:
            outcome = CommandOutcome(
                status=outcomes.TIMEOUT.value,
                reason_code=reason_codes.DEADLINE_EXCEEDED.code,
                terminal_message="",
                data=None,
            )
        else:
            outcome = CommandOutcome(
                status=str(result.get("status", outcomes.FAILED.value)),
                reason_code=str(result.get("reason_code", "")),
                terminal_message=str(result.get("terminal_message", "")),
                data=result.get("data"),
            )
        return outcome
    finally:
        # 清理覆盖整个 await 周期：登记发生在下发之前，下发本身是 await 点，调用方
        # 在此期间断开会取消整个协程，挂起项只能靠 finally 摘除。
        _pending.pop(command_id, None)
        elapsed_ms = int((loop.time() - started_at) * 1000)
        log_event(
            "INFO",
            "command.finished",
            "命令收尾",
            command_id=command_id,
            device_id=device_id,
            action=action,
            status=str(outcome["status"]),
            reason_code=str(outcome["reason_code"] or "-"),
            elapsed_ms=elapsed_ms,
        )
        # 审计行与函数出口同用登记表补齐规则：失败行 terminal_message 不为空。
        # 补齐在此处做而不是只靠 _with_message，否则纯超时的审计行会留空。
        terminal_message = outcome["terminal_message"] or (
            reason_codes.describe(outcome["reason_code"]) if outcome["reason_code"] else ""
        )
        await run_with_session(
            _audit_finish,
            command_id,
            outcome["status"],
            outcome["reason_code"],
            terminal_message,
            audit_data(action, outcome["data"]),
        )


def audit_data(action: str, data: object) -> dict[str, object] | None:
    """命令结果里进审计的 data：只记不可重现的文本结果。

    device.exec 的输出是不可重现的运维事实，必须记录，体积由设备端固定的
    输出上限（AgentService.DEVICE_EXEC_MAX_OUTPUT_BYTES）约束；
    媒体（截图、拍照的 base64）与 ui.dump 的 XML 属于数据重型且可重取，不落。
    分配与结算的参数由 HTTP 审计的请求体记录，命令审计只记录结果。
    """
    if action != actions.DEVICE_EXEC or not isinstance(data, dict):
        return None
    return data


def resolve(command_id: str, payload: JsonObject) -> bool:
    """网关收到 device.command_result 时回填挂起中的 Future。"""
    pending = _pending.pop(command_id, None)
    if pending is None:
        return False
    return pending.resolve(payload)


async def push_config_update(
    device_id: str,
    revision: int,
    config: JsonObject,
    timeout_s: float | None = None,
) -> ConfigPushResult:
    """向单台设备推送 config.update 并等待 config.ack。"""
    if timeout_s is None:
        timeout_s = settings.config_ack_timeout_s
    loop = asyncio.get_running_loop()
    pending = PendingResult(loop, loop.create_future())
    _config_pending[device_id] = (pending, revision)

    try:
        envelope = protocol.envelope(
            CONFIG_UPDATE,
            {"revision": revision, "config": config},
        )
        if not await manager.send_to(device_id, envelope):
            return ConfigPushResult(notified=False, applied=False, reason="device offline")
        try:
            await asyncio.wait_for(pending.future, timeout=timeout_s)
            return ConfigPushResult(notified=True, applied=True)
        except TimeoutError:
            return ConfigPushResult(notified=True, applied=False, reason="ack timeout")
    finally:
        # 清理覆盖整个 await 周期，理由与 _dispatch 相同；成功路径已由
        # resolve_config_ack 摘除，这里再摘一次是幂等的。
        _config_pending.pop(device_id, None)


def resolve_config_ack(device_id: str, revision: int) -> bool:
    """网关收到 config.update_ack 时回填挂起中的配置推送。

    回执的修订号必须与推送一致：不一致说明设备端守卫拒了旧值或乱序，不回填——
    让调用方走 ack timeout 的失败路径（真实结果以设备侧日志为准）。
    """
    entry = _config_pending.pop(device_id, None)
    if entry is None:
        return False
    pending, expected = entry
    try:
        revision = int(revision)
    except TypeError, ValueError:
        return False
    if revision != expected:
        log_event(
            "WARNING",
            "config.ack-revision-mismatch",
            "设备回执的修订号与推送不一致",
            device_id=device_id,
            expected=expected,
            received=revision,
        )
        return False
    return pending.resolve({"revision": revision})
