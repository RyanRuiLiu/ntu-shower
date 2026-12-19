"""为管理台服务端会话增加 Casdoor 用户组字段。

Revision ID: 7d3e9a1c5b42
Revises: 6596f07bbbf8
Create Date: 2026-12-19 18:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "7d3e9a1c5b42"
down_revision: str | Sequence[str] | None = "6596f07bbbf8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """增加登录时保存的 Casdoor 用户组列表。"""
    with op.batch_alter_table("web_sessions", schema=None) as batch_op:
        batch_op.add_column(sa.Column("groups", sa.JSON(), nullable=False, server_default=sa.text("'[]'")))


def downgrade() -> None:
    """移除 Casdoor 用户组列表。"""
    with op.batch_alter_table("web_sessions", schema=None) as batch_op:
        batch_op.drop_column("groups")
