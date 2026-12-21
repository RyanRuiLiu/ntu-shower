"""每设备串行的自动化执行器，是会话与电源状态变更的唯一执行边界。

## 设计原因

帧为事件驱动：同一台设备在命令执行期间可能连续上报多条状态帧。此前 power 的帧驱动重分配
对每帧创建一个 asyncio 任务，任务在开始时读取一次 hold 状态；两个任务均基于同一份"分配未完成"的
旧状态各自下发 assign，第二条命令将第一条刚创建的 waiting 会话结算（2026-12-10 23:48 二楼 4 号）。

调度器已有每设备队列，但其仅保护调度器自身任务；power 与手动 HTTP 均在该边界之外。
每台设备只有一套浴室 App 与一个 MCU，所有改变"用户与喷头占用关系"或"设备时钟与布防"的决策
必须按设备串行，这是本模块的唯一职责。

## 语义

- **每设备一个 worker**：任务按提交顺序执行；跨设备并行。
- **后台任务合并**：同一（设备，key）同时仅允许一个排队项。任务开始执行时读取状态；
  执行期间到达的同类事件会排入后续任务，由其在最新状态上重新判断。
- **手动任务不合并**：调用方获取 Future，排队时间计入其提供的 timeout。
- **有界队列**：超过 [MAX_PENDING_PER_DEVICE] 时后台任务丢弃并记录，手动任务抛出
  [QueueFullError]，由 HTTP 层转换为现有过载问题。
- **异常隔离**：单个任务失败仅影响该任务；worker 继续处理后续任务。

## 生命周期

`start()` 在组合根装配；`stop()` 取消 worker（进行中的任务被取消，命令传输层按既有
aborted 语义收尾）。测试通过 `_reset()` 清理进程内状态。

worker 与创建它的事件循环绑定：队列在首次等待时绑定事件循环，跨循环复用会抛出
`RuntimeError`，因此事件循环变化时重新创建。生产环境仅有一个事件循环，该规则仅在测试中生效。
"""

from __future__ import annotations

import asyncio
import inspect
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, cast

from app.core.logging import command_origin_scope, log_event, trace_id_var

#: 每设备最多排队的任务数。正常一轮对账/续期最多覆盖 7 个喷头，16 个待办已
#: 足够；超过它说明积压异常，后台任务丢弃、手动任务按过载拒绝。
MAX_PENDING_PER_DEVICE = 16


class QueueFullError(Exception):
    """该设备的自动化队列已满；调用方应按过载处理，不得继续堆积。"""


class JobTimeoutError(TimeoutError):
    """手动任务在排队阶段或排队加执行的总预算内没有完成。"""


@dataclass(frozen=True)
class JobContext:
    """任务执行上下文。

    `remaining_s` 为手动任务的剩余预算（已扣除排队时间），任务应将其继续传递至
    命令层，保持"等锁与等结果共用同一截止时刻"的既有语义；后台任务为 None。
    `trace_id` 与本次任务下发的命令审计、后台任务记录共用：提交时继承当前
    trace-id，无 HTTP 或上层任务来源时生成新值。
    `origin` 为本次任务的稳定发起来源标识（`api` 或 `模块.任务`），随任务携带
    并在执行期间作为命令审计来源上下文；与动态的 `key` 不同，它不参与任务合并。
    """

    device_id: str
    key: str
    remaining_s: float | None
    trace_id: str
    origin: str


_JobFactory = Callable[[JobContext], Awaitable[Any]]


@dataclass
class _Job:
    key: str
    factory: _JobFactory
    trace_id: str
    origin: str
    future: asyncio.Future[Any] | None = None
    deadline: float | None = None


@dataclass
class _Worker:
    device_id: str
    #: 创建这个 worker 的事件循环。队列与任务都属于该循环，见 [_worker]。
    loop: asyncio.AbstractEventLoop
    queue: asyncio.Queue[_Job] = field(default_factory=asyncio.Queue)
    #: 已排队、尚未开始的 key。任务开始即移除，允许执行期间再排一个后续项。
    queued_keys: set[str] = field(default_factory=set)
    #: 正在执行的任务 key，供需要"已有同类任务执行时跳过"的对账类任务使用。
    running_keys: set[str] = field(default_factory=set)
    task: asyncio.Task[None] | None = None


