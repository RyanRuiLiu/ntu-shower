"""设备自动化串行执行器：顺序、合并、跨设备并行、过载与异常隔离。"""

import asyncio

import pytest

from app.core import device_automation
from app.core.logging import trace_id_var


def test_job_inherits_submitter_trace_and_restores_context() -> None:
    """手动任务沿用提交方 trace-id；执行上下文与任务记录一致，结束后恢复父上下文。"""

    async def body() -> None:
        observed: list[tuple[str, str]] = []

        async def job(context: device_automation.JobContext) -> None:
            observed.append((context.trace_id, trace_id_var.get()))

        outer_token = trace_id_var.set("request-trace-1")
        try:
            await device_automation.run("dev-trace", "manual", job, timeout_s=2)
            assert trace_id_var.get() == "request-trace-1"
        finally:
            trace_id_var.reset(outer_token)
        assert observed == [("request-trace-1", "request-trace-1")]

    asyncio.run(body())


def test_background_job_without_trace_generates_one_and_leaves_parent_empty() -> None:
    """无 HTTP 来源的后台任务生成 32 位十六进制 trace-id，且不污染父上下文。"""

    async def body() -> None:
        observed: list[tuple[str, str]] = []
        outer_token = trace_id_var.set("")

        async def job(context: device_automation.JobContext) -> None:
            observed.append((context.trace_id, trace_id_var.get()))

        try:
            assert device_automation.submit("dev-trace-bg", "background", job)
            await asyncio.wait_for(device_automation.join("dev-trace-bg"), timeout=2)
            assert trace_id_var.get() == ""
        finally:
            trace_id_var.reset(outer_token)
        assert len(observed) == 1
        job_trace, active_trace = observed[0]
        assert job_trace == active_trace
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

        assert device_automation.submit("dev-a", "first", first)
        assert device_automation.submit("dev-a", "second", second)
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

        assert device_automation.submit("dev-b", "same", slow)
        assert not device_automation.submit("dev-b", "same", duplicate)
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

        assert device_automation.submit("dev-c", "follow", first)
        await started.wait()
        assert device_automation.submit("dev-c", "follow", second)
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

        assert device_automation.submit("dev-1", "job", job)
        assert device_automation.submit("dev-2", "job", job)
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

        assert device_automation.submit("dev-d", "boom", boom)
        assert device_automation.submit("dev-d", "ok", ok)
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

        assert await device_automation.run("dev-e", "answer", answer, timeout_s=2) == 42

        async def slow(_context: device_automation.JobContext) -> None:
            await asyncio.sleep(10)

        with pytest.raises(device_automation.JobTimeoutError):
            await device_automation.run("dev-e", "slow", slow, timeout_s=0.01)

    asyncio.run(body())


def test_submit_and_run_fail_cleanly_when_not_started() -> None:
    async def body() -> None:
        await device_automation.stop()

        async def job(_context: device_automation.JobContext) -> None:
            return None

        assert not device_automation.submit("dev", "job", job)
        with pytest.raises(device_automation.QueueFullError):
            await device_automation.run("dev", "job", job, timeout_s=1)
        await device_automation.join("dev")  # 没有 worker：直接返回
        device_automation.start()

    asyncio.run(body())


def test_run_coalesces_with_a_queued_job() -> None:
    async def body() -> None:
        release = asyncio.Event()

        async def slow(_context: device_automation.JobContext) -> None:
            await release.wait()

        assert device_automation.submit("dev", "same", slow)
        assert await device_automation.run("dev", "same", slow, timeout_s=1, coalesce=True) is None
        release.set()
        await asyncio.wait_for(device_automation.join("dev"), timeout=2)

    asyncio.run(body())


def test_run_is_rejected_when_the_queue_is_full() -> None:
    async def body() -> None:
        release = asyncio.Event()

        async def block(_context: device_automation.JobContext) -> None:
            await release.wait()

        for index in range(device_automation.MAX_PENDING_PER_DEVICE):
            assert device_automation.submit("dev", f"job-{index}", block)
        with pytest.raises(device_automation.QueueFullError):
            await device_automation.run("dev", "extra", block, timeout_s=1)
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

        assert device_automation.submit("dev", "block", block)
        waiting = asyncio.create_task(device_automation.run("dev", "manual", manual, timeout_s=5))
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

        assert device_automation.submit("dev", "block", block)
        called: list[str] = []

        async def queued(_context: device_automation.JobContext) -> None:
            called.append("queued")

        with pytest.raises(device_automation.JobTimeoutError):
            await device_automation.run("dev", "queued", queued, timeout_s=0.01)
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
            device_automation._Job(key="late", factory=late, trace_id="", future=future, deadline=loop.time() - 1)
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
            device_automation.submit("dev-f", f"job-{index}", block)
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
        await device_automation.run("dev-loop", "job", job, timeout_s=2)

    async def round_two() -> None:
        await device_automation.run("dev-loop", "job", job, timeout_s=2)
        await asyncio.sleep(0)
        worker = device_automation._workers["dev-loop"]
        assert worker.loop is asyncio.get_running_loop()
        assert worker.task is not None
        assert not worker.task.done()
        await device_automation.run("dev-loop", "job", job, timeout_s=2)

    asyncio.run(round_one())
    asyncio.run(round_two())
    assert calls == ["job", "job", "job"]
