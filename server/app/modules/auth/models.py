"""认证域持久化模型：管理台服务端会话与 OIDC 注销令牌。

- `web_sessions`：管理台 OIDC 登录后的服务端会话；Cookie 持有随机令牌，库内保存其 SHA-256 摘要。
- `logout_token_jtis`：已消费的后端注销令牌 `jti`，用于防重放。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAtMixin, TimestampMixin, UtcDateTime


class WebSession(TimestampMixin, Base):
    """一次管理台登录对应的服务端会话。

    `sid` 保存 ID Token 的 `sid` 声明，用于匹配 OIDC Back-Channel Logout 令牌；
    `groups` 保存登录时 Casdoor `groups` 声明，用于按项目用户组映射会话权限；
    `id_token` 保存原始 ID Token，退出登录时作为 `id_token_hint`。
    """

    __tablename__ = "web_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    subject: Mapped[str] = mapped_column(String(128), index=True)
    username: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(64), default="")
    sid: Mapped[str] = mapped_column(String(128), default="")
    groups: Mapped[list[str]] = mapped_column(JSON, default=list)
    id_token: Mapped[str] = mapped_column(Text, default="")
    last_seen_at: Mapped[datetime] = mapped_column(UtcDateTime)


class LogoutTokenJti(CreatedAtMixin, Base):
    """已消费的后端注销令牌 jti：唯一索引即防重放闸门。"""

    __tablename__ = "logout_token_jtis"

    id: Mapped[int] = mapped_column(primary_key=True)
    jti: Mapped[str] = mapped_column(String(128), unique=True)
    expires_at: Mapped[datetime] = mapped_column(UtcDateTime)


__all__: list[str] = ["LogoutTokenJti", "WebSession"]
