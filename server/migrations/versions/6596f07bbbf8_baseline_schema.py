"""基线 schema：按当前模型一次建齐全部表。

迁移链重置后的唯一基准，由 Alembic autogenerate 从当前 metadata 生成；
后续结构变更在此基线上生成增量迁移。与模型的一致性由
`tests/test_migrations.py` 校验。

Revision ID: 6596f07bbbf8
Revises:
Create Date: 2026-12-19 15:33:30.893886
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.db.base import UtcDateTime

revision: str = "6596f07bbbf8"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """建立最新模型的全部表与索引。"""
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
    with op.batch_alter_table("api_calls", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_api_calls_requested_at"), ["requested_at"], unique=False)
        batch_op.create_index(batch_op.f("ix_api_calls_trace_id"), ["trace_id"], unique=False)

    op.create_table(
        "app_settings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("updated_at", UtcDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_app_settings")),
    )
    op.create_table(
        "command_audits",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("command_id", sa.String(length=64), nullable=False),
        sa.Column("device_id", sa.String(length=64), nullable=True),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("params", sa.JSON(), nullable=True),
        sa.Column("created_at", UtcDateTime(), nullable=False),
        sa.Column("finished_at", UtcDateTime(), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "ok",
                "failed",
                "timeout",
                "rejected",
                name="command_status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=True,
        ),
        sa.Column("reason_code", sa.String(length=64), nullable=True),
        sa.Column("terminal_message", sa.Text(), nullable=True),
        sa.Column("trace_id", sa.String(length=64), nullable=False),
        sa.Column("data", sa.JSON(), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_command_audits")),
        sa.UniqueConstraint("command_id", name=op.f("uq_command_audits_command_id")),
    )
    with op.batch_alter_table("command_audits", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_command_audits_created_at"), ["created_at"], unique=False)
        batch_op.create_index("ix_command_audits_device_id_created_at", ["device_id", "created_at"], unique=False)

    op.create_table(
        "device_link_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("device_id", sa.String(length=64), nullable=False),
        sa.Column("occurred_at", UtcDateTime(), nullable=False),
        sa.Column(
            "event",
            sa.Enum("online", "offline", name="link_event", native_enum=False, create_constraint=True, length=32),
            nullable=False,
        ),
        sa.Column("reason", sa.String(length=128), nullable=False),
        sa.Column("created_at", UtcDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_device_link_events")),
    )
    with op.batch_alter_table("device_link_events", schema=None) as batch_op:
        batch_op.create_index("ix_device_link_events_device_id_occurred_at", ["device_id", "occurred_at"], unique=False)
        batch_op.create_index(batch_op.f("ix_device_link_events_occurred_at"), ["occurred_at"], unique=False)

    op.create_table(
        "device_logs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("device_id", sa.String(length=64), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "device", "crash", "ota", name="device_log_kind", native_enum=False, create_constraint=True, length=32
            ),
            nullable=False,
        ),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("uploaded_at", UtcDateTime(), nullable=False),
        sa.Column("created_at", UtcDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_device_logs")),
    )
    with op.batch_alter_table("device_logs", schema=None) as batch_op:
        batch_op.create_index(
            "ix_device_logs_device_id_kind_uploaded_at", ["device_id", "kind", "uploaded_at"], unique=False
        )

    op.create_table(
        "devices",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("trusted", sa.Boolean(), nullable=False),
        sa.Column("app_version", sa.String(length=32), nullable=False),
        sa.Column("version_code", sa.Integer(), nullable=False),
        sa.Column("os_version", sa.String(length=32), nullable=False),
        sa.Column("capabilities", sa.JSON(), nullable=False),
        sa.Column("last_seen_at", UtcDateTime(), nullable=True),
        sa.Column("last_ip", sa.String(length=45), nullable=True),
        sa.Column("booted_at", UtcDateTime(), nullable=True),
        sa.Column("clock_skew_s", sa.Double(), nullable=False),
        sa.Column("auto_close_time", sa.String(length=5), nullable=True),
        sa.Column("auto_open_time", sa.String(length=5), nullable=True),
        sa.Column("zone_offset_minutes", sa.Integer(), nullable=True),
        sa.Column("max_batch_time_min", sa.Integer(), nullable=True),
        sa.Column("max_in_space_time_min", sa.Integer(), nullable=True),
        sa.Column("max_batch_space_time_min", sa.Integer(), nullable=True),
        sa.Column("facts_at", UtcDateTime(), nullable=True),
        sa.Column("hold_started_at", UtcDateTime(), nullable=True),
        sa.Column(
            "hold_source",
            sa.Enum("manual", "automated", name="hold_source", native_enum=False, create_constraint=True, length=32),
            nullable=True,
        ),
        sa.Column("hold_offset_s", sa.Integer(), nullable=True),
        sa.Column("hold_assignments", sa.JSON(), nullable=True),
        sa.Column("arming_deadline", UtcDateTime(), nullable=True),
        sa.Column("config_revision", sa.Integer(), nullable=False),
        sa.Column("config_override", sa.JSON(), nullable=True),
        sa.Column("retired_at", UtcDateTime(), nullable=True),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.Column("created_at", UtcDateTime(), nullable=False),
        sa.Column("updated_at", UtcDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_devices")),
    )
    with op.batch_alter_table("devices", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_devices_last_seen_at"), ["last_seen_at"], unique=False)

    op.create_table(
        "logout_token_jtis",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("jti", sa.String(length=128), nullable=False),
        sa.Column("expires_at", UtcDateTime(), nullable=False),
        sa.Column("created_at", UtcDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_logout_token_jtis")),
        sa.UniqueConstraint("jti", name=op.f("uq_logout_token_jtis_jti")),
    )
    op.create_table(
        "ota_releases",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("version", sa.String(length=32), nullable=False),
        sa.Column("version_code", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("force", sa.Boolean(), nullable=False),
        sa.Column("target", sa.JSON(), nullable=False),
        sa.Column("created_at", UtcDateTime(), nullable=False),
        sa.Column("updated_at", UtcDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ota_releases")),
        sa.UniqueConstraint("version", name=op.f("uq_ota_releases_version")),
    )
    op.create_table(
        "web_sessions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("subject", sa.String(length=128), nullable=False),
        sa.Column("username", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("sid", sa.String(length=128), nullable=False),
        sa.Column("id_token", sa.Text(), nullable=False),
        sa.Column("last_seen_at", UtcDateTime(), nullable=False),
        sa.Column("created_at", UtcDateTime(), nullable=False),
        sa.Column("updated_at", UtcDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_web_sessions")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_web_sessions_token_hash")),
    )
    with op.batch_alter_table("web_sessions", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_web_sessions_subject"), ["subject"], unique=False)

    op.create_table(
        "device_credentials",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("device_id", sa.String(length=64), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("label", sa.String(length=64), nullable=False),
        sa.Column("revoked_at", UtcDateTime(), nullable=True),
        sa.Column("created_at", UtcDateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["device_id"], ["devices.id"], name=op.f("fk_device_credentials_device_id_devices"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_device_credentials")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_device_credentials_token_hash")),
    )
    with op.batch_alter_table("device_credentials", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_device_credentials_device_id"), ["device_id"], unique=False)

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
            ["device_id"], ["devices.id"], name=op.f("fk_door_last_usage_device_id_devices"), ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_door_last_usage")),
        sa.UniqueConstraint("device_id", "door_no", name="uq_door_last_usage_device_id_door_no"),
    )
    op.create_table(
        "door_sessions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("device_id", sa.String(length=64), nullable=False),
        sa.Column("door_no", sa.Integer(), nullable=False),
        sa.Column("card_no", sa.Integer(), nullable=False),
        sa.Column("cert_no", sa.String(length=32), nullable=False),
        sa.Column("assigned_at", UtcDateTime(), nullable=False),
        sa.Column(
            "assigned_source",
            sa.Enum(
                "observed", "inferred", name="assigned_source", native_enum=False, create_constraint=True, length=32
            ),
            nullable=False,
        ),
        sa.Column(
            "observed_span",
            sa.Enum("continuous", "gap", name="observed_span", native_enum=False, create_constraint=True, length=32),
            nullable=False,
        ),
        sa.Column("total_flow_s", sa.Integer(), nullable=False),
        sa.Column("device_flow_s", sa.Integer(), nullable=False),
        sa.Column("segments_complete", sa.Boolean(), nullable=False),
        sa.Column("ended_at", UtcDateTime(), nullable=True),
        sa.Column("last_seen_at", UtcDateTime(), nullable=False),
        sa.Column("created_at", UtcDateTime(), nullable=False),
        sa.Column("updated_at", UtcDateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["device_id"], ["devices.id"], name=op.f("fk_door_sessions_device_id_devices"), ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_door_sessions")),
    )
    with op.batch_alter_table("door_sessions", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_door_sessions_cert_no"), ["cert_no"], unique=False)
        batch_op.create_index(
            "ix_door_sessions_device_id_door_no_assigned_at", ["device_id", "door_no", "assigned_at"], unique=False
        )

    op.create_table(
        "door_state_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("device_id", sa.String(length=64), nullable=False),
        sa.Column("door_no", sa.Integer(), nullable=False),
        sa.Column(
            "from_state",
            sa.Enum(
                "free",
                "waiting",
                "bathing",
                "paused",
                "selected",
                "repair",
                "disabled",
                name="door_state_from",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "to_state",
            sa.Enum(
                "free",
                "waiting",
                "bathing",
                "paused",
                "selected",
                "repair",
                "disabled",
                name="door_state_to",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("card_no", sa.Integer(), nullable=False),
        sa.Column("cert_no", sa.String(length=32), nullable=False),
        sa.Column("bath_time_s", sa.Integer(), nullable=False),
        sa.Column("occurred_at", UtcDateTime(), nullable=False),
        sa.Column("created_at", UtcDateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["device_id"], ["devices.id"], name=op.f("fk_door_state_events_device_id_devices"), ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_door_state_events")),
    )
    with op.batch_alter_table("door_state_events", schema=None) as batch_op:
        batch_op.create_index(
            "ix_door_state_events_device_id_door_no_occurred_at", ["device_id", "door_no", "occurred_at"], unique=False
        )
        batch_op.create_index(batch_op.f("ix_door_state_events_occurred_at"), ["occurred_at"], unique=False)

    op.create_table(
        "door_states",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("device_id", sa.String(length=64), nullable=False),
        sa.Column("door_no", sa.Integer(), nullable=False),
        sa.Column(
            "state",
            sa.Enum(
                "free",
                "waiting",
                "bathing",
                "paused",
                "selected",
                "repair",
                "disabled",
                name="door_state",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("card_no", sa.Integer(), nullable=False),
        sa.Column("cert_no", sa.String(length=32), nullable=False),
        sa.Column("acc_no", sa.String(length=32), nullable=False),
        sa.Column("open_time", UtcDateTime(), nullable=True),
        sa.Column("in_time", UtcDateTime(), nullable=True),
        sa.Column("close_time", UtcDateTime(), nullable=True),
        sa.Column("bath_time_s", sa.Integer(), nullable=False),
        sa.Column("status_raw", sa.Integer(), nullable=False),
        sa.Column("reported_at", UtcDateTime(), nullable=False),
        sa.Column("created_at", UtcDateTime(), nullable=False),
        sa.Column("updated_at", UtcDateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["device_id"], ["devices.id"], name=op.f("fk_door_states_device_id_devices"), ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_door_states")),
        sa.UniqueConstraint("device_id", "door_no", name="uq_door_states_device_id_door_no"),
    )
    op.create_table(
        "ota_release_installs",
        sa.Column("release_id", sa.Integer(), nullable=False),
        sa.Column("device_id", sa.String(length=64), nullable=False),
        sa.Column("applied_at", UtcDateTime(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("rearm_epoch", sa.Integer(), server_default="0", nullable=False),
        sa.ForeignKeyConstraint(
            ["device_id"], ["devices.id"], name=op.f("fk_ota_release_installs_device_id_devices"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["release_id"],
            ["ota_releases.id"],
            name=op.f("fk_ota_release_installs_release_id_ota_releases"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("release_id", "device_id", name=op.f("pk_ota_release_installs")),
    )
    with op.batch_alter_table("ota_release_installs", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_ota_release_installs_device_id"), ["device_id"], unique=False)

    op.create_table(
        "door_segments",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("session_id", sa.Integer(), nullable=False),
        sa.Column("device_id", sa.String(length=64), nullable=False),
        sa.Column("door_no", sa.Integer(), nullable=False),
        sa.Column("opened_at", UtcDateTime(), nullable=False),
        sa.Column("closed_at", UtcDateTime(), nullable=True),
        sa.Column("flow_s", sa.Integer(), nullable=False),
        sa.Column("opened_raw", sa.String(length=32), nullable=False),
        sa.Column("closed_raw", sa.String(length=32), nullable=False),
        sa.Column(
            "source",
            sa.Enum(
                "measured",
                "observed",
                "capped",
                "derived",
                name="segment_source",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=True,
        ),
        sa.Column("created_at", UtcDateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["device_id"], ["devices.id"], name=op.f("fk_door_segments_device_id_devices"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["door_sessions.id"],
            name=op.f("fk_door_segments_session_id_door_sessions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_door_segments")),
    )
    with op.batch_alter_table("door_segments", schema=None) as batch_op:
        batch_op.create_index(
            "ix_door_segments_device_id_door_no_opened_at", ["device_id", "door_no", "opened_at"], unique=False
        )
        batch_op.create_index(batch_op.f("ix_door_segments_session_id"), ["session_id"], unique=False)

    op.create_table(
        "job_runs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("occurred_at", UtcDateTime(), nullable=False),
        sa.Column("device_id", sa.String(length=64), nullable=True),
        sa.Column("door_no", sa.Integer(), nullable=True),
        sa.Column("session_id", sa.Integer(), nullable=True),
        sa.Column("cert_no", sa.String(length=32), nullable=True),
        sa.Column("job", sa.String(length=32), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=True),
        sa.Column(
            "outcome",
            sa.Enum(
                "settled",
                "assigned",
                "settle-failed",
                "assign-waiting",
                "assign-failed",
                "assign-expired",
                "skipped",
                "failed",
                "rejected",
                "no-password",
                "not-applicable",
                "hold-applied",
                "hold-failed",
                "reassigned",
                "reassign-failed",
                "resumed",
                "resume-failed",
                name="job_outcome",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("reason", sa.String(length=128), nullable=True),
        sa.Column("threshold_s", sa.Integer(), nullable=True),
        sa.Column("created_at", UtcDateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["session_id"], ["door_sessions.id"], name=op.f("fk_job_runs_session_id_door_sessions"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_job_runs")),
    )
    with op.batch_alter_table("job_runs", schema=None) as batch_op:
        batch_op.create_index("ix_job_runs_device_id_occurred_at", ["device_id", "occurred_at"], unique=False)
        batch_op.create_index(batch_op.f("ix_job_runs_occurred_at"), ["occurred_at"], unique=False)


def downgrade() -> None:
    """删除当前基线的全部表与索引。"""
    with op.batch_alter_table("job_runs", schema=None) as batch_op:
        batch_op.drop_index(op.f("ix_job_runs_occurred_at"))
        batch_op.drop_index("ix_job_runs_device_id_occurred_at")

    op.drop_table("job_runs")
    with op.batch_alter_table("door_segments", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_door_segments_session_id"))
        batch_op.drop_index("ix_door_segments_device_id_door_no_opened_at")

    op.drop_table("door_segments")
    with op.batch_alter_table("ota_release_installs", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_ota_release_installs_device_id"))

    op.drop_table("ota_release_installs")
    op.drop_table("door_states")
    with op.batch_alter_table("door_state_events", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_door_state_events_occurred_at"))
        batch_op.drop_index("ix_door_state_events_device_id_door_no_occurred_at")

    op.drop_table("door_state_events")
    with op.batch_alter_table("door_sessions", schema=None) as batch_op:
        batch_op.drop_index("ix_door_sessions_device_id_door_no_assigned_at")
        batch_op.drop_index(batch_op.f("ix_door_sessions_cert_no"))

    op.drop_table("door_sessions")
    op.drop_table("door_last_usage")
    with op.batch_alter_table("device_credentials", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_device_credentials_device_id"))

    op.drop_table("device_credentials")
    with op.batch_alter_table("web_sessions", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_web_sessions_subject"))

    op.drop_table("web_sessions")
    op.drop_table("ota_releases")
    op.drop_table("logout_token_jtis")
    with op.batch_alter_table("devices", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_devices_last_seen_at"))

    op.drop_table("devices")
    with op.batch_alter_table("device_logs", schema=None) as batch_op:
        batch_op.drop_index("ix_device_logs_device_id_kind_uploaded_at")

    op.drop_table("device_logs")
    with op.batch_alter_table("device_link_events", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_device_link_events_occurred_at"))
        batch_op.drop_index("ix_device_link_events_device_id_occurred_at")

    op.drop_table("device_link_events")
    with op.batch_alter_table("command_audits", schema=None) as batch_op:
        batch_op.drop_index("ix_command_audits_device_id_created_at")
        batch_op.drop_index(batch_op.f("ix_command_audits_created_at"))

    op.drop_table("command_audits")
    op.drop_table("app_settings")
    with op.batch_alter_table("api_calls", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_api_calls_trace_id"))
        batch_op.drop_index(batch_op.f("ix_api_calls_requested_at"))

    op.drop_table("api_calls")
