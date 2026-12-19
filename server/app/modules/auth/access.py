"""项目授权数据（Policy Information Point）读写。

所有事实保存在项目 SQLite：角色及其资源-动作权限、成员、多角色分配与设备范围。
此处不判定授权，只负责读取事实与维护管理台写入。
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.modules.auth.models import (
    ProjectMember,
    ProjectMemberDevice,
    ProjectMemberRole,
    ProjectRole,
    ProjectRolePermission,
    SubjectType,
)
from app.modules.auth.permissions import (
    ALL_PERMISSION_KEYS,
    PERMISSIONS_BY_KEY,
    Permission,
    get_definition,
)
from app.modules.device.models import Device

ADMIN_ROLE_NAME = "admin"


class RoleNotFoundError(Exception):
    """角色不存在。"""


class MemberNotFoundError(Exception):
    """成员不存在。"""


class RoleNameTakenError(Exception):
    """角色名称已被占用。"""


class RoleInUseError(Exception):
    """角色仍被成员使用或属于默认受保护角色。"""


class MemberExistsError(Exception):
    """同一主体已在项目成员中。"""


class AccessValidationError(Exception):
    """权限键、角色或设备输入无效。"""

    def __init__(self, detail: str, *, kind: str = "validation") -> None:
        super().__init__(detail)
        self.detail = detail
        self.kind = kind


@dataclass(frozen=True)
class SubjectFacts:
    """OPA 输入中的主体事实。"""

    subject_id: str
    subject_type: SubjectType
    roles: tuple[str, ...]
    permissions: tuple[Permission, ...]
    all_devices: bool
    device_ids: tuple[str, ...]


@dataclass(frozen=True)
class RoleFacts:
    """角色及其权限键。"""

    id: int
    name: str
    description: str
    is_system: bool
    permissions: tuple[str, ...]


@dataclass(frozen=True)
class MemberFacts:
    """管理台成员视图。"""

    id: int
    subject_type: SubjectType
    subject_id: str
    username: str
    name: str
    role_ids: tuple[int, ...]
    roles: tuple[str, ...]
    all_devices: bool
    device_ids: tuple[str, ...]


def _permission_order(keys: set[str]) -> tuple[str, ...]:
    ordered = [permission.value for permission in Permission if permission.value in keys]
    return tuple(ordered)


def _validated_permission_pairs(permissions: list[str] | tuple[str, ...]) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for key in permissions:
        if key not in PERMISSIONS_BY_KEY:
            msg = f"未知权限：{key}"
            raise AccessValidationError(msg, kind="unknown-permission")
        definition = get_definition(key)
        pair = (definition.resource_type, definition.action)
        if pair not in seen:
            seen.add(pair)
            pairs.append(pair)
    return pairs


def _role_permission_map(session: Session, role_ids: list[int]) -> dict[int, set[str]]:
    mapping: dict[int, set[str]] = {role_id: set() for role_id in role_ids}
    if not role_ids:
        return mapping
    rows = session.execute(
        select(
            ProjectRolePermission.role_id,
            ProjectRolePermission.resource_type,
            ProjectRolePermission.action,
        ).where(ProjectRolePermission.role_id.in_(role_ids))
    ).all()
    for role_id, resource_type, action in rows:
        key = f"{resource_type}:{action}"
        if key in PERMISSIONS_BY_KEY:
            mapping[role_id].add(key)
    return mapping


def load_subject_facts(
    session: Session,
    subject_type: SubjectType,
    subject_id: str,
) -> SubjectFacts:
    """按主体读取角色、权限与设备范围；不存在时返回无权限主体。"""
    member = session.scalar(
        select(ProjectMember).where(
            ProjectMember.subject_type == subject_type,
            ProjectMember.subject_id == subject_id,
        )
    )
    if member is None:
        return SubjectFacts(
            subject_id=subject_id,
            subject_type=subject_type,
            roles=(),
            permissions=(),
            all_devices=False,
            device_ids=(),
        )
    role_rows = session.execute(
        select(ProjectRole.id, ProjectRole.name, ProjectRole.is_system)
        .join(ProjectMemberRole, ProjectMemberRole.role_id == ProjectRole.id)
        .where(ProjectMemberRole.member_id == member.id)
        .order_by(ProjectRole.id)
    ).all()
    permission_keys: set[str] = set()
    for role_id, _name, is_system in role_rows:
        if is_system:
            permission_keys.update(ALL_PERMISSION_KEYS)
        else:
            permission_keys.update(_role_permission_map(session, [role_id]).get(role_id, set()))
    device_ids = tuple(
        session.scalars(
            select(ProjectMemberDevice.device_id)
            .where(ProjectMemberDevice.member_id == member.id)
            .order_by(ProjectMemberDevice.device_id)
        ).all()
    )
    return SubjectFacts(
        subject_id=member.subject_id,
        subject_type=member.subject_type,
        roles=tuple(row[1] for row in role_rows),
        permissions=tuple(get_definition(key).permission for key in _permission_order(permission_keys)),
        all_devices=member.all_devices,
        device_ids=device_ids,
    )


def list_roles(session: Session) -> list[RoleFacts]:
    roles = session.scalars(select(ProjectRole).order_by(ProjectRole.is_system.desc(), ProjectRole.id)).all()
    permission_map = _role_permission_map(session, [role.id for role in roles if not role.is_system])
    return [
        RoleFacts(
            id=role.id,
            name=role.name,
            description=role.description,
            is_system=role.is_system,
            permissions=ALL_PERMISSION_KEYS if role.is_system else _permission_order(permission_map[role.id]),
        )
        for role in roles
    ]


def _get_role(session: Session, role_id: int) -> ProjectRole:
    role = session.get(ProjectRole, role_id)
    if role is None:
        raise RoleNotFoundError
    return role


def _get_member(session: Session, member_id: int) -> ProjectMember:
    member = session.get(ProjectMember, member_id)
    if member is None:
        raise MemberNotFoundError
    return member


def _validated_role_ids(session: Session, role_ids: list[int]) -> list[int]:
    unique_ids = list(dict.fromkeys(role_ids))
    if not unique_ids:
        return []
    existing = set(session.scalars(select(ProjectRole.id).where(ProjectRole.id.in_(unique_ids))).all())
    missing = [role_id for role_id in unique_ids if role_id not in existing]
    if missing:
        msg = f"未知角色：{missing}"
        raise AccessValidationError(msg)
    return unique_ids


def _validated_device_ids(session: Session, device_ids: list[str]) -> list[str]:
    unique_ids = sorted(set(device_ids))
    if not unique_ids:
        return []
    existing = set(session.scalars(select(Device.id).where(Device.id.in_(unique_ids))).all())
    missing = [device_id for device_id in unique_ids if device_id not in existing]
    if missing:
        msg = f"未知设备：{missing}"
        raise AccessValidationError(msg, kind="unknown-device")
    return unique_ids


def _replace_role_permissions(session: Session, role_id: int, permissions: list[str]) -> None:
    pairs = _validated_permission_pairs(permissions)
    session.execute(delete(ProjectRolePermission).where(ProjectRolePermission.role_id == role_id))
    session.flush()
    session.add_all(
        ProjectRolePermission(role_id=role_id, resource_type=resource_type, action=action)
        for resource_type, action in pairs
    )


def create_role(session: Session, *, name: str, description: str, permissions: list[str]) -> RoleFacts:
    clean_name = name.strip()
    if not clean_name:
        msg = "角色名称不能为空"
        raise AccessValidationError(msg)
    if session.scalar(select(ProjectRole.id).where(ProjectRole.name == clean_name)) is not None:
        raise RoleNameTakenError
    _validated_permission_pairs(permissions)
    role = ProjectRole(name=clean_name, description=description.strip())
    session.add(role)
    session.flush()
    _replace_role_permissions(session, role.id, permissions)
    session.commit()
    return _role_facts(session, role)


def _role_facts(session: Session, role: ProjectRole) -> RoleFacts:
    permissions = (
        ALL_PERMISSION_KEYS if role.is_system else _permission_order(_role_permission_map(session, [role.id])[role.id])
    )
    return RoleFacts(
        id=role.id,
        name=role.name,
        description=role.description,
        is_system=role.is_system,
        permissions=permissions,
    )


def update_role(
    session: Session,
    role_id: int,
    *,
    name: str,
    description: str,
    permissions: list[str],
) -> RoleFacts:
    role = _get_role(session, role_id)
    clean_name = name.strip()
    if not clean_name:
        msg = "角色名称不能为空"
        raise AccessValidationError(msg)
    if role.is_system:
        msg = "系统角色不可修改"
        raise AccessValidationError(msg)
    duplicate = session.scalar(select(ProjectRole.id).where(ProjectRole.name == clean_name, ProjectRole.id != role.id))
    if duplicate is not None:
        raise RoleNameTakenError
    _validated_permission_pairs(permissions)
    role.name = clean_name
    role.description = description.strip()
    _replace_role_permissions(session, role.id, permissions)
    session.commit()
    return _role_facts(session, role)


def delete_role(session: Session, role_id: int) -> None:
    role = _get_role(session, role_id)
    if role.is_system:
        msg = "系统角色不可删除"
        raise RoleInUseError(msg)
    assigned = session.scalar(select(ProjectMemberRole.id).where(ProjectMemberRole.role_id == role.id).limit(1))
    if assigned is not None:
        msg = "角色仍被成员使用"
        raise RoleInUseError(msg)
    session.delete(role)
    session.commit()


def list_members(session: Session) -> list[MemberFacts]:
    members = session.scalars(select(ProjectMember).order_by(ProjectMember.id)).all()
    result: list[MemberFacts] = []
    for member in members:
        result.append(_member_facts(session, member))
    return result


def _member_facts(session: Session, member: ProjectMember) -> MemberFacts:
    role_rows = session.execute(
        select(ProjectRole.id, ProjectRole.name)
        .join(ProjectMemberRole, ProjectMemberRole.role_id == ProjectRole.id)
        .where(ProjectMemberRole.member_id == member.id)
        .order_by(ProjectRole.id)
    ).all()
    device_ids = tuple(
        session.scalars(
            select(ProjectMemberDevice.device_id)
            .where(ProjectMemberDevice.member_id == member.id)
            .order_by(ProjectMemberDevice.device_id)
        ).all()
    )
    return MemberFacts(
        id=member.id,
        subject_type=member.subject_type,
        subject_id=member.subject_id,
        username=member.username,
        name=member.name,
        role_ids=tuple(row[0] for row in role_rows),
        roles=tuple(row[1] for row in role_rows),
        all_devices=member.all_devices,
        device_ids=device_ids,
    )


def _system_role_ids(session: Session) -> set[int]:
    return set(session.scalars(select(ProjectRole.id).where(ProjectRole.is_system.is_(True))).all())


def _member_system_role_ids(session: Session, member_id: int, system_role_ids: set[int]) -> set[int]:
    if not system_role_ids:
        return set()
    return set(
        session.scalars(
            select(ProjectMemberRole.role_id).where(
                ProjectMemberRole.member_id == member_id,
                ProjectMemberRole.role_id.in_(system_role_ids),
            )
        ).all()
    )


def _other_system_admin_exists(session: Session, member_id: int, system_role_ids: set[int]) -> bool:
    if not system_role_ids:
        return False
    return (
        session.scalar(
            select(ProjectMemberRole.id)
            .where(
                ProjectMemberRole.member_id != member_id,
                ProjectMemberRole.role_id.in_(system_role_ids),
            )
            .limit(1)
        )
        is not None
    )


def _replace_member_relations(
    session: Session,
    member: ProjectMember,
    *,
    role_ids: list[int],
    all_devices: bool,
    device_ids: list[str],
) -> None:
    valid_role_ids = _validated_role_ids(session, role_ids)
    valid_device_ids = _validated_device_ids(session, device_ids if not all_devices else [])
    system_role_ids = _system_role_ids(session)
    current_system_roles = _member_system_role_ids(session, member.id, system_role_ids)
    next_system_roles = system_role_ids.intersection(valid_role_ids)
    if (
        current_system_roles
        and not next_system_roles
        and not _other_system_admin_exists(session, member.id, system_role_ids)
    ):
        msg = "至少保留一名系统管理员成员"
        raise AccessValidationError(msg)
    session.execute(delete(ProjectMemberRole).where(ProjectMemberRole.member_id == member.id))
    session.execute(delete(ProjectMemberDevice).where(ProjectMemberDevice.member_id == member.id))
    session.flush()
    member.all_devices = all_devices
    session.add_all(ProjectMemberRole(member_id=member.id, role_id=role_id) for role_id in valid_role_ids)
    session.add_all(ProjectMemberDevice(member_id=member.id, device_id=device_id) for device_id in valid_device_ids)


def create_member(
    session: Session,
    *,
    subject_type: SubjectType,
    subject_id: str,
    username: str,
    name: str,
    role_ids: list[int],
    all_devices: bool,
    device_ids: list[str],
) -> MemberFacts:
    clean_subject_id = subject_id.strip()
    clean_username = username.strip()
    if not clean_subject_id or not clean_username:
        msg = "主体标识与用户名不能为空"
        raise AccessValidationError(msg)
    exists = session.scalar(
        select(ProjectMember.id).where(
            ProjectMember.subject_type == subject_type,
            ProjectMember.subject_id == clean_subject_id,
        )
    )
    if exists is not None:
        raise MemberExistsError
    member = ProjectMember(
        subject_type=subject_type,
        subject_id=clean_subject_id,
        username=clean_username,
        name=name.strip(),
        all_devices=all_devices,
    )
    session.add(member)
    session.flush()
    _replace_member_relations(
        session,
        member,
        role_ids=role_ids,
        all_devices=all_devices,
        device_ids=device_ids,
    )
    session.commit()
    return _member_facts(session, member)


def update_member(
    session: Session,
    member_id: int,
    *,
    role_ids: list[int],
    all_devices: bool,
    device_ids: list[str],
) -> MemberFacts:
    member = _get_member(session, member_id)
    _replace_member_relations(
        session,
        member,
        role_ids=role_ids,
        all_devices=all_devices,
        device_ids=device_ids,
    )
    session.commit()
    return _member_facts(session, member)


def delete_member(
    session: Session,
    member_id: int,
    *,
    actor_subject_type: SubjectType | None = None,
    actor_subject_id: str | None = None,
) -> None:
    member = _get_member(session, member_id)
    if (
        actor_subject_id is not None
        and actor_subject_type is not None
        and member.subject_type == actor_subject_type
        and member.subject_id == actor_subject_id
    ):
        msg = "不能删除当前登录成员"
        raise AccessValidationError(msg)
    system_role_ids = _system_role_ids(session)
    if _member_system_role_ids(session, member.id, system_role_ids) and not _other_system_admin_exists(
        session, member.id, system_role_ids
    ):
        msg = "至少保留一名系统管理员成员"
        raise AccessValidationError(msg)
    session.delete(member)
    session.commit()


def sync_member_identity(
    session: Session,
    subject_type: SubjectType,
    subject_id: str,
    username: str,
    name: str,
) -> None:
    """用 Casdoor 登录身份同步已有项目成员的展示资料；非成员不写入任何事实。"""
    member = session.scalar(
        select(ProjectMember).where(
            ProjectMember.subject_type == subject_type,
            ProjectMember.subject_id == subject_id,
        )
    )
    if member is None:
        return
    clean_username = username.strip()
    clean_name = name.strip()
    changed = False
    if clean_username and member.username != clean_username:
        member.username = clean_username
        changed = True
    if clean_name and clean_name != clean_username:
        if member.name != clean_name:
            member.name = clean_name
            changed = True
    elif not member.name and clean_name:
        member.name = clean_name
        changed = True
    if changed:
        session.commit()


def _ensure_admin_role(session: Session) -> ProjectRole:
    """确保内置管理员角色存在、标记为系统角色且不保存权限行。"""
    role = session.scalar(select(ProjectRole).where(ProjectRole.name == ADMIN_ROLE_NAME))
    if role is None:
        role = ProjectRole(name=ADMIN_ROLE_NAME, description="项目管理员", is_system=True)
        session.add(role)
        session.flush()
    role.is_system = True
    session.execute(delete(ProjectRolePermission).where(ProjectRolePermission.role_id == role.id))
    session.flush()
    return role


def ensure_system_roles(session: Session) -> None:
    """启动时确保系统角色存在；权限由目录实时展开，不维护权限快照。"""
    _ensure_admin_role(session)
    session.commit()


def ensure_bootstrap_admin(session: Session, subject_id: str) -> None:
    """按部署配置登记首位管理员；为空时不做任何事。"""
    clean_subject_id = subject_id.strip()
    if not clean_subject_id:
        return
    role = _ensure_admin_role(session)
    member = session.scalar(
        select(ProjectMember).where(
            ProjectMember.subject_type == SubjectType.USER,
            ProjectMember.subject_id == clean_subject_id,
        )
    )
    if member is None:
        member = ProjectMember(
            subject_type=SubjectType.USER,
            subject_id=clean_subject_id,
            username=clean_subject_id,
            name="",
            all_devices=True,
        )
        session.add(member)
        session.flush()
    assigned = session.scalar(
        select(ProjectMemberRole.id).where(
            ProjectMemberRole.member_id == member.id,
            ProjectMemberRole.role_id == role.id,
        )
    )
    if assigned is None:
        session.add(ProjectMemberRole(member_id=member.id, role_id=role.id))
    session.commit()
