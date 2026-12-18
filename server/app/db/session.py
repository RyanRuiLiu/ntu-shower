"""会话工厂与 FastAPI 依赖。

引擎按 URL 单例缓存：SQLAlchemy 官方模型为"Engine 在进程内仅创建一次并持有连接
池"（docs.sqlalchemy.org/tutorial/engine.html），连接池生命周期必须与引擎一致；按次创建并销毁会使连接池无法生效。
URL 变化（测试换库或配置切换）时更换数据库：归还原引擎，按新 URL 创建新引擎。

`expire_on_commit=False`：提交后对象仍可读取。默认值 True 会使所有属性在提交后过期，
序列化响应时再触发一次 SELECT，重新查询刚写入的数据。
`autoflush=False`：查询不隐式刷新，写入时机由事务边界决定。
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool

from app.db.engine import create_db_engine


class Database:
    """数据库连接的显式生命周期：引擎、会话工厂、释放。

    两条使用路径的生命周期语义不同：
    - **显式持有**（app.state、测试装配）：构造持引擎，宿主结束时 dispose——
      连接池与宿主同寿；
    - **随用随取**（session_scope）：走 [_database_for] 的按 URL 单例，进程内
      复用，不逐次销毁。
    """

    def __init__(self, url: str) -> None:
        self.engine = create_db_engine(url)
        self._session_factory = sessionmaker(
            bind=self.engine,
            expire_on_commit=False,
            autoflush=False,
        )

    def new_session(self) -> Session:
        """新建一个会话，供脚本、迁移与测试使用。

        与 `session()` 的区别：这里返回会话对象，由调用方负责提交与关闭；
        `session()` 是给 FastAPI 依赖用的生成器，请求结束自动关闭。
        """
        return self._session_factory()

    def session(self) -> Iterator[Session]:
        """FastAPI 依赖：每个请求一个会话，请求结束自动关闭。"""
        with self._session_factory() as session:
            yield session

    def dispose(self) -> None:
        self.engine.dispose()


_lock = threading.Lock()
_database: Database | None = None
_database_url: str = ""


def _database_for(url: str) -> Database:
    """按 URL 获取对应的 Database 实例。

    相同 URL 复用同一实例（使连接池生效）；URL 变化（测试换库）时归还原实例并按新 URL 建立。
    加锁仅保护创建过程，会话的使用在锁外进行。"""
    global _database, _database_url
    with _lock:
        if _database is None or _database_url != url:
            if _database is not None:
                _database.dispose()
            _database = Database(url)
            _database_url = url
        return _database


@contextmanager
def session_scope() -> Iterator[Session]:
    """非请求路径（后台任务、asyncio 任务、脚本）的短生命周期会话。

    请求路径用 `Depends(get_db)`，WS 路径从 `app.state.database` 取；这三者
    覆盖全部会话来源，没有别的入口。事务边界与请求对齐：正常退出提交，
    异常时回滚，会话总是关闭。
    """
    from app.core.config import settings

    database = _database_for(settings.effective_database_url)
    with database.new_session() as session:
        yield session
        session.commit()


async def run_with_session[T](fn: Callable[..., T], *args: object, **kwargs: object) -> T:
    """在线程池里执行一个收 `Session` 首参的同步函数。

    异步上下文（网关、调度器、后台任务、HTTP async 路由）访问数据库一律经这里：
    会话在线程内开、线程内关，事件循环不执行同步 SQLAlchemy 调用（ADR-0029）。
    """
    return await run_in_threadpool(_run_with_session, fn, args, kwargs)


def _run_with_session[T](fn: Callable[..., T], args: tuple[object, ...], kwargs: dict[str, object]) -> T:
    with session_scope() as session:
        return fn(session, *args, **kwargs)


__all__: list[str] = ["Database", "run_with_session", "session_scope"]
