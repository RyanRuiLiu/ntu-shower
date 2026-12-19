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
    """前序审计数据升级后保留且新列为空；降级移除新列且不丢失原有审计行。"""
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

        command.upgrade(cfg, "head")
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
