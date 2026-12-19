"""项目授权数据：角色、权限、成员与设备范围。

初始角色 `admin` 包含当前全部项目权限；首个管理员主体由部署配置显式登记。

Revision ID: 8b1e4c7d2f90
Revises: 4c9f2b7a1d63
Create Date: 2026-12-19
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

from app.db.base import UtcDateTime
from app.modules.auth.permissions import ALL_PERMISSIONS, get_definition

revision: str = "8b1e4c7d2f90"
down_revision: str | Sequence[str] | None = "4c9f2b7a1d63"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """建立项目授权表并写入默认管理员角色。"""
    op.create_table(
        "project_roles",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("description", sa.String(length=200), nullable=False),
        sa.Column("created_at", UtcDateTime(), nullable=False),
        sa.Column("updated_at", UtcDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_project_roles")),
        sa.UniqueConstraint("name", name=op.f("uq_project_roles_name")),
    )
    op.create_table(
        "project_role_permissions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("role_id", sa.Integer(), nullable=False),
        sa.Column("resource_type", sa.String(length=32), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("created_at", UtcDateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["role_id"],
            ["project_roles.id"],
            name=op.f("fk_project_role_permissions_role_id_project_roles"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_project_role_permissions")),
        sa.UniqueConstraint(
            "role_id",
            "resource_type",
            "action",
            name="uq_project_role_permissions_role_id_resource_type_action",
        ),
    )
    with op.batch_alter_table("project_role_permissions", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_project_role_permissions_role_id"), ["role_id"], unique=False)

    op.create_table(
        "project_members",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "subject_type",
            sa.Enum(
                "user",
                "application",
                name="subject_type",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("subject_id", sa.String(length=128), nullable=False),
        sa.Column("username", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("all_devices", sa.Boolean(), nullable=False),
        sa.Column("created_at", UtcDateTime(), nullable=False),
        sa.Column("updated_at", UtcDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_project_members")),
        sa.UniqueConstraint("subject_type", "subject_id", name="uq_project_members_subject"),
    )
    op.create_table(
        "project_member_roles",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("member_id", sa.Integer(), nullable=False),
        sa.Column("role_id", sa.Integer(), nullable=False),
        sa.Column("created_at", UtcDateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["member_id"],
            ["project_members.id"],
            name=op.f("fk_project_member_roles_member_id_project_members"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["role_id"],
            ["project_roles.id"],
            name=op.f("fk_project_member_roles_role_id_project_roles"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_project_member_roles")),
        sa.UniqueConstraint("member_id", "role_id", name="uq_project_member_roles_member_id_role_id"),
    )
    with op.batch_alter_table("project_member_roles", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_project_member_roles_member_id"), ["member_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_project_member_roles_role_id"), ["role_id"], unique=False)

    op.create_table(
        "project_member_devices",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("member_id", sa.Integer(), nullable=False),
        sa.Column("device_id", sa.String(length=64), nullable=False),
        sa.Column("created_at", UtcDateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["devices.id"],
            name=op.f("fk_project_member_devices_device_id_devices"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["member_id"],
            ["project_members.id"],
            name=op.f("fk_project_member_devices_member_id_project_members"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_project_member_devices")),
        sa.UniqueConstraint("member_id", "device_id", name="uq_project_member_devices_member_id_device_id"),
    )
    with op.batch_alter_table("project_member_devices", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_project_member_devices_device_id"), ["device_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_project_member_devices_member_id"), ["member_id"], unique=False)

    now = datetime.now(UTC)
    op.bulk_insert(
        sa.table(
            "project_roles",
            sa.column("id", sa.Integer),
            sa.column("name", sa.String),
            sa.column("description", sa.String),
            sa.column("created_at", UtcDateTime),
            sa.column("updated_at", UtcDateTime),
        ),
        [
            {
                "id": 1,
                "name": "admin",
                "description": "项目管理员",
                "created_at": now,
                "updated_at": now,
            }
        ],
    )
    op.bulk_insert(
        sa.table(
            "project_role_permissions",
            sa.column("role_id", sa.Integer),
            sa.column("resource_type", sa.String),
            sa.column("action", sa.String),
            sa.column("created_at", UtcDateTime),
        ),
        [
            {
                "role_id": 1,
                "resource_type": get_definition(permission).resource_type,
                "action": get_definition(permission).action,
                "created_at": now,
            }
            for permission in ALL_PERMISSIONS
        ],
    )


def downgrade() -> None:
    """删除项目授权表。"""
    with op.batch_alter_table("project_member_devices", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_project_member_devices_member_id"))
        batch_op.drop_index(batch_op.f("ix_project_member_devices_device_id"))
    op.drop_table("project_member_devices")
    with op.batch_alter_table("project_member_roles", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_project_member_roles_role_id"))
        batch_op.drop_index(batch_op.f("ix_project_member_roles_member_id"))
    op.drop_table("project_member_roles")
    op.drop_table("project_members")
    with op.batch_alter_table("project_role_permissions", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_project_role_permissions_role_id"))
    op.drop_table("project_role_permissions")
    op.drop_table("project_roles")