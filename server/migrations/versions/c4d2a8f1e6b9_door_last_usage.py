"""喷头上次使用读模型：按设备与喷头保存最近关闭段，并从段表回填。

Revision ID: c4d2a8f1e6b9
Revises: a2a88665d326
Create Date: 2026-12-17 15:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.base import UtcDateTime

revision: str = "c4d2a8f1e6b9"
down_revision: str | Sequence[str] | None = "a2a88665d326"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """建读模型表，并从 door_segments 回填每喷头最近关闭段。"""
    op.create_table(
        "door_last_usage",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("device_id", sa.String(length=64), nullable=False),
        sa.Column("door_no", sa.Integer(), nullable=False),
        sa.Column("segment_id", sa.Integer(), nullable=False),
        sa.Column("cert_no", sa.String(length=32), nullable=False),
        sa.Column("opened_at", UtcDateTime(), nullable=False),
        sa.Column("flow_s", sa.Integer(), nullable=False),
        sa.Column("created_at", UtcDateTime(), nullable=False),
        sa.Column("updated_at", UtcDateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["devices.id"],
            name=op.f("fk_door_last_usage_device_id_devices"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_door_last_usage")),
        sa.UniqueConstraint("device_id", "door_no", name="uq_door_last_usage_device_id_door_no"),
    )
    op.execute(
        """
        INSERT INTO door_last_usage
            (device_id, door_no, segment_id, cert_no, opened_at, flow_s, created_at, updated_at)
        SELECT s.device_id, s.door_no, s.id, COALESCE(ss.cert_no, ''), s.opened_at, s.flow_s,
               strftime('%Y-%m-%d %H:%M:%f', 'now'), strftime('%Y-%m-%d %H:%M:%f', 'now')
        FROM door_segments s
        JOIN door_sessions ss ON ss.id = s.session_id
        WHERE s.closed_at IS NOT NULL
          AND s.id IN (
              SELECT MAX(id) FROM door_segments WHERE closed_at IS NOT NULL GROUP BY device_id, door_no
          )
        """
    )


def downgrade() -> None:
    """删除读模型表；可随时由段表重建。"""
    op.drop_table("door_last_usage")
