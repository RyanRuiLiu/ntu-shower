"""后台间隔任务的统一生命周期管理。

各模块仅提供一轮任务内容（无参协程），启动、取消与异常记录集中在此处。
此前由四个模块各自实现 `while True + sleep` 循环及 start/stop 与异常日志，
同一机制存在四份实现，修改需同步四处。

遵循主流 asyncio 组织方式：由单一装配点管理全部常驻任务，在 lifespan 中执行 start 与 stop。
事件驱动型任务（如 sessions 的按设备 worker）不在此处：
其不属于间隔循环，在各自入口通过 `session_scope()` 创建会话。

会话边界归任务自身（每任务每轮一个事务），本模块不注入会话。原因：将事件循环
线程创建的 ORM Session 交给线程池不受 ORM 支持，同一会话被两条线程并发使用会导致
SQLite access violation，测试并行时的 worker 崩溃即由此产生。会话必须在创建它的线程中关闭。
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from app.core.logging import exc_info_text, log_event


class Background:
    """间隔任务注册表：`interval()` 登记，`start()` 一次启动全部。"""

    def __init__(self) -> None:
        self._entries: dict[str, tuple[float, Callable[[], Awaitable[None]]]] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}

    def interval(self, name: str, seconds: float, fn: Callable[[], Awaitable[None]]) -> Background:
        """登记每 `seconds` 秒执行一轮的协程 `fn`；会话由该协程自行创建。"""
        self._entries[name] = (seconds, fn)
        return self

    def start(self) -> None:
        for name, (seconds, fn) in self._entries.items():
            if self._tasks.get(name) is None or self._tasks[name].done():
                self._tasks[name] = asyncio.create_task(self._loop(name, seconds, fn))
                log_event("INFO", f"{name}.started", f"后台任务已启动：{name}")

    async def stop(self) -> None:
        for task in self._tasks.values():
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks.values(), return_exceptions=True)
        self._tasks.clear()

    async def _loop(self, name: str, seconds: float, fn: Callable[[], Awaitable[None]]) -> None:
        """统一循环：单轮失败仅记录异常，循环不退出；取消信号正常上抛。"""
        while True:
            try:
                await fn()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - 单轮失败不得终止后台任务
                log_event(
                    "ERROR",
                    f"{name}.failed",
                    "后台任务一轮失败，等下一轮重试",
                    error=exc_info_text() or str(exc),
                )
            await asyncio.sleep(seconds)


__all__: list[str] = ["Background"]
