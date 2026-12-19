"""认证与授权域持久化模型。

- `web_sessions`：管理台 OIDC 登录后的服务端会话；Cookie 持有随机令牌，库内保存其 SHA-256 摘要。
- `logout_token_jtis`：已消费的后端注销令牌 `jti`，用于防重放。
- `project_roles`、`project_role_permissions`：项目角色与其资源-动作权限集合。
- `project_members`、`project_member_roles`、`project_member_devices`：项目成员、多角色分配与设备范围。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.contracts import SubjectType
from app.db.base import (
    Base,
    CreatedAtMixin,
    TimestampMixin,
    UtcDateTime,
    enum_column,
)


class WebSession(TimestampMixin, Base):
    """一次管理台登录对应的服务端会话。

    `sid` 保存 ID Token 的 `sid` 声明，用于匹配 OIDC Back-Channel Logout 令牌；
    `client_id` 保存建立会话的 OAuth 客户端（ID Token 的 `azp`）；`id_token` 保存
    原始 ID Token，退出登录时作为 `id_token_hint`。
    """

    __tablename__ = "web_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    subject: Mapped[str] = mapped_column(String(128), index=True)
    client_id: Mapped[str] = mapped_column(String(128))
    username: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(64), default="")
    sid: Mapped[str] = mapped_column(String(128), default="")
    id_token: Mapped[str] = mapped_column(Text, default="")
    last_seen_at: Mapped[datetime] = mapped_column(UtcDateTime)


class LogoutTokenJti(CreatedAtMixin, Base):
    """已消费的后端注销令牌 jti：唯一索引即防重放闸门。"""

    __tablename__ = "logout_token_jtis"

    id: Mapped[int] = mapped_column(primary_key=True)
    jti: Mapped[str] = mapped_column(String(128), unique=True)
    expires_at: Mapped[datetime] = mapped_column(UtcDateTime)


class ProjectRole(TimestampMixin, Base):
    """项目角色：一组资源-动作权限的命名集合。

    系统角色的权限不落库，由当前权限目录动态展开，避免新增权限时维护快照。
    """

    __tablename__ = "project_roles"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    description: Mapped[str] = mapped_column(String(200), default="")
    is_system: Mapped[bool] = mapped_column(default=False)


class ProjectRolePermission(CreatedAtMixin, Base):
    """角色包含的一条资源-动作权限。"""

    __tablename__ = "project_role_permissions"
    __table_args__ = (
        UniqueConstraint(
            "role_id",
            "resource_type",
            "action",
            name="uq_project_role_permissions_role_id_resource_type_action",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    role_id: Mapped[int] = mapped_column(
        ForeignKey("project_roles.id", ondelete="CASCADE"),
        index=True,
    )
    resource_type: Mapped[str] = mapped_column(String(32))
    action: Mapped[str] = mapped_column(String(32))


class ProjectMember(TimestampMixin, Base):
    """项目成员：Casdoor 用户或 Application 主体及其设备范围。"""

    __tablename__ = "project_members"
    __table_args__ = (UniqueConstraint("subject_type", "subject_id", name="uq_project_members_subject"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    subject_type: Mapped[SubjectType] = mapped_column(
        enum_column(SubjectType, "subject_type"),
    )
    subject_id: Mapped[str] = mapped_column(String(128))
    username: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(64), default="")
    all_devices: Mapped[bool] = mapped_column(default=False)


class ProjectMemberRole(CreatedAtMixin, Base):
    """成员与角色的多对多分配。"""

    __tablename__ = "project_member_roles"
    __table_args__ = (UniqueConstraint("member_id", "role_id", name="uq_project_member_roles_member_id_role_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    member_id: Mapped[int] = mapped_column(
        ForeignKey("project_members.id", ondelete="CASCADE"),
        index=True,
    )
    role_id: Mapped[int] = mapped_column(
        ForeignKey("project_roles.id", ondelete="RESTRICT"),
        index=True,
    )


class ProjectMemberDevice(CreatedAtMixin, Base):
    """成员设备范围中显式列出的单台设备。"""

    __tablename__ = "project_member_devices"
    __table_args__ = (UniqueConstraint("member_id", "device_id", name="uq_project_member_devices_member_id_device_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    member_id: Mapped[int] = mapped_column(
        ForeignKey("project_members.id", ondelete="CASCADE"),
        index=True,
    )
    device_id: Mapped[str] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"),
        index=True,
    )


__all__: list[str] = [
    "LogoutTokenJti",
    "ProjectMember",
    "ProjectMemberDevice",
    "ProjectMemberRole",
    "ProjectRole",
    "ProjectRolePermission",
    "SubjectType",
    "WebSession",
]
