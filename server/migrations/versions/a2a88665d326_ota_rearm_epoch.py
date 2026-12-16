"""OTA 重推世代：为安装确认表增加逐设备、逐发布版本的单调计数。

回退：在应用代码回退到不读取该列的版本后执行
`alembic downgrade acdb092036dd`。downgrade 删除 `rearm_epoch` 列，
各设备已持久化的重推世代随之丢失；旧版本不依赖该列。

Revision ID: a2a88665d326
Revises: acdb092036dd
Create Date: 2026-12-17 07:08:48.977711
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a2a88665d326"
down_revision: str | Sequence[str] | None = "acdb092036dd"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """增加非空世代列；既有确认行从 0 开始。"""
    with op.batch_alter_table("ota_release_installs", schema=None) as batch_op:
        batch_op.add_column(sa.Column("rearm_epoch", sa.Integer(), server_default="0", nullable=False))


def downgrade() -> None:
    """删除世代列；重推计数不可恢复。"""
    with op.batch_alter_table("ota_release_installs", schema=None) as batch_op:
        batch_op.drop_column("rearm_epoch")
