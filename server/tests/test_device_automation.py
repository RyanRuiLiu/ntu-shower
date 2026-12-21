"""设备自动化串行执行器：顺序、合并、跨设备并行、过载与异常隔离。"""

import asyncio

import pytest

from app.core import device_automation
from app.core.logging import command_origin_var, current_command_origin, trace_id_var

_ORIGIN = "power.reconcile"


def test_missing_command_origin_raises() -> None:
    """未声明来源的执行路径直接失败，不允许以默认值冒充 API 调用。"""
    token = command_origin_var.set("")
    try:
        with pytest.raises(RuntimeError, match="缺少执行上下文来源"):
            current_command_origin()
    finally:
        command_origin_var.reset(token)


def test_job_inherits_submitter_trace_and_restores_context() -> None:
    """手动任务沿用提交方 trace-id 与任务来源；执行上下文与任务记录一致，结束后恢复父上下文。"""

    async def body() -> None:
        observed: list[tuple[str, str, str, str]] = []

        async def job(context: device_automation.JobContext) -> None:
            observed.append((context.trace_id, trace_id_var.get(), context.origin, command_origin_var.get()))

        outer_token = trace_id_var.set("request-trace-1")
        origin_token = command_origin_var.set("api")
        try:
            await device_automation.run("dev-trace", "manual", job, timeout_s=2, origin=_ORIGIN)
            assert trace_id_var.get() == "request-trace-1"
            assert command_origin_var.get() == "api"
        finally:
            trace_id_var.reset(outer_token)
            command_origin_var.reset(origin_token)
        assert observed == [("request-trace-1", "request-trace-1", _ORIGIN, _ORIGIN)]

    asyncio.run(body())


def test_background_job_without_trace_generates_one_and_leaves_parent_empty() -> None:
    """无 HTTP 来源的后台任务生成 32 位十六进制 trace-id 与自身来源，且不污染父上下文。"""

    async def body() -> None:
        observed: list[tuple[str, str, str, str]] = []
        outer_token = trace_id_var.set("")
        origin_token = command_origin_var.set("")

        async def job(context: device_automation.JobContext) -> None:
            observed.append((context.trace_id, trace_id_var.get(), context.origin, command_origin_var.get()))

        try:
            assert device_automation.submit("dev-trace-bg", "background", job, origin=_ORIGIN)
            await asyncio.wait_for(device_automation.join("dev-trace-bg"), timeout=2)
            assert trace_id_var.get() == ""
            assert command_origin_var.get() == ""
        finally:
            trace_id_var.reset(outer_token)
            command_origin_var.reset(origin_token)
        assert len(observed) == 1
        job_trace, active_trace, job_origin, active_origin = observed[0]
        assert job_trace == active_trace
        assert job_origin == active_origin == _ORIGIN
        assert len(job_trace) == 32
        assert set(job_trace) <= set("0123456789abcdef")

    asyncio.run(body())


def test_jobs_on_one_device_run_in_order() -> None:
    async def body() -> None:
        order: list[str] = []
        started = asyncio.Event()
        release = asyncio.Event()

        async def first(_context: device_automation.JobContext) -> None:
            order.append("first-start")
            started.set()
            await release.wait()
            order.append("first-end")

        async def second(_context: device_automation.JobContext) -> None:
            order.append("second")

        assert device_automation.submit("dev-a", "first", first, origin=_ORIGIN)
        assert device_automation.submit("dev-a", "second", second, origin=_ORIGIN)
        await started.wait()
        assert order == ["first-start"]
        release.set()
        await asyncio.wait_for(device_automation.join("dev-a"), timeout=2)
        assert order == ["first-start", "first-end", "second"]

    asyncio.run(body())


def test_a_queued_key_is_not_submitted_twice() -> None:
    async def body() -> None:
        calls: list[str] = []
        release = asyncio.Event()

        async def slow(_context: device_automation.JobContext) -> None:
            await release.wait()
            calls.append("slow")

        async def duplicate(_context: device_automation.JobContext) -> None:
            calls.append("duplicate")

        assert device_automation.submit("dev-b", "same", slow, origin=_ORIGIN)
        assert not device_automation.submit("dev-b", "same", duplicate, origin=_ORIGIN)
        release.set()
        await asyncio.wait_for(device_automation.join("dev-b"), timeout=2)
        assert calls == ["slow"]

    asyncio.run(body())


