"""移除服务端会话中的 Casdoor 群组快照。

会话权限改由 Casdoor Roles + Permissions 实时判定，不再保存 OIDC `groups`。

Revision ID: 4c9f2b7a1d63
Revises: 7d3e9a1c5b42
Create Date: 2026-12-19 19:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "4c9f2b7a1d63"
down_revision: str | Sequence[str] | None = "7d3e9a1c5b42"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """删除会话表保存的 Casdoor 用户组列表。"""
    with op.batch_alter_table("web_sessions", schema=None) as batch_op:
        batch_op.drop_column("groups")


def downgrade() -> None:
    """恢复会话表的 Casdoor 用户组列表字段。"""
    with op.batch_alter_table("web_sessions", schema=None) as batch_op:
        batch_op.add_column(sa.Column("groups", sa.JSON(), nullable=False, server_default=sa.text("'[]'")))