_workers: dict[str, _Worker] = {}
_running = False


def start() -> None:
    """标记执行器可用；worker 按设备惰性创建。"""
    global _running
    _running = True
    log_event("INFO", "automation.started", "设备自动化执行器已启动")


async def stop() -> None:
    """取消全部 worker。在途任务被取消，命令层的 finally 负责审计收尾。"""
    global _running
    _running = False
    tasks: list[asyncio.Task[None]] = []
    for worker in _workers.values():
        if worker.task is not None:
            worker.task.cancel()
            tasks.append(worker.task)
    for worker in _workers.values():
        while not worker.queue.empty():
            job = worker.queue.get_nowait()
            if job.future is not None and not job.future.done():
                job.future.cancel()
            worker.queue.task_done()
    _workers.clear()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    log_event("INFO", "automation.stopped", "设备自动化执行器已停止")


def _reset() -> None:
    """测试隔离：清空进程内 worker 与运行标记（不等待任务收尾）。

    测试可能在已关闭的事件循环上留下任务：关闭循环上的任务无法取消，跳过取消并关闭未启动
    协程，避免清理阶段再次抛出 `Event loop is closed` 或留下未等待协程警告。
    """
    global _running
    workers = list(_workers.values())
    _workers.clear()
    _running = False
    for worker in workers:
        task = worker.task
        if task is None:
            continue
        if task.done():
            coro = task.get_coro()
            if inspect.iscoroutine(coro):
                coro.close()
            continue
        if not task.get_loop().is_closed():
            task.cancel()


def _job_trace_id() -> str:
    """任务追踪标识：沿用提交方上下文中的 trace-id，无来源时生成新的 32 位十六进制值。"""
    return trace_id_var.get() or uuid.uuid4().hex


def submit(device_id: str, key: str, factory: _JobFactory, *, origin: str) -> bool:
    """提交一个后台任务；同 key 已有排队项时丢弃，返回是否入队。

    合并只针对「排队中」：正在执行的任务不阻止新任务入队，因此执行期间到达的
    状态变化会由后续任务在新的现态上重新判断，不会被丢弃。
    """
    worker = _worker(device_id)
    if worker is None:
        log_event("WARNING", "automation.not-running", "执行器未启动，后台任务丢弃", device_id=device_id, key=key)
        return False
    if key in worker.queued_keys:
        return False
    if worker.queue.qsize() >= MAX_PENDING_PER_DEVICE:
        log_event("WARNING", "automation.queue-full", "设备自动化队列已满，后台任务丢弃", device_id=device_id, key=key)
        return False
    worker.queued_keys.add(key)
    worker.queue.put_nowait(_Job(key=key, factory=factory, trace_id=_job_trace_id(), origin=str(origin)))
    _ensure_task(worker)
    return True


async def run[T](
    device_id: str,
    key: str,
    factory: Callable[[JobContext], Awaitable[T]],
    *,
    timeout_s: float,
    origin: str,
    coalesce: bool = False,
) -> T | None:
    """提交一个手动任务并等待结果；排队与执行共用 `timeout_s`。

    `coalesce=True` 用于对账类任务：已有同 key 的排队或执行中任务时直接返回
    None，让本轮跳过。手动分配/结算不合并，每次都是独立请求。
    """
    worker = _worker(device_id)
    if worker is None:
        msg = "设备自动化执行器未启动"
        raise QueueFullError(msg)
    if coalesce and (key in worker.queued_keys or key in worker.running_keys):
        return None
    if worker.queue.qsize() >= MAX_PENDING_PER_DEVICE:
        msg = f"设备 {device_id} 的自动化队列已满"
        raise QueueFullError(msg)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    future: asyncio.Future[Any] = loop.create_future()
    worker.queued_keys.add(key)
    worker.queue.put_nowait(
        _Job(
            key=key,
            factory=factory,
            trace_id=_job_trace_id(),
            origin=str(origin),
            future=future,
            deadline=deadline,
        )
    )
    _ensure_task(worker)
    try:
        return cast(T, await asyncio.wait_for(future, timeout=max(0.0, deadline - loop.time())))
    except TimeoutError as exc:
        future.cancel()
        msg = f"设备 {device_id} 的自动化任务超时"
        raise JobTimeoutError(msg) from exc


