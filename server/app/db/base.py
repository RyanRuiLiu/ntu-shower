"""ORM 基类、全库模型约定与时间戳 Mixin，是数据模型的唯一规定来源。

## 全库模型约定（models 必须遵守，由 tests/test_model_conventions.py 强制校验）

- **主键**：默认采用代理 `id` 主键加 `<实体>_id` 外键，同名、同型、同义；例外为
  `devices` 业务键主键（ADR-0019）与连接表复合主键（身份为两列组合）。
- **外键**：统一指向 `<表>.id`，ondelete 仅允许两种：历史与业务数据使用 RESTRICT
  （除档保留历史），随主键消亡的从属数据使用 CASCADE（凭据）；审计、日志与事实表
  无外键（事实先于档案，设备不在册也须写入记录）。
- **时间列**：统一使用 UtcDateTime（强制 UTC，拒绝 naive）；created_at 为全库事实表
  必备（TimestampMixin / CreatedAtMixin）；updated_at 仅业务当前状态表（UPSERT 行）
  必备（TimestampMixin）；仅追加的流水、事件与凭据表行不可变，无 updated_at。
- **豁免清单**（无 created_at，各有一项注释说明）：`ota_release_installs`
  （applied_at 即创建时刻）、`app_settings`（单行 UPSERT，updated_at 即最新写入）。
- **枚举列**：统一经 enum_column 映射为 VARCHAR 加 CHECK，取值小写。
- **时长列**：统一使用 `*_s` 整数秒。
- **约束命名**：必须使用 NAMING_CONVENTION；Alembic 据此为索引、外键与唯一约束
  命名，不集中定义会导致同名约束在不同机器上名称不同，迁移脚本无法复用。
- **保留期**：声明在模型 docstring、登记在 app/infrastructure/retention.py 的 RETENTIONS、
  由 tests/test_retention.py 校验（声明与实现一致）。
- **多词命名**：Python 侧使用 snake_case；布尔值使用单词形容词；JSON 仅保存设备原始值或
  键值差异（见各模型注释）。
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from sqlalchemy import DateTime, MetaData
from sqlalchemy import Enum as SaEnum
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

#: 写入 naive datetime 时的错误文案；抽取为常量，避免在异常构造处重复长字符串。
NAIVE_DATETIME_MESSAGE = "时间必须带时区：naive datetime 不允许写入"

#: 约束名模板。顺序固定，改动视为迁移（会让已有约束改名）。
NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(table_name)s_%(column_0_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def utcnow() -> datetime:
    """返回带时区的当前时刻。

    使用 Python 侧默认值而非 SQL 的 CURRENT_TIMESTAMP：后者在 SQLite 上生成
    不带时区的字符串，读取后会被视为 naive datetime，跨时区比较时静默偏移。
    """
    return datetime.now(UTC)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class UtcDateTime(TypeDecorator[datetime]):
    """带时区语义的时间列。

    SQLite 没有带时区的时间类型：`DateTime(timezone=True)` 写入时为 aware，读取后却为
    naive 且不报错。此处绑定前统一转换为 UTC 并移除 tzinfo，读取时补回 UTC，
    保证存取两端均返回 UTC 时间，比较与相减具备意义。

    写入 naive datetime 直接抛出异常：应在写入时立即失败，避免无时区时间写入数据库。
    """

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, _dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError(NAIVE_DATETIME_MESSAGE)
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, _dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=UTC)


def enum_column(py_enum: type[StrEnum], name: str) -> SaEnum:
    """将 StrEnum 映射为 VARCHAR 加 CHECK。

    `native_enum=False`：SQLite 没有原生枚举类型，使用 CHECK 约束表达，行为一致且可迁移。
    `values_callable`：默认取成员名（大写），此处需要取值（小写），与协议和 API 对齐。
    """
    return SaEnum(
        py_enum,
        name=name,
        native_enum=False,
        # SQLAlchemy 1.4 起默认不再生成 CHECK，必须显式启用；
        # 未启用时仅为 VARCHAR，枚举约束不会生效。
        create_constraint=True,
        values_callable=lambda members: [member.value for member in members],
        length=32,
    )


class TimestampMixin:
    """业务现态表（UPSERT 行）的时间戳约定列：created_at + updated_at。

    用法：`class Device(TimestampMixin, Base):`——Mixin 列在 DDL 里排在自有列
    之前（SQLAlchemy 的声明顺序），对行为无影响。
    """

    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow, onupdate=utcnow)


class CreatedAtMixin:
    """只追加的流水/事件/凭据表的时间戳约定列：仅 created_at（行不可变）。"""

    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utcnow)


__all__: list[str] = [
    "NAMING_CONVENTION",
    "Base",
    "CreatedAtMixin",
    "TimestampMixin",
    "UtcDateTime",
    "enum_column",
    "utcnow",
]