def test_a_frame_during_execution_queues_one_follow_up() -> None:
    """执行期间到达的同类事件不丢：排一个后续任务，由它在新的现态上重新判断。"""

    async def body() -> None:
        calls: list[str] = []
        started = asyncio.Event()
        release = asyncio.Event()

        async def first(_context: device_automation.JobContext) -> None:
            started.set()
            await release.wait()
            calls.append("first")

        async def second(_context: device_automation.JobContext) -> None:
            calls.append("second")

        assert device_automation.submit("dev-c", "follow", first, origin=_ORIGIN)
        await started.wait()
        assert device_automation.submit("dev-c", "follow", second, origin=_ORIGIN)
        release.set()
        await asyncio.wait_for(device_automation.join("dev-c"), timeout=2)
        assert calls == ["first", "second"]

    asyncio.run(body())


def test_different_devices_run_in_parallel() -> None:
    async def body() -> None:
        started = 0
        both_started = asyncio.Event()
        release = asyncio.Event()

        async def job(_context: device_automation.JobContext) -> None:
            nonlocal started
            started += 1
            if started == 2:
                both_started.set()
            await release.wait()

        assert device_automation.submit("dev-1", "job", job, origin=_ORIGIN)
        assert device_automation.submit("dev-2", "job", job, origin=_ORIGIN)
        await asyncio.wait_for(both_started.wait(), timeout=2)
        release.set()
        await asyncio.gather(
            device_automation.join("dev-1"),
            device_automation.join("dev-2"),
        )

    asyncio.run(body())


def test_a_failing_job_does_not_stop_the_device_worker() -> None:
    async def body() -> None:
        calls: list[str] = []

        async def boom(_context: device_automation.JobContext) -> None:
            msg = "模拟异常"
            raise RuntimeError(msg)

        async def ok(_context: device_automation.JobContext) -> None:
            calls.append("ok")

        assert device_automation.submit("dev-d", "boom", boom, origin=_ORIGIN)
        assert device_automation.submit("dev-d", "ok", ok, origin=_ORIGIN)
        await asyncio.wait_for(device_automation.join("dev-d"), timeout=2)
        assert calls == ["ok"]
        worker = device_automation._workers["dev-d"]
        assert worker.task is not None
        assert not worker.task.done()

    asyncio.run(body())


def test_run_returns_the_job_result_and_times_out_on_a_slow_job() -> None:
    async def body() -> None:
        async def answer(_context: device_automation.JobContext) -> int:
            return 42

        assert await device_automation.run("dev-e", "answer", answer, timeout_s=2, origin=_ORIGIN) == 42

        async def slow(_context: device_automation.JobContext) -> None:
            await asyncio.sleep(10)

        with pytest.raises(device_automation.JobTimeoutError):
            await device_automation.run("dev-e", "slow", slow, timeout_s=0.01, origin=_ORIGIN)

    asyncio.run(body())


def test_submit_and_run_fail_cleanly_when_not_started() -> None:
    async def body() -> None:
        await device_automation.stop()

        async def job(_context: device_automation.JobContext) -> None:
            return None

        assert not device_automation.submit("dev", "job", job, origin=_ORIGIN)
        with pytest.raises(device_automation.QueueFullError):
            await device_automation.run("dev", "job", job, timeout_s=1, origin=_ORIGIN)
        await device_automation.join("dev")  # 没有 worker：直接返回
        device_automation.start()

    asyncio.run(body())


def test_run_coalesces_with_a_queued_job() -> None:
    async def body() -> None:
        release = asyncio.Event()

        async def slow(_context: device_automation.JobContext) -> None:
            await release.wait()

        assert device_automation.submit("dev", "same", slow, origin=_ORIGIN)
        assert await device_automation.run("dev", "same", slow, timeout_s=1, coalesce=True, origin=_ORIGIN) is None
        release.set()
        await asyncio.wait_for(device_automation.join("dev"), timeout=2)

    asyncio.run(body())


def test_run_is_rejected_when_the_queue_is_full() -> None:
    async def body() -> None:
        release = asyncio.Event()

        async def block(_context: device_automation.JobContext) -> None:
            await release.wait()

        for index in range(device_automation.MAX_PENDING_PER_DEVICE):
            assert device_automation.submit("dev", f"job-{index}", block, origin=_ORIGIN)
        with pytest.raises(device_automation.QueueFullError):
            await device_automation.run("dev", "extra", block, timeout_s=1, origin=_ORIGIN)
        release.set()
        await asyncio.wait_for(device_automation.join("dev"), timeout=2)

    asyncio.run(body())


