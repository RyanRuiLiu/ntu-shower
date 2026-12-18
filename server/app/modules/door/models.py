"""喷头领域四张表：当前状态、状态迁移流水、使用会话与出水分段。

四张表都是从设备帧派生的长期历史：帧载荷处理完即弃，库里的派生层是设备陈述的唯一记录。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.contracts import AssignedSource, ObservedSpan, SegmentSource
from app.contracts import DoorState as DoorStateEnum
from app.db.base import Base, CreatedAtMixin, TimestampMixin, UtcDateTime, enum_column


class DoorState(TimestampMixin, Base):
    """每个喷头一行的当前状态，写入采用 UPSERT。

    表名用 `door_states` 而不是 `door_live`：单数、且 `live` 是过程描述，
    状态表要表达的是「当前状态」这件事本身。
    """

    __tablename__ = "door_states"
    __table_args__ = (UniqueConstraint("device_id", "door_no", name="uq_door_states_device_id_door_no"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("devices.id", ondelete="RESTRICT"))
    door_no: Mapped[int] = mapped_column(Integer)
    state: Mapped[DoorStateEnum] = mapped_column(enum_column(DoorStateEnum, "door_state"))
    card_no: Mapped[int] = mapped_column(Integer, default=0)
    cert_no: Mapped[str] = mapped_column(String(32), default="")
    acc_no: Mapped[str] = mapped_column(String(32), default="")
    open_time: Mapped[datetime | None] = mapped_column(UtcDateTime, default=None)
    #: 当前这一段的开阀时刻。等待开阀时为空；**暂停后仍有值**——设备在关阀那一刻清空了
    #: `inTime`，该段开阀时刻改由 `door_segments` 提供。不得用于判断「当前是否正在出水」，
    #: 那是 `state` 的事。
    in_time: Mapped[datetime | None] = mapped_column(UtcDateTime, default=None)
    close_time: Mapped[datetime | None] = mapped_column(UtcDateTime, default=None)
    #: 设备累计的出水秒数。是时长不是时刻；**不单调**——只在关阀时累加、释放时归零。
    bath_time_s: Mapped[int] = mapped_column(Integer, default=0)
    #: 设备上报的原始状态整数，保留用于排障时对照协议。**不得用于判断状态**：新增状态时
    #: 直接判整数会静默走错分支，判定一律用派生出的 `state`。
    status_raw: Mapped[int] = mapped_column(Integer, default=0)
    reported_at: Mapped[datetime] = mapped_column(UtcDateTime)


class DoorStateEvent(CreatedAtMixin, Base):
    """观测到的状态迁移，只追加。

    盲区帧与全貌帧不编造迁移——只有真正看到边沿才写一行。
    """

    __tablename__ = "door_state_events"
    __table_args__ = (
        # 按喷头查询时间线为主要查询路径
        Index(
            "ix_door_state_events_device_id_door_no_occurred_at",
            "device_id",
            "door_no",
            "occurred_at",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("devices.id", ondelete="RESTRICT"))
    door_no: Mapped[int] = mapped_column(Integer)
    from_state: Mapped[DoorStateEnum] = mapped_column(enum_column(DoorStateEnum, "door_state_from"))
    to_state: Mapped[DoorStateEnum] = mapped_column(enum_column(DoorStateEnum, "door_state_to"))
    card_no: Mapped[int] = mapped_column(Integer, default=0)
    cert_no: Mapped[str] = mapped_column(String(32), default="")
    bath_time_s: Mapped[int] = mapped_column(Integer, default=0)
    occurred_at: Mapped[datetime] = mapped_column(UtcDateTime, index=True)


class DoorSession(TimestampMixin, Base):
    """一次占用：用户、喷头与起止时间（服务端轴）。"""

    __tablename__ = "door_sessions"
    __table_args__ = (
        Index(
            "ix_door_sessions_device_id_door_no_assigned_at",
            "device_id",
            "door_no",
            "assigned_at",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("devices.id", ondelete="RESTRICT"))
    door_no: Mapped[int] = mapped_column(Integer)
    card_no: Mapped[int] = mapped_column(Integer, default=0)
    cert_no: Mapped[str] = mapped_column(String(32), default="", index=True)
    #: 分配时刻（服务端轴）。`assigned_source = observed` 时它是**下界**，真实起点更早。
    assigned_at: Mapped[datetime] = mapped_column(UtcDateTime)
    assigned_source: Mapped[AssignedSource] = mapped_column(enum_column(AssignedSource, "assigned_source"))
    #: 观测连续性：仅描述本项目是否完整观测，不描述实际事件；**单向只增不减**：
    #: 断开一次之后，后续连续观测无法补回丢失的时段。
    observed_span: Mapped[ObservedSpan] = mapped_column(
        enum_column(ObservedSpan, "observed_span"), default=ObservedSpan.CONTINUOUS
    )
    #: 各段之和加上进行中时段的当前时长（advance 每帧更新）。与 `device_flow_s` 为两套口径：
    #: **两者不等表示期间存在未写入数据表的时段**（丢帧、离线或设备阻塞）。
    total_flow_s: Mapped[int] = mapped_column(Integer, default=0)
    #: 设备自己累计的出水秒数（暂停时累加、释放时归零，由 MAX 收敛）。
    device_flow_s: Mapped[int] = mapped_column(Integer, default=0)
    #: 段之和与 `device_flow_s` 是否相等，结束时定稿。**有 derived 段时恒为假**——
    #: 该段长度由设备值反推得到，等式必然成立，以其作为自证属于循环论证。
    segments_complete: Mapped[bool] = mapped_column(Boolean, default=False)
    ended_at: Mapped[datetime | None] = mapped_column(UtcDateTime, default=None)
    last_seen_at: Mapped[datetime] = mapped_column(UtcDateTime)


class DoorLastUsage(TimestampMixin, Base):
    """每台设备每个喷头最近一次完整使用（读模型，见 ADR-0029）。

    由段关闭（含推导段）在同一事务内更新；`list_doors` 只读本表，不再扫描
    `door_segments`。`segment_id` 记录来源段，供与段表对账。
    """

    __tablename__ = "door_last_usage"
    __table_args__ = (UniqueConstraint("device_id", "door_no", name="uq_door_last_usage_device_id_door_no"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("devices.id", ondelete="RESTRICT"))
    door_no: Mapped[int] = mapped_column(Integer)
    segment_id: Mapped[int] = mapped_column(Integer)
    cert_no: Mapped[str] = mapped_column(String(32), default="")
    opened_at: Mapped[datetime] = mapped_column(UtcDateTime)
    flow_s: Mapped[int] = mapped_column(Integer, default=0)


class DoorSegment(CreatedAtMixin, Base):
    """会话里的一段连续出水。"""

    __tablename__ = "door_segments"
    __table_args__ = (
        Index(
            "ix_door_segments_device_id_door_no_opened_at",
            "device_id",
            "door_no",
            "opened_at",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("door_sessions.id", ondelete="CASCADE"), index=True)
    #: 反规范化冗余（可经 session_id JOIN door_sessions 得出）：段处理是每帧热路径，
    #: 按设备直查在途段依赖本表的复合索引，省去逐帧 JOIN。会话生命周期内设备与
    #: 喷头不可变（换人 = 关旧会话开新会话），冗余值无漂移风险。
    device_id: Mapped[str] = mapped_column(ForeignKey("devices.id", ondelete="RESTRICT"))
    door_no: Mapped[int] = mapped_column(Integer)
    opened_at: Mapped[datetime] = mapped_column(UtcDateTime)
    closed_at: Mapped[datetime | None] = mapped_column(UtcDateTime, default=None)
    #: 这一段的长度。**同名列在 `DoorSession` 上是另一个量**（那个是各段之和）。
    flow_s: Mapped[int] = mapped_column(Integer, default=0)
    #: 设备写下的两个读数原文。段长取「同一口钟两个读数之差」，没有原文就无法复核、
    #: 也无法事后重算。
    opened_raw: Mapped[str] = mapped_column(String(32), default="")
    closed_raw: Mapped[str] = mapped_column(String(32), default="")
    #: 段长的来源；未关阀时空，关阀那一刻才定稿
    source: Mapped[SegmentSource | None] = mapped_column(enum_column(SegmentSource, "segment_source"), default=None)


__all__: list[str] = ["DoorLastUsage", "DoorSegment", "DoorSession", "DoorState", "DoorStateEvent"]
