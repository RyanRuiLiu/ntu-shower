"""项目角色改为系统角色语义：内置角色权限从目录动态展开。

Revision ID: c3f4a91b2e70
Revises: 8b1e4c7d2f90
Create Date: 2026-12-19
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

from app.db.base import UtcDateTime
from app.modules.auth.permissions import ALL_PERMISSIONS, get_definition

revision: str = "c3f4a91b2e70"
down_revision: str | Sequence[str] | None = "8b1e4c7d2f90"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """标记系统角色并移除其冗余权限行。"""
    with op.batch_alter_table("project_roles", schema=None) as batch_op:
        batch_op.add_column(sa.Column("is_system", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.execute(sa.text("UPDATE project_roles SET is_system = 1 WHERE name = 'admin'"))
    op.execute(
        sa.text(
            "DELETE FROM project_role_permissions "
            "WHERE role_id IN (SELECT id FROM project_roles WHERE is_system = 1)"
        )
    )


def downgrade() -> None:
    """恢复管理员角色的权限快照并移除系统角色标记。"""
    connection = op.get_bind()
    admin_id = connection.execute(sa.text("SELECT id FROM project_roles WHERE name = 'admin'")).scalar()
    if admin_id is not None:
        now = datetime.now(UTC)
        connection.execute(
            sa.text(
                "DELETE FROM project_role_permissions WHERE role_id = :role_id"
            ),
            {"role_id": admin_id},
        )
        connection.execute(
            sa.text(
                "INSERT INTO project_role_permissions (role_id, resource_type, action, created_at) "
                "VALUES (:role_id, :resource_type, :action, :created_at)"
            ),
            [
                {
                    "role_id": admin_id,
                    "resource_type": get_definition(permission).resource_type,
                    "action": get_definition(permission).action,
                    "created_at": now,
                }
                for permission in ALL_PERMISSIONS
            ],
        )
    with op.batch_alter_table("project_roles", schema=None) as batch_op:
        batch_op.drop_column("is_system")