def test_stop_cancels_a_queued_manual_job() -> None:
    async def body() -> None:
        release = asyncio.Event()

        async def block(_context: device_automation.JobContext) -> None:
            await release.wait()

        async def manual(_context: device_automation.JobContext) -> None:
            return None

        assert device_automation.submit("dev", "block", block, origin=_ORIGIN)
        waiting = asyncio.create_task(device_automation.run("dev", "manual", manual, timeout_s=5, origin=_ORIGIN))
        await asyncio.sleep(0)
        await device_automation.stop()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        release.set()

    asyncio.run(body())


def test_a_cancelled_future_is_skipped_by_the_worker() -> None:
    async def body() -> None:
        release = asyncio.Event()

        async def block(_context: device_automation.JobContext) -> None:
            await release.wait()

        assert device_automation.submit("dev", "block", block, origin=_ORIGIN)
        called: list[str] = []

        async def queued(_context: device_automation.JobContext) -> None:
            called.append("queued")

        with pytest.raises(device_automation.JobTimeoutError):
            await device_automation.run("dev", "queued", queued, timeout_s=0.01, origin=_ORIGIN)
        release.set()
        await asyncio.wait_for(device_automation.join("dev"), timeout=2)
        assert called == []

    asyncio.run(body())


def test_a_job_past_its_deadline_is_not_executed() -> None:
    async def body() -> None:
        worker = device_automation._worker("dev")
        assert worker is not None
        loop = asyncio.get_running_loop()
        future: asyncio.Future[None] = loop.create_future()
        called: list[str] = []

        async def late(_context: device_automation.JobContext) -> None:
            called.append("late")

        worker.queued_keys.add("late")
        worker.queue.put_nowait(
            device_automation._Job(
                key="late", factory=late, trace_id="", origin=_ORIGIN, future=future, deadline=loop.time() - 1
            )
        )
        device_automation._ensure_task(worker)
        with pytest.raises(device_automation.JobTimeoutError):
            await future
        assert called == []

    asyncio.run(body())


def test_the_queue_is_bounded() -> None:
    async def body() -> None:
        release = asyncio.Event()

        async def block(_context: device_automation.JobContext) -> None:
            await release.wait()

        accepted = [
            device_automation.submit("dev-f", f"job-{index}", block, origin=_ORIGIN)
            for index in range(device_automation.MAX_PENDING_PER_DEVICE + 1)
        ]
        assert accepted[: device_automation.MAX_PENDING_PER_DEVICE] == [True] * device_automation.MAX_PENDING_PER_DEVICE
        assert accepted[device_automation.MAX_PENDING_PER_DEVICE] is False
        release.set()
        await asyncio.wait_for(device_automation.join("dev-f"), timeout=2)

    asyncio.run(body())


def test_a_new_event_loop_gets_a_new_worker() -> None:
    """worker 与循环绑定：asyncio 队列首次等待时绑定循环，跨循环复用会抛
    RuntimeError。测试每轮 asyncio.run 都是新循环，第二轮起必须重建 worker。"""
    calls: list[str] = []

    async def job(_context: device_automation.JobContext) -> None:
        calls.append("job")

    async def round_one() -> None:
        await device_automation.run("dev-loop", "job", job, timeout_s=2, origin=_ORIGIN)

    async def round_two() -> None:
        await device_automation.run("dev-loop", "job", job, timeout_s=2, origin=_ORIGIN)
        await asyncio.sleep(0)
        worker = device_automation._workers["dev-loop"]
        assert worker.loop is asyncio.get_running_loop()
        assert worker.task is not None
        assert not worker.task.done()
        await device_automation.run("dev-loop", "job", job, timeout_s=2, origin=_ORIGIN)

    asyncio.run(round_one())
    asyncio.run(round_two())
    assert calls == ["job", "job", "job"]


def test_reset_tolerates_task_left_on_closed_loop() -> None:
    """事件循环已关闭时残留任务无法取消，清理不得再抛出 Event loop is closed。"""
    loop = asyncio.new_event_loop()

    async def idle() -> None:
        await asyncio.Event().wait()

    task = loop.create_task(idle())
    loop.run_until_complete(asyncio.sleep(0))
    loop.close()
    worker = device_automation._Worker(device_id="closed-loop", loop=loop)
    worker.task = task
    device_automation._workers["closed-loop"] = worker

    device_automation._reset()

    assert device_automation._workers == {}
