"""接口审计记录授权主体身份，后台任务记录 trace_id。

Revision ID: 9f2c4d7e1a80
Revises: c3f4a91b2e70
Create Date: 2026-12-19
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.base import UtcDateTime

revision: str = "9f2c4d7e1a80"
down_revision: str | Sequence[str] | None = "c3f4a91b2e70"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_API_CALLS_ORIGINAL_COLUMNS = (
    "id",
    "requested_at",
    "request_id",
    "trace_id",
    "actor_kind",
    "actor",
    "client_ip",
    "user_agent",
    "method",
    "path",
    "query",
    "request_body",
    "status_code",
    "duration_ms",
    "problem_type",
    "detail",
    "response_body",
    "created_at",
)


def upgrade() -> None:
    """为 api_calls 增加主体身份列，为 job_runs 增加 trace_id；历史行为空。"""
    op.execute(
        sa.text(
            "ALTER TABLE api_calls ADD COLUMN subject_type VARCHAR(32) "
            "CONSTRAINT ck_api_calls_subject_type CHECK (subject_type IN ('user', 'application'))"
        )
    )
    op.execute(sa.text("ALTER TABLE api_calls ADD COLUMN subject_id VARCHAR(128)"))
    op.execute(sa.text("ALTER TABLE api_calls ADD COLUMN username VARCHAR(64)"))
    op.execute(sa.text("ALTER TABLE api_calls ADD COLUMN name VARCHAR(64)"))
    op.execute(sa.text("ALTER TABLE job_runs ADD COLUMN trace_id VARCHAR(64)"))


def downgrade() -> None:
    """移除主体身份列与 job_runs.trace_id；仅回滚结构，历史审计事实不重写。"""
    # SQLite 的 DROP COLUMN 会因 subject_type 的 CHECK 约束引用该列而失败，batch 反射
    # 又会保留该约束；按基线结构重建 api_calls 并复制保留列，保留索引与原约束命名。
    op.rename_table("api_calls", "_api_calls_with_subject_identity")
    op.create_table(
        "api_calls",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("requested_at", UtcDateTime(), nullable=False),
        sa.Column("request_id", sa.String(length=64), nullable=False),
        sa.Column("trace_id", sa.String(length=64), nullable=False),
        sa.Column(
            "actor_kind",
            sa.Enum(
                "device",
                "anonymous",
                "token",
                "session",
                name="actor_kind",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("actor", sa.String(length=64), nullable=False),
        sa.Column("client_ip", sa.String(length=45), nullable=True),
        sa.Column("user_agent", sa.String(length=255), nullable=True),
        sa.Column("method", sa.String(length=8), nullable=False),
        sa.Column("path", sa.String(length=255), nullable=False),
        sa.Column("query", sa.String(length=512), nullable=True),
        sa.Column("request_body", sa.Text(), nullable=True),
        sa.Column("status_code", sa.Integer(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("problem_type", sa.String(length=64), nullable=True),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("response_body", sa.Text(), nullable=True),
        sa.Column("created_at", UtcDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_api_calls")),
    )
    columns = ", ".join(_API_CALLS_ORIGINAL_COLUMNS)
    op.execute(
        sa.text(
            f"INSERT INTO api_calls ({columns}) "
            f"SELECT {columns} FROM _api_calls_with_subject_identity"
        )
    )
    op.drop_table("_api_calls_with_subject_identity")
    op.create_index(op.f("ix_api_calls_requested_at"), "api_calls", ["requested_at"], unique=False)
    op.create_index(op.f("ix_api_calls_trace_id"), "api_calls", ["trace_id"], unique=False)
    with op.batch_alter_table("job_runs") as batch:
        batch.drop_column("trace_id")