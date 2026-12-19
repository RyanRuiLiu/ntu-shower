"""接口审计记录认证方式、凭据摘要与 OAuth 客户端标识；会话绑定登录客户端。

Revision ID: b7d1e4a9c2f6
Revises: 9f2c4d7e1a80
Create Date: 2026-12-19
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.base import UtcDateTime

revision: str = "b7d1e4a9c2f6"
down_revision: str | Sequence[str] | None = "9f2c4d7e1a80"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_AUTH_METHOD = sa.Enum(
    "session",
    "bearer",
    "device_enrollment",
    "authorization_code",
    "logout_token",
    "none",
    name="auth_method",
    native_enum=False,
    create_constraint=True,
    length=32,
)

_AUTH_METHOD_LEGACY = sa.Enum(
    "device",
    "anonymous",
    "token",
    "session",
    name="actor_kind",
    native_enum=False,
    create_constraint=True,
    length=32,
)

_SUBJECT_TYPE = sa.Enum(
    "user",
    "application",
    name="subject_type",
    native_enum=False,
    create_constraint=True,
    length=32,
)


def _create_api_calls_auth_context() -> None:
    op.create_table(
        "api_calls",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("requested_at", UtcDateTime(), nullable=False),
        sa.Column("request_id", sa.String(length=64), nullable=False),
        sa.Column("trace_id", sa.String(length=64), nullable=False),
        sa.Column("auth_method", _AUTH_METHOD, nullable=False),
        sa.Column("credential_hash", sa.String(length=64), nullable=True),
        sa.Column("subject_type", _SUBJECT_TYPE, nullable=True),
        sa.Column("subject_id", sa.String(length=128), nullable=True),
        sa.Column("client_id", sa.String(length=128), nullable=True),
        sa.Column("username", sa.String(length=64), nullable=True),
        sa.Column("name", sa.String(length=64), nullable=True),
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


def _create_api_calls_legacy() -> None:
    op.create_table(
        "api_calls",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("requested_at", UtcDateTime(), nullable=False),
        sa.Column("request_id", sa.String(length=64), nullable=False),
        sa.Column("trace_id", sa.String(length=64), nullable=False),
        sa.Column("actor_kind", _AUTH_METHOD_LEGACY, nullable=False),
        sa.Column("actor", sa.String(length=64), nullable=False),
        sa.Column("subject_type", _SUBJECT_TYPE, nullable=True),
        sa.Column("subject_id", sa.String(length=128), nullable=True),
        sa.Column("username", sa.String(length=64), nullable=True),
        sa.Column("name", sa.String(length=64), nullable=True),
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


def upgrade() -> None:
    """绑定会话客户端并规范 api_calls 认证字段；历史行保留、不从配置反推 client_id。"""
    with op.batch_alter_table("web_sessions") as batch:
        batch.add_column(sa.Column("client_id", sa.String(length=128), nullable=True))
    from app.core.config import settings

    op.get_bind().execute(
        sa.text("UPDATE web_sessions SET client_id = :client_id"),
        {"client_id": settings.oidc_client_id},
    )
    with op.batch_alter_table("web_sessions") as batch:
        batch.alter_column("client_id", existing_type=sa.String(length=128), nullable=False)

    op.rename_table("api_calls", "_api_calls_legacy_actor")
    _create_api_calls_auth_context()
    op.execute(
        sa.text(
            "INSERT INTO api_calls ("
            "id, requested_at, request_id, trace_id, auth_method, credential_hash, "
            "subject_type, subject_id, client_id, username, name, client_ip, user_agent, "
            "method, path, query, request_body, status_code, duration_ms, problem_type, "
            "detail, response_body, created_at"
            ") "
            "SELECT "
            "id, requested_at, request_id, trace_id, "
            "CASE actor_kind "
            "WHEN 'session' THEN 'session' "
            "WHEN 'anonymous' THEN 'none' "
            "WHEN 'device' THEN 'device_enrollment' "
            "WHEN 'token' THEN CASE path "
            "WHEN '/api/v1/devices/enroll' THEN 'device_enrollment' "
            "ELSE 'bearer' END "
            "ELSE 'none' END, "
            "CASE WHEN actor_kind IN ('token', 'device') AND actor <> '' THEN actor ELSE NULL END, "
            "subject_type, subject_id, NULL, "
            "CASE WHEN actor_kind = 'session' AND (username IS NULL OR username = '') AND actor <> '' "
            "THEN actor ELSE username END, "
            "name, client_ip, user_agent, method, path, query, request_body, status_code, "
            "duration_ms, problem_type, detail, response_body, created_at "
            "FROM _api_calls_legacy_actor"
        )
    )
    op.drop_table("_api_calls_legacy_actor")
    op.create_index(op.f("ix_api_calls_requested_at"), "api_calls", ["requested_at"], unique=False)
    op.create_index(op.f("ix_api_calls_trace_id"), "api_calls", ["trace_id"], unique=False)


def downgrade() -> None:
    """恢复 legacy 认证列与 web_sessions 结构；client_id 与 credential_hash 不保留。"""
    op.rename_table("api_calls", "_api_calls_auth_context")
    _create_api_calls_legacy()
    op.execute(
        sa.text(
            "INSERT INTO api_calls ("
            "id, requested_at, request_id, trace_id, actor_kind, actor, subject_type, subject_id, "
            "username, name, client_ip, user_agent, method, path, query, request_body, status_code, "
            "duration_ms, problem_type, detail, response_body, created_at"
            ") "
            "SELECT "
            "id, requested_at, request_id, trace_id, "
            "CASE auth_method "
            "WHEN 'session' THEN 'session' "
            "WHEN 'bearer' THEN 'token' "
            "WHEN 'device_enrollment' THEN 'device' "
            "ELSE 'anonymous' END, "
            "CASE WHEN auth_method = 'session' THEN COALESCE(username, '') "
            "ELSE COALESCE(credential_hash, '') END, "
            "subject_type, subject_id, username, name, client_ip, user_agent, method, path, query, "
            "request_body, status_code, duration_ms, problem_type, detail, response_body, created_at "
            "FROM _api_calls_auth_context"
        )
    )
    op.drop_table("_api_calls_auth_context")
    op.create_index(op.f("ix_api_calls_requested_at"), "api_calls", ["requested_at"], unique=False)
    op.create_index(op.f("ix_api_calls_trace_id"), "api_calls", ["trace_id"], unique=False)
    with op.batch_alter_table("web_sessions") as batch:
        batch.drop_column("client_id")