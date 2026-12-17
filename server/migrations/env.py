"""Alembic 运行环境。

连接串由应用配置推导，不写在 alembic.ini 里：迁移打的库和应用连的库必须是同一个来源，
否则会出现「迁移成功但应用读到的是另一个库」。

`render_as_batch=True`：SQLite 除 ADD COLUMN 以外的 ALTER 都要重建整张表。不开 batch 模式，
改列类型、加约束这类迁移会直接失败。
`compare_type=True`：类型变化也纳入比对，否则把 VARCHAR(32) 改成 VARCHAR(64) 不会被发现。
"""

from __future__ import annotations

import os
from logging.config import fileConfig
from pathlib import Path

from alembic import context

from app.db.base import Base, UtcDateTime
from app.db.engine import create_db_engine

# 表模型分散在各域目录：这里逐个导入，metadata 才完整——漏一个模型，
# 自动生成的迁移就会包含一条「删表」。
from app.modules.auth.models import ApiKey, User  # noqa: F401
from app.modules.config.models import AppSettings  # noqa: F401
from app.modules.device.models import (  # noqa: F401
    Device,
    DeviceCredential,
    DeviceLinkEvent,
    DeviceLog,
)
from app.modules.door.models import (  # noqa: F401
    DoorLastUsage,
    DoorSegment,
    DoorSession,
    DoorStateEvent,
)
from app.modules.ota.models import OtaRelease, OtaReleaseInstall  # noqa: F401
from app.persistence.audit import CommandAudit, JobRun  # noqa: F401
from app.persistence.models import ApiCall  # noqa: F401

config = context.config

if config.config_file_name is not None:
    # disable_existing_loggers 默认 True：fileConfig 会把此刻已存在的其他 logger
    # 全部置 disabled——应用 logger（app.core.logging 在导入时创建）被殃及后，
    # 同进程内后续的日志全部静默。应用自己装配日志（configure_logging），
    # alembic 的 ini 只管 alembic 自己的 logger。
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata

# 语音功能下线后，四张表及其数据保留，等待数据处置决定。它们已不属于应用模型，
# 比较迁移时只忽略数据库反射出的这些旧表；其余对象的新增、删除与修改仍须与
# 模型一致。数据处置完成并执行 DROP TABLE 后删除本清单与 include_object 钩子。
RETAINED_VOICE_TABLES = frozenset({"voice_assets", "voice_rules", "voice_units", "voice_deliveries"})


def include_object(object_: object, name: str | None, type_: str, reflected: bool, compare_to: object) -> bool:
    """排除明确保留的语音旧表；表上的索引随表一起忽略。"""
    if reflected and type_ == "table" and name in RETAINED_VOICE_TABLES:
        return False
    if reflected and type_ == "index":
        table = getattr(object_, "table", None)
        if table is not None and table.name in RETAINED_VOICE_TABLES:
            return False
    return True


def render_item(type_: str, obj: object, autogen_context: object) -> str | bool:
    """自定义类型在迁移里的渲染方式。

    Alembic 默认把 `UtcDateTime` 写成 `app.db.base.UtcDateTime()`，却不加对应的 import，
    生成的迁移一执行就 NameError。这里显式补上 import 并给出渲染文本。
    """
    if type_ == "type" and isinstance(obj, UtcDateTime):
        autogen_context.imports.add("from app.db.base import UtcDateTime")  # type: ignore[attr-defined]
        return "UtcDateTime()"
    return False


def database_url() -> str:
    """迁移目标库。显式传入 DATABASE_URL 时优先，供测试与一次性的转换脚本使用。"""
    explicit = os.environ.get("DATABASE_URL")
    if explicit:
        return explicit
    # 延迟导入：环境搭建阶段不需要把整个应用加载一遍
    from app.core.config import settings

    return f"sqlite:///{Path(settings.db_path).as_posix()}"


def run_migrations_offline() -> None:
    context.configure(
        url=database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
        compare_type=True,
        render_item=render_item,
        include_object=include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_db_engine(database_url())
    try:
        with engine.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                render_as_batch=True,
                compare_type=True,
                render_item=render_item,
                include_object=include_object,
            )
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
