"""命令审计记录命令发起来源，区分 API 请求与内部任务。

Revision ID: 4e8a1c6d2f90
Revises: b7d1e4a9c2f6
Create Date: 2026-12-20
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "4e8a1c6d2f90"
down_revision: str | Sequence[str] | None = "b7d1e4a9c2f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """新增可空 origin 列；历史命令没有可信来源事实，保持为空。"""
    with op.batch_alter_table("command_audits") as batch:
        batch.add_column(sa.Column("origin", sa.String(length=64), nullable=True))


def downgrade() -> None:
    """移除命令来源列。"""
    with op.batch_alter_table("command_audits") as batch:
        batch.drop_column("origin")