async def join(device_id: str) -> None:
    """等待该设备当前队列中的任务全部收尾（测试与运维观察用）。"""
    worker = _workers.get(device_id)
    if worker is not None:
        await worker.queue.join()


def has_pending(device_id: str, prefix: str) -> bool:
    """判断该设备是否存在 key 以 `prefix` 开头的排队或执行中任务。

    power 的写钟与恢复操作据此避让：队列中仍有会话命令（分配、结算、续期）时，
    时钟跳变会清空命令刚创建的会话。
    """
    worker = _workers.get(device_id)
    if worker is None:
        return False
    return any(key.startswith(prefix) for key in worker.queued_keys | worker.running_keys)


def _worker(device_id: str) -> _Worker | None:
    if not _running:
        return None
    loop = asyncio.get_running_loop()
    worker = _workers.get(device_id)
    if worker is None or worker.loop is not loop:
        # 队列在首次等待时绑定循环，跨循环复用会抛 RuntimeError：换循环即重建。
        worker = _Worker(device_id=device_id, loop=loop)
        _workers[device_id] = worker
    return worker


def _ensure_task(worker: _Worker) -> None:
    if worker.task is None or worker.task.done():
        worker.task = asyncio.get_running_loop().create_task(_worker_loop(worker))


async def _worker_loop(worker: _Worker) -> None:
    loop = asyncio.get_running_loop()
    try:
        while True:
            job = await worker.queue.get()
            worker.queued_keys.discard(job.key)
            if job.future is not None and job.future.cancelled():
                worker.queue.task_done()
                continue
            remaining_s = None if job.deadline is None else job.deadline - loop.time()
            if remaining_s is not None and remaining_s <= 0:
                if job.future is not None and not job.future.done():
                    msg = f"设备 {worker.device_id} 的自动化任务排队超时"
                    job.future.set_exception(JobTimeoutError(msg))
                log_event(
                    "WARNING",
                    "automation.job-timeout",
                    "任务排队超时，未执行",
                    device_id=worker.device_id,
                    key=job.key,
                )
                worker.queue.task_done()
                continue
            worker.running_keys.add(job.key)
            trace_token = trace_id_var.set(job.trace_id)
            try:
                with command_origin_scope(job.origin):
                    result = await job.factory(
                        JobContext(
                            device_id=worker.device_id,
                            key=job.key,
                            remaining_s=remaining_s,
                            trace_id=job.trace_id,
                            origin=job.origin,
                        )
                    )
            except asyncio.CancelledError:
                if job.future is not None and not job.future.done():
                    job.future.cancel()
                raise
            except Exception as exc:  # noqa: BLE001 - 单个任务失败不得终止设备 worker
                log_event(
                    "ERROR",
                    "automation.job-failed",
                    "设备自动化任务失败",
                    device_id=worker.device_id,
                    key=job.key,
                    error=str(exc),
                )
                if job.future is not None and not job.future.done():
                    job.future.set_exception(exc)
            else:
                if job.future is not None and not job.future.done():
                    job.future.set_result(result)
            finally:
                trace_id_var.reset(trace_token)
                worker.running_keys.discard(job.key)
                worker.queue.task_done()
    finally:
        worker.task = None


__all__ = [
    "MAX_PENDING_PER_DEVICE",
    "JobContext",
    "JobTimeoutError",
    "QueueFullError",
    "has_pending",
    "join",
    "run",
    "start",
    "stop",
    "submit",
]
