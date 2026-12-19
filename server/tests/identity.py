"""测试用 Casdoor access token 签发与项目成员初始化辅助。

令牌仅承载身份；业务权限通过项目角色授予成员并保存在当前测试数据库，
由测试用 OPA 依同一策略输入计算决策。
"""

from __future__ import annotations

import uuid

from tests.fake_idp import FAKE_IDP, subject_for

from app.contracts import DeviceScopeFacts


def _expand_permissions(permissions: list[str]) -> list[str]:
    from app.modules.auth.permissions import ALL_PERMISSIONS

    if "*" in permissions:
        return [permission.value for permission in ALL_PERMISSIONS]
    return list(dict.fromkeys(permissions))


def _identifier(username: str, subject_type: str, subject_id: str | None) -> tuple[str, str]:
    from app.modules.auth.models import SubjectType

    kind = SubjectType(subject_type)
    identifier = subject_id or (subject_for(username) if kind is SubjectType.USER else username)
    return kind.value, identifier


def _purge_member(session: object, member_id: int) -> None:
    """测试夹具清理成员行；业务删除路径的授权不变量由 API 测试单独覆盖。"""
    from sqlalchemy import delete
    from sqlalchemy.orm import Session

    from app.modules.auth.models import ProjectMember, ProjectMemberDevice, ProjectMemberRole

    assert isinstance(session, Session)
    session.execute(delete(ProjectMemberRole).where(ProjectMemberRole.member_id == member_id))
    session.execute(delete(ProjectMemberDevice).where(ProjectMemberDevice.member_id == member_id))
    session.execute(delete(ProjectMember).where(ProjectMember.id == member_id))


def remove_member(username: str, *, subject_type: str = "user", subject_id: str | None = None) -> None:
    """从当前测试数据库移除成员，保留角色定义。"""
    from app.core.config import settings
    from app.db.session import Database
    from app.modules.auth import access
    from app.modules.auth.models import SubjectType

    kind_value, identifier = _identifier(username, subject_type, subject_id)
    kind = SubjectType(kind_value)
    database = Database(settings.effective_database_url)
    try:
        with database.new_session() as session:
            for member in access.list_members(session):
                if member.subject_type is kind and member.subject_id == identifier:
                    _purge_member(session, member.id)
            session.commit()
    finally:
        database.dispose()


def _ensure_devices(device_ids: list[str]) -> None:
    """测试辅助：为显式设备范围补登不存在的设备档案，满足外键约束。"""
    if not device_ids:
        return
    from sqlalchemy import select
    from tests.device_link import register_device_raw

    from app.core.config import settings
    from app.db.session import Database
    from app.modules.device.models import Device

    database = Database(settings.effective_database_url)
    try:
        with database.new_session() as session:
            existing = set(session.scalars(select(Device.id).where(Device.id.in_(device_ids))).all())
    finally:
        database.dispose()
    for device_id in device_ids:
        if device_id not in existing:
            register_device_raw(device_id)


def seed_member_roles(
    username: str,
    roles: list[tuple[str, list[str]]],
    device_scope: DeviceScopeFacts | None = None,
    *,
    subject_type: str = "user",
    subject_id: str | None = None,
    display_name: str = "",
) -> None:
    """在当前测试数据库登记成员及其多个角色与设备范围；重复调用替换既有成员。"""
    from app.core.config import settings
    from app.db.session import Database
    from app.modules.auth import access
    from app.modules.auth.models import SubjectType

    kind_value, identifier = _identifier(username, subject_type, subject_id)
    kind = SubjectType(kind_value)
    scope: DeviceScopeFacts = device_scope if device_scope is not None else {"all_devices": True, "device_ids": []}
    _ensure_devices(list(scope["device_ids"]))
    database = Database(settings.effective_database_url)
    try:
        with database.new_session() as session:
            for member in access.list_members(session):
                if member.subject_type is kind and member.subject_id == identifier:
                    _purge_member(session, member.id)
            existing_names = {role.name for role in access.list_roles(session)}
            role_ids: list[int] = []
            for role_name, permissions in roles:
                name = role_name
                if name in existing_names:
                    name = f"{role_name}-{uuid.uuid4().hex[:8]}"
                role = access.create_role(
                    session,
                    name=name,
                    description="",
                    permissions=_expand_permissions(permissions),
                )
                existing_names.add(role.name)
                role_ids.append(role.id)
            access.create_member(
                session,
                subject_type=kind,
                subject_id=identifier,
                username=username,
                name=display_name or username,
                role_ids=role_ids,
                all_devices=scope["all_devices"],
                device_ids=list(scope["device_ids"]),
            )
            session.commit()
    finally:
        database.dispose()


def seed_member(
    username: str,
    permissions: list[str],
    device_scope: DeviceScopeFacts | None = None,
    *,
    subject_type: str = "user",
    subject_id: str | None = None,
    display_name: str = "",
) -> None:
    """在当前测试数据库登记成员、单个角色与设备范围；重复调用替换既有成员。"""
    seed_member_roles(
        username,
        [(f"test-role-{uuid.uuid4().hex[:12]}", permissions)],
        device_scope,
        subject_type=subject_type,
        subject_id=subject_id,
        display_name=display_name,
    )


def seed_admin(
    username: str = "ryan",
    *,
    display_name: str = "",
    all_devices: bool = True,
) -> None:
    """把用户登记到初始 `admin` 角色（全部权限）。"""
    from app.core.config import settings
    from app.db.session import Database
    from app.modules.auth import access
    from app.modules.auth.models import SubjectType

    identifier = subject_for(username)
    database = Database(settings.effective_database_url)
    try:
        with database.new_session() as session:
            for member in access.list_members(session):
                if member.subject_type is SubjectType.USER and member.subject_id == identifier:
                    _purge_member(session, member.id)
            admin_role = next(role for role in access.list_roles(session) if role.name == access.ADMIN_ROLE_NAME)
            access.create_member(
                session,
                subject_type=SubjectType.USER,
                subject_id=identifier,
                username=username,
                name=display_name or username,
                role_ids=[admin_role.id],
                all_devices=all_devices,
                device_ids=[],
            )
            session.commit()
    finally:
        database.dispose()


def issue_access_token(
    username: str,
    permissions: list[str],
    device_scope: DeviceScopeFacts | None = None,
    client_id: str = "",
    *,
    subject_type: str = "user",
    subject_id: str | None = None,
    display_name: str = "",
) -> str:
    """签发测试用 Casdoor access token，并在当前数据库登记对应项目成员。"""
    seed_member(
        username,
        permissions,
        device_scope,
        subject_type=subject_type,
        subject_id=subject_id,
        display_name=display_name,
    )
    if subject_type == "application":
        return FAKE_IDP.access_token(
            username,
            client_id=client_id or username,
            display_name=display_name,
            overrides={"sub": f"ryanliu/{username}", "type": "application"},
        )
    return FAKE_IDP.access_token(
        username,
        client_id=client_id or "test-client",
        display_name=display_name,
        subject=subject_id if subject_id is not None else subject_for(username),
    )


def issue_headers(
    username: str,
    permissions: list[str],
    device_scope: DeviceScopeFacts | None = None,
    client_id: str = "",
    *,
    subject_type: str = "user",
    subject_id: str | None = None,
    display_name: str = "",
) -> dict[str, str]:
    token = issue_access_token(
        username,
        permissions,
        device_scope,
        client_id,
        subject_type=subject_type,
        subject_id=subject_id,
        display_name=display_name,
    )
    return bearer(token)


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}
