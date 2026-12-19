"""管理台服务端会话与 OIDC 注销令牌防重放的持久化操作。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.tokens import generate_token, hash_token
from app.db.base import utcnow
from app.modules.auth.models import LogoutTokenJti, WebSession

#: 会话续期阈值（秒）：距上次续期超过该值更新 last_seen_at。
RENEW_AFTER_S = 24 * 60 * 60


@dataclass(frozen=True)
class SessionInfo:
    """有效服务端会话的只读视图。"""

    subject: str
    username: str
    name: str
    sid: str
    groups: list[str]


def _purge_expired(db: Session, now: datetime) -> None:
    """删除已过期会话与已过期的注销令牌 jti。"""
    idle_cutoff = now - timedelta(seconds=settings.session_idle_s)
    absolute_cutoff = now - timedelta(seconds=settings.session_absolute_s)
    db.execute(
        delete(WebSession).where((WebSession.last_seen_at <= idle_cutoff) | (WebSession.created_at <= absolute_cutoff))
    )
    db.execute(delete(LogoutTokenJti).where(LogoutTokenJti.expires_at <= now))


def create_session(
    db: Session,
    *,
    subject: str,
    username: str,
    name: str,
    sid: str,
    groups: list[str],
    id_token: str,
    now: datetime | None = None,
) -> str:
    """创建服务端会话并返回 Cookie 令牌明文。"""
    timestamp = now or utcnow()
    _purge_expired(db, timestamp)
    token = generate_token()
    db.add(
        WebSession(
            token_hash=hash_token(token),
            subject=subject,
            username=username,
            name=name,
            sid=sid,
            groups=list(groups),
            id_token=id_token,
            last_seen_at=timestamp,
            created_at=timestamp,
            updated_at=timestamp,
        )
    )
    db.commit()
    return token


def resolve_session(db: Session, token: str | None, *, now: datetime | None = None) -> SessionInfo | None:
    """按 Cookie 明文令牌解析有效会话；过期则删除并返回 None。"""
    if not token:
        return None
    timestamp = now or utcnow()
    row = db.scalar(select(WebSession).where(WebSession.token_hash == hash_token(token)))
    if row is None:
        return None
    idle_expired = timestamp - row.last_seen_at > timedelta(seconds=settings.session_idle_s)
    absolute_expired = timestamp - row.created_at > timedelta(seconds=settings.session_absolute_s)
    if idle_expired or absolute_expired:
        db.delete(row)
        db.commit()
        return None
    if timestamp - row.last_seen_at > timedelta(seconds=RENEW_AFTER_S):
        row.last_seen_at = timestamp
        db.commit()
    return SessionInfo(
        subject=row.subject,
        username=row.username,
        name=row.name,
        sid=row.sid,
        groups=list(row.groups or []),
    )


def pop_session(db: Session, token: str | None, *, now: datetime | None = None) -> str | None:
    """删除当前会话并返回其 id_token；无有效会话时返回 None。"""
    if not token:
        return None
    timestamp = now or utcnow()
    row = db.scalar(select(WebSession).where(WebSession.token_hash == hash_token(token)))
    id_token = row.id_token if row is not None else None
    if row is not None:
        db.delete(row)
    _purge_expired(db, timestamp)
    db.commit()
    return id_token


def revoke_sessions(
    db: Session,
    *,
    subject: str | None,
    sid: str | None,
    now: datetime | None = None,
) -> int:
    """按 sid（同时匹配 sub）或 sub 撤销本地会话，返回删除行数。"""
    if not sid and not subject:
        return 0
    timestamp = now or utcnow()
    _purge_expired(db, timestamp)
    statement = delete(WebSession)
    if sid:
        statement = statement.where(WebSession.sid == sid)
        if subject:
            statement = statement.where(WebSession.subject == subject)
    else:
        assert subject is not None
        statement = statement.where(WebSession.subject == subject)
    result = db.execute(statement)
    db.commit()
    return int(getattr(result, "rowcount", 0) or 0)


def consume_logout_jti(db: Session, jti: str, expires_at: datetime, *, now: datetime | None = None) -> bool:
    """登记已消费的注销令牌 jti；重复出现返回 False。"""
    timestamp = now or utcnow()
    _purge_expired(db, timestamp)
    if db.scalar(select(LogoutTokenJti.id).where(LogoutTokenJti.jti == jti)) is not None:
        db.commit()
        return False
    db.add(LogoutTokenJti(jti=jti, expires_at=expires_at, created_at=timestamp))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return False
    return True


__all__: list[str] = [
    "RENEW_AFTER_S",
    "SessionInfo",
    "consume_logout_jti",
    "create_session",
    "pop_session",
    "resolve_session",
]
