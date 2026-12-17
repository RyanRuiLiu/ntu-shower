"""删除已下线语音功能的四张表及其索引。

Revision ID: e3b1f5c7a902
Revises: c4d2a8f1e6b9
Create Date: 2026-12-17 23:55:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.base import UtcDateTime

revision: str = "e3b1f5c7a902"
down_revision: str | Sequence[str] | None = "c4d2a8f1e6b9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """按外键依赖顺序删除语音表；索引随表一起删除。"""
    op.drop_table("voice_deliveries")
    op.drop_table("voice_rules")
    op.drop_table("voice_units")
    op.drop_table("voice_assets")


def downgrade() -> None:
    """重建基线中的四张语音表及其索引。"""
    op.create_table(
        "voice_assets",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("asset_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("digit", sa.Integer(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("created_at", UtcDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_voice_assets")),
        sa.UniqueConstraint("asset_id", name=op.f("uq_voice_assets_asset_id")),
    )
    with op.batch_alter_table("voice_assets", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_voice_assets_digit"), ["digit"], unique=False)

    op.create_table(
        "voice_rules",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("devices", sa.JSON(), nullable=False),
        sa.Column("certs", sa.JSON(), nullable=False),
        sa.Column("events", sa.JSON(), nullable=False),
        sa.Column("time_windows", sa.JSON(), nullable=False),
        sa.Column("exempt", sa.JSON(), nullable=False),
        sa.Column("segments", sa.JSON(), nullable=False),
        sa.Column("volume", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("created_at", UtcDateTime(), nullable=False),
        sa.Column("updated_at", UtcDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_voice_rules")),
    )

    op.create_table(
        "voice_deliveries",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("event_key", sa.String(length=128), nullable=False),
        sa.Column("rule_id", sa.Integer(), nullable=False),
        sa.Column("device_id", sa.String(length=64), nullable=True),
        sa.Column("door_no", sa.Integer(), nullable=False),
        sa.Column("cert_no", sa.String(length=32), nullable=False),
        sa.Column("event", sa.String(length=32), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("segment_count", sa.Integer(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("occurred_at", UtcDateTime(), nullable=False),
        sa.Column("dispatched_at", UtcDateTime(), nullable=True),
        sa.Column("done_at", UtcDateTime(), nullable=True),
        sa.Column("downloaded", sa.Boolean(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "pending",
                "ok",
                "failed",
                "timeout",
                "rejected",
                name="voice_delivery_status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("detail", sa.Text(), nullable=False),
        sa.Column("created_at", UtcDateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["rule_id"],
            ["voice_rules.id"],
            name=op.f("fk_voice_deliveries_rule_id_voice_rules"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_voice_deliveries")),
        sa.UniqueConstraint("event_key", name=op.f("uq_voice_deliveries_event_key")),
    )
    with op.batch_alter_table("voice_deliveries", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_voice_deliveries_device_id"), ["device_id"], unique=False)
        batch_op.create_index("ix_voice_deliveries_occurred_at", ["occurred_at"], unique=False)

    op.create_table(
        "voice_units",
        sa.Column("unit", sa.String(length=64), nullable=False),
        sa.Column("asset_id", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["voice_assets.asset_id"],
            name=op.f("fk_voice_units_asset_id_voice_assets"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("unit", name=op.f("pk_voice_units")),
    )
    with op.batch_alter_table("voice_units", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_voice_units_asset_id"), ["asset_id"], unique=False)
