"""认证基元、管理台服务端会话与设备凭据。"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import tokens
from app.core.config import settings
from app.db.base import Base
from app.db.session import Database
from app.modules.auth import crud
from app.modules.auth.models import LogoutTokenJti, WebSession
from app.modules.device import crud as devices

NOW = datetime(2026, 11, 7, 12, 0, 0, tzinfo=UTC)


@pytest.fixture
def session(tmp_path: Path) -> Iterator[Session]:
    database = Database(f"sqlite:///{tmp_path / 'auth.db'}")
    Base.metadata.create_all(database.engine)
    with database.new_session() as db_session:
        yield db_session
    database.dispose()


def _create(
    session: Session,
    *,
    subject: str = "ryanliu/ryan",
    sid: str = "sid-1",
    now: datetime = NOW,
) -> str:
    return crud.create_session(
        session,
        subject=subject,
        client_id="ntu-shower-test",
        username="ryan",
        name="Ryan Liu",
        sid=sid,
        id_token="id-token-value",
        now=now,
    )


def test_token_helpers() -> None:
    token = tokens.generate_token()
    assert len(token) >= 40
    assert tokens.hash_token(token) == tokens.hash_token(token)
    assert tokens.hash_token(token) != token
    assert tokens.extract_bearer(f"Bearer {token}") == token
    assert tokens.extract_bearer("bearer  spaced ") == "spaced"
    assert tokens.extract_bearer("Basic abc") is None
    assert tokens.extract_bearer(None) is None


def test_session_store_hashes_token_and_resolves(session: Session) -> None:
    token = _create(session)

    row = session.scalar(select(WebSession))
    assert row is not None
    assert row.token_hash == tokens.hash_token(token)
    assert row.client_id == "ntu-shower-test"
    assert token not in row.token_hash
    info = crud.resolve_session(session, token, now=NOW + timedelta(minutes=5))
    assert info is not None
    assert (info.subject, info.client_id, info.username, info.name, info.sid) == (
        "ryanliu/ryan",
        "ntu-shower-test",
        "ryan",
        "Ryan Liu",
        "sid-1",
    )
    assert not hasattr(row, "groups")
    assert crud.resolve_session(session, None, now=NOW) is None
    assert crud.resolve_session(session, "unknown-token", now=NOW) is None


def test_session_renew_updates_last_seen_only_after_threshold(session: Session) -> None:
    token = _create(session)
    renewed_at = NOW + timedelta(seconds=crud.RENEW_AFTER_S + 60)

    assert crud.resolve_session(session, token, now=renewed_at) is not None
    session.expire_all()
    row = session.scalar(select(WebSession))
    assert row is not None
    assert row.last_seen_at == renewed_at
    assert row.created_at == NOW

    earlier = renewed_at + timedelta(minutes=10)
    assert crud.resolve_session(session, token, now=earlier) is not None
    session.expire_all()
    row = session.scalar(select(WebSession))
    assert row is not None
    assert row.last_seen_at == renewed_at


def test_session_idle_timeout_deletes_row(session: Session) -> None:
    token = _create(session)
    expired_at = NOW + timedelta(seconds=settings.session_idle_s + 1)

    assert crud.resolve_session(session, token, now=expired_at) is None
    assert session.scalar(select(WebSession)) is None


def test_session_absolute_timeout_deletes_row(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "session_idle_s", 10**9)
    token = _create(session)
    expired_at = NOW + timedelta(seconds=settings.session_absolute_s + 1)

    assert crud.resolve_session(session, token, now=expired_at) is None
    assert session.scalar(select(WebSession)) is None


def test_pop_session_returns_id_token_and_deletes(session: Session) -> None:
    token = _create(session)

    assert crud.pop_session(session, token, now=NOW) == "id-token-value"
    assert crud.pop_session(session, token, now=NOW) is None
    assert crud.pop_session(session, None, now=NOW) is None
    assert crud.pop_session(session, "missing", now=NOW) is None


def test_revoke_sessions_matches_sid_or_subject(session: Session) -> None:
    sid_one = _create(session, subject="ryanliu/a", sid="sid-1")
    _create(session, subject="ryanliu/a", sid="sid-2")
    _create(session, subject="ryanliu/b", sid="sid-1")
    assert sid_one

    assert crud.revoke_sessions(session, subject="ryanliu/a", sid="sid-1", now=NOW) == 1
    assert crud.revoke_sessions(session, subject="ryanliu/a", sid=None, now=NOW) == 1
    assert crud.revoke_sessions(session, subject=None, sid="sid-1", now=NOW) == 1
    assert crud.revoke_sessions(session, subject=None, sid=None, now=NOW) == 0
    assert session.scalars(select(WebSession)).all() == []


def test_logout_jti_is_consumed_once_and_expired_rows_are_purged(session: Session) -> None:
    expires = NOW + timedelta(minutes=2)

    assert crud.consume_logout_jti(session, "jti-1", expires, now=NOW) is True
    assert crud.consume_logout_jti(session, "jti-1", expires, now=NOW + timedelta(seconds=1)) is False
    assert crud.consume_logout_jti(session, "jti-2", expires, now=NOW + timedelta(minutes=3)) is True
    remaining = session.scalars(select(LogoutTokenJti)).all()
    assert [row.jti for row in remaining] == ["jti-2"]


def test_device_credential_lifecycle(session: Session) -> None:
    devices.register(
        session,
        device_id="dev-a",
        app_version="0.6.5",
        version_code=605,
        os_version="4.4.4",
        capabilities=[],
        ip="10.0.0.1",
        booted_at=NOW,
        seen_at=NOW,
    )
    token = devices.issue(session, "dev-a", label="首发")
    assert token is not None
    assert devices.authenticate_device(session, token) == "dev-a"
    assert devices.authenticate_device(session, "bogus") is None

    assert devices.revoke(session, token, now=NOW) is True
    assert devices.authenticate_device(session, token) is None
    assert devices.revoke(session, token, now=NOW) is False


def test_issue_takes_no_expiry_argument(session: Session) -> None:
    """设备凭据无过期语义：签发与吊销两态。"""
    devices.register(
        session,
        device_id="dev-b",
        app_version="0.6.5",
        version_code=605,
        os_version="4.4.4",
        capabilities=[],
        ip="10.0.0.1",
        booted_at=NOW,
        seen_at=NOW,
    )
    token = devices.issue(session, "dev-b")
    assert token is not None
    assert devices.authenticate_device(session, token) == "dev-b"
    assert devices.revoke(session, token) is True
    assert devices.authenticate_device(session, token) is None
    with pytest.raises(TypeError):
        devices.issue(session, "dev-b", expires_at=NOW + timedelta(days=1))


def test_issue_for_missing_device_returns_none(session: Session) -> None:
    assert devices.issue(session, "missing") is None
