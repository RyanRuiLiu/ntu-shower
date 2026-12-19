"""持久化层共用的 ORM 模型：不归属任何单一业务域的审计事实表。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.contracts import AuthMethod, SubjectType
from app.db.base import Base, CreatedAtMixin, UtcDateTime, enum_column


class ApiCall(CreatedAtMixin, Base):
    """一次 HTTP 调用的审计行，保留期随 audit_retention_days（统一单一旋钮）。"""

    __tablename__ = "api_calls"

    id: Mapped[int] = mapped_column(primary_key=True)
    requested_at: Mapped[datetime] = mapped_column(UtcDateTime, index=True)
    request_id: Mapped[str] = mapped_column(String(64), default="")
    trace_id: Mapped[str] = mapped_column(String(64), default="", index=True)
    auth_method: Mapped[AuthMethod] = mapped_column(enum_column(AuthMethod, "auth_method"))
    credential_hash: Mapped[str | None] = mapped_column(String(64), default=None)
    #: 认证解析出的授权主体事实；无效凭据、匿名请求与迁移前的历史行为空。
    subject_type: Mapped[SubjectType | None] = mapped_column(enum_column(SubjectType, "subject_type"), default=None)
    subject_id: Mapped[str | None] = mapped_column(String(128), default=None)
    #: OAuth 2.0 客户端标识（访问令牌 `azp`；管理台会话为登录客户端的 Client ID）。
    client_id: Mapped[str | None] = mapped_column(String(128), default=None)
    username: Mapped[str | None] = mapped_column(String(64), default=None)
    name: Mapped[str | None] = mapped_column(String(64), default=None)
    client_ip: Mapped[str | None] = mapped_column(String(45), default=None)
    user_agent: Mapped[str | None] = mapped_column(String(255), default=None)
    method: Mapped[str] = mapped_column(String(8))
    path: Mapped[str] = mapped_column(String(255))
    query: Mapped[str | None] = mapped_column(String(512), default=None)
    #: 原文，不解析：非 JSON 请求体也要能存
    request_body: Mapped[str | None] = mapped_column(Text, default=None)
    status_code: Mapped[int] = mapped_column(Integer)
    duration_ms: Mapped[int] = mapped_column(Integer)
    problem_type: Mapped[str | None] = mapped_column(String(64), default=None)
    detail: Mapped[str | None] = mapped_column(Text, default=None)
    response_body: Mapped[str | None] = mapped_column(Text, default=None)


__all__: list[str] = ["ApiCall"]
