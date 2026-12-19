"""迁移与模型的一致性：改了 models 忘了生成迁移，这里当场红。

迁移是表结构的唯一事实来源（生产由 compose 的 migrate 服务 `alembic upgrade head`
应用），但"模型改了、迁移忘了生成"没有任何其他门禁能发现——migrate 只负责把
已有迁移全部执行后，不会提示模型又发生变化。Django 用 `makemigrations --check` 拦截同类漂移；
这里用 Alembic 的 `check` 命令做同一件事。
"""

import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text

from app.db.engine import create_db_engine
from app.modules.auth.permissions import ALL_PERMISSIONS

_INI = Path(__file__).resolve().parents[1] / "alembic.ini"


def _config(database_url: str) -> Config:
    cfg = Config(str(_INI))
    cfg.set_main_option("sqlalchemy.url", database_url)
    os.environ["DATABASE_URL"] = database_url
    return cfg


def test_migrations_reproduce_the_models(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """从零执行全部迁移后，数据库结构必须与模型定义一致（无待生成的差异）。"""
    url = f"sqlite:///{(tmp_path / 'mig.db').as_posix()}"
    cfg = _config(url)
    command.upgrade(cfg, "head")
    command.check(cfg)


def test_check_detects_drift(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """对照组：库与模型不一致时 check 必须报错——上一条的红不是摆设。"""
    from alembic.util.exc import CommandError

    url = f"sqlite:///{(tmp_path / 'empty.db').as_posix()}"
    cfg = _config(url)
    with pytest.raises(CommandError):
        command.check(cfg)


def test_system_roles_migration_keeps_foreign_key_rows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """前序数据存在时，系统角色迁移与回滚都不得重建被外键引用的角色表。"""
    url = f"sqlite:///{(tmp_path / 'system-roles.db').as_posix()}"
    cfg = _config(url)
    command.upgrade(cfg, "8b1e4c7d2f90")
    now = "2026-12-19 00:00:00"
    engine = create_db_engine(url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO project_roles (id, name, description, created_at, updated_at) "
                    "VALUES (2, 'operator', '', :now, :now)"
                ),
                {"now": now},
            )
            connection.execute(
                text(
                    "INSERT INTO project_role_permissions (role_id, resource_type, action, created_at) "
                    "VALUES (2, 'water', 'read', :now)"
                ),
                {"now": now},
            )
            connection.execute(
                text(
                    "INSERT INTO project_members "
                    "(id, subject_type, subject_id, username, name, all_devices, created_at, updated_at) "
                    "VALUES (1, 'user', 'subject-1', 'operator', '', 0, :now, :now)"
                ),
                {"now": now},
            )
            connection.execute(
                text(
                    "INSERT INTO project_member_roles (member_id, role_id, created_at) "
                    "VALUES (1, 1, :now), (1, 2, :now)"
                ),
                {"now": now},
            )

        command.upgrade(cfg, "head")
        with engine.connect() as connection:
            roles = dict(connection.execute(text("SELECT id, is_system FROM project_roles")).all())
            assert roles == {1: 1, 2: 0}
            assert (
                connection.execute(text("SELECT count(*) FROM project_role_permissions WHERE role_id = 1")).scalar_one()
                == 0
            )
            assert (
                connection.execute(text("SELECT count(*) FROM project_role_permissions WHERE role_id = 2")).scalar_one()
                == 1
            )
            assert connection.execute(text("SELECT count(*) FROM project_member_roles")).scalar_one() == 2

        command.downgrade(cfg, "8b1e4c7d2f90")
        with engine.connect() as connection:
            columns = {row[1] for row in connection.execute(text("PRAGMA table_info(project_roles)"))}
            assert "is_system" not in columns
            assert connection.execute(text("SELECT count(*) FROM project_roles")).scalar_one() == 2
            assert connection.execute(
                text("SELECT count(*) FROM project_role_permissions WHERE role_id = 1")
            ).scalar_one() == len(ALL_PERMISSIONS)
            assert (
                connection.execute(text("SELECT count(*) FROM project_role_permissions WHERE role_id = 2")).scalar_one()
                == 1
            )
            assert connection.execute(text("SELECT count(*) FROM project_member_roles")).scalar_one() == 2
    finally:
        engine.dispose()


def test_audit_identity_migration_preserves_history_and_downgrades(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """9f2c 迁移：前序审计数据升级后保留且新列为空；降级移除新列且不丢失原有审计行。"""
    url = f"sqlite:///{(tmp_path / 'audit-identity.db').as_posix()}"
    cfg = _config(url)
    command.upgrade(cfg, "c3f4a91b2e70")
    now = "2026-12-19 00:00:00"
    engine = create_db_engine(url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO api_calls (requested_at, request_id, trace_id, actor_kind, actor, method, path, "
                    "status_code, duration_ms, created_at) "
                    "VALUES (:now, 'req-history', 'trace-history', 'session', 'ryan', 'GET', '/api/v1/doors', "
                    "200, 5, :now)"
                ),
                {"now": now},
            )
            connection.execute(
                text(
                    "INSERT INTO job_runs (occurred_at, device_id, job, outcome, created_at) "
                    "VALUES (:now, 'dev-history', 'assign', 'skipped', :now)"
                ),
                {"now": now},
            )

        command.upgrade(cfg, "9f2c4d7e1a80")
        with engine.connect() as connection:
            api_row = connection.execute(
                text(
                    "SELECT subject_type, subject_id, username, name, actor, trace_id "
                    "FROM api_calls WHERE request_id = 'req-history'"
                )
            ).one()
            assert tuple(api_row) == (None, None, None, None, "ryan", "trace-history")
            job_row = connection.execute(
                text("SELECT device_id, trace_id FROM job_runs WHERE device_id = 'dev-history'")
            ).one()
            assert tuple(job_row) == ("dev-history", None)

        command.downgrade(cfg, "c3f4a91b2e70")
        with engine.connect() as connection:
            api_columns = {row[1] for row in connection.execute(text("PRAGMA table_info(api_calls)"))}
            job_columns = {row[1] for row in connection.execute(text("PRAGMA table_info(job_runs)"))}
            assert {"subject_type", "subject_id", "username", "name"}.isdisjoint(api_columns)
            assert "trace_id" not in job_columns
            assert connection.execute(text("SELECT count(*) FROM api_calls")).scalar_one() == 1
            assert connection.execute(text("SELECT count(*) FROM job_runs")).scalar_one() == 1
            assert (
                connection.execute(text("SELECT trace_id FROM api_calls WHERE request_id = 'req-history'")).scalar_one()
                == "trace-history"
            )
    finally:
        engine.dispose()


def test_audit_auth_context_migration_maps_legacy_rows_and_rolls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """b7d1：旧认证列按语义映射到 auth_method/credential_hash/client_id，web_sessions 绑定客户端；
    降级恢复旧列与旧枚举，历史行数量守恒。"""
    from app.core import config as config_module

    monkeypatch.setattr(config_module.settings, "oidc_client_id", "migration-client")
    url = f"sqlite:///{(tmp_path / 'audit-auth-context.db').as_posix()}"
    cfg = _config(url)
    command.upgrade(cfg, "9f2c4d7e1a80")
    now = "2026-12-19 00:00:00"
    engine = create_db_engine(url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO web_sessions (token_hash, subject, username, name, sid, id_token, last_seen_at, "
                    "created_at, updated_at) VALUES ('hash-1', 'ryanliu/ryan', 'ryan', 'Ryan', 'sid-1', 'id-1', "
                    ":now, :now, :now)"
                ),
                {"now": now},
            )
            legacy_rows = [
                ("req-session", "session", "ryan", None, "/api/v1/auth/me", None),
                ("req-session-username", "session", "", "alice", "/api/v1/auth/me", None),
                ("req-bearer", "token", "000000000001", None, "/api/v1/devices", None),
                ("req-enroll", "token", "000000000002", None, "/api/v1/devices/enroll", None),
                ("req-device", "device", "devhash12345", None, "/api/v1/devices", None),
                ("req-anonymous", "anonymous", "", None, "/api/v1/ota/releases", None),
            ]
            for index, (request_id, actor_kind, actor, username, path, _) in enumerate(legacy_rows, start=1):
                connection.execute(
                    text(
                        "INSERT INTO api_calls (requested_at, request_id, trace_id, actor_kind, actor, subject_type, "
                        "subject_id, username, name, method, path, query, request_body, status_code, duration_ms, "
                        "created_at) VALUES (:now, :request_id, :trace_id, :actor_kind, :actor, NULL, NULL, :username, "
                        "NULL, 'GET', :path, 'x=1', :body, 200, 5, :now)"
                    ),
                    {
                        "now": now,
                        "request_id": request_id,
                        "trace_id": f"trace-{index}",
                        "actor_kind": actor_kind,
                        "actor": actor,
                        "username": username,
                        "path": path,
                        "body": f'{{"row":"{request_id}"}}',
                    },
                )

        command.upgrade(cfg, "head")
        with engine.connect() as connection:
            assert connection.execute(text("SELECT client_id FROM web_sessions")).scalar_one() == "migration-client"
            rows = {
                row.request_id: tuple(row)
                for row in connection.execute(
                    text(
                        "SELECT request_id, auth_method, credential_hash, subject_type, subject_id, client_id, "
                        "username, name, query, request_body, trace_id FROM api_calls ORDER BY id"
                    )
                ).all()
            }
            assert len(rows) == 6
            assert rows["req-session"][1:] == (
                "session",
                None,
                None,
                None,
                None,
                "ryan",
                None,
                "x=1",
                '{"row":"req-session"}',
                "trace-1",
            )
            assert rows["req-session-username"][1:] == (
                "session",
                None,
                None,
                None,
                None,
                "alice",
                None,
                "x=1",
                '{"row":"req-session-username"}',
                "trace-2",
            )
            assert rows["req-bearer"][1:6] == ("bearer", "000000000001", None, None, None)
            assert rows["req-enroll"][1:6] == ("device_enrollment", "000000000002", None, None, None)
            assert rows["req-device"][1:6] == ("device_enrollment", "devhash12345", None, None, None)
            assert rows["req-anonymous"][1:6] == ("none", None, None, None, None)

        command.downgrade(cfg, "9f2c4d7e1a80")
        with engine.connect() as connection:
            api_columns = {row[1] for row in connection.execute(text("PRAGMA table_info(api_calls)"))}
            assert {"actor_kind", "actor", "subject_type", "subject_id", "username", "name"}.issubset(api_columns)
            assert {"auth_method", "credential_hash", "client_id"}.isdisjoint(api_columns)
            assert "client_id" not in {row[1] for row in connection.execute(text("PRAGMA table_info(web_sessions)"))}
            downgraded = {
                row.request_id: tuple(row)
                for row in connection.execute(
                    text("SELECT request_id, actor_kind, actor, username, trace_id FROM api_calls ORDER BY id")
                ).all()
            }
            assert len(downgraded) == 6
            assert downgraded["req-session"] == ("req-session", "session", "ryan", "ryan", "trace-1")
            assert downgraded["req-session-username"] == (
                "req-session-username",
                "session",
                "alice",
                "alice",
                "trace-2",
            )
            assert downgraded["req-bearer"] == ("req-bearer", "token", "000000000001", None, "trace-3")
            assert downgraded["req-enroll"] == ("req-enroll", "device", "000000000002", None, "trace-4")
            assert downgraded["req-device"] == ("req-device", "device", "devhash12345", None, "trace-5")
            assert downgraded["req-anonymous"] == ("req-anonymous", "anonymous", "", None, "trace-6")
            assert connection.execute(text("SELECT count(*) FROM web_sessions")).scalar_one() == 1
    finally:
        engine.dispose()
