"""项目成员与权限管理 API：权限目录、角色、成员、设备范围与 Casdoor 用户目录。"""

from __future__ import annotations

from collections.abc import Callable
from urllib.parse import parse_qsl, urlsplit

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from tests import identity
from tests.fake_idp import FAKE_IDP, FAKE_OPA, subject_for

from app.modules.auth.permissions import ALL_PERMISSIONS


def _roles(client: TestClient, headers: dict[str, str]) -> list[dict]:
    response = client.get("/api/v1/auth/roles", headers=headers)
    assert response.status_code == 200
    return response.json()


def _members(client: TestClient, headers: dict[str, str]) -> list[dict]:
    response = client.get("/api/v1/auth/members", headers=headers)
    assert response.status_code == 200
    return response.json()


def test_permissions_catalog_requires_access_read(client: TestClient) -> None:
    unauth = client.get("/api/v1/auth/permissions")
    assert unauth.status_code == 401

    headers = identity.issue_headers("no-access", ["device:read"], {"all_devices": True, "device_ids": []})
    denied = client.get("/api/v1/auth/permissions", headers=headers)
    assert denied.status_code == 403
    assert denied.json()["type"].endswith("/problems/insufficient-scope")

    admin = identity.issue_headers("access-admin", ["access:read"], {"all_devices": True, "device_ids": []})
    allowed = client.get("/api/v1/auth/permissions", headers=admin)
    assert allowed.status_code == 200
    catalog = allowed.json()
    assert [item["key"] for item in catalog] == [permission.value for permission in ALL_PERMISSIONS]
    assert all(item["label"] and item["resource_type"] and item["action"] for item in catalog)


def test_roles_lifecycle_and_conflict_mapping(client: TestClient, admin_headers: dict[str, str]) -> None:
    initial = _roles(client, admin_headers)
    admin_role = next(role for role in initial if role["name"] == "admin")
    assert admin_role["is_system"] is True
    assert admin_role["permissions"] == [permission.value for permission in ALL_PERMISSIONS]

    created = client.post(
        "/api/v1/auth/roles",
        headers=admin_headers,
        json={"name": " 运维值班 ", "description": " 值班操作员 ", "permissions": ["water:read", "device:read"]},
    )
    assert created.status_code == 200
    role = created.json()
    assert role["name"] == "运维值班"
    assert role["is_system"] is False
    assert role["description"] == "值班操作员"
    assert role["permissions"] == ["device:read", "water:read"]

    duplicate = client.post(
        "/api/v1/auth/roles",
        headers=admin_headers,
        json={"name": "运维值班", "description": "", "permissions": []},
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["type"].endswith("/problems/role-name-taken")

    unknown_permission = client.post(
        "/api/v1/auth/roles",
        headers=admin_headers,
        json={"name": "坏角色", "description": "", "permissions": ["unknown:permission"]},
    )
    assert unknown_permission.status_code == 422
    assert unknown_permission.json()["type"].endswith("/problems/unknown-permission")

    updated = client.put(
        f"/api/v1/auth/roles/{role['id']}",
        headers=admin_headers,
        json={"name": "运维值班", "description": "只读水控", "permissions": ["water:read"]},
    )
    assert updated.status_code == 200
    assert updated.json()["permissions"] == ["water:read"]

    rename_admin = client.put(
        f"/api/v1/auth/roles/{admin_role['id']}",
        headers=admin_headers,
        json={"name": "superadmin", "description": "", "permissions": ["device:read"]},
    )
    assert rename_admin.status_code == 422
    assert rename_admin.json()["type"].endswith("/problems/validation-failed")

    reduce_admin = client.put(
        f"/api/v1/auth/roles/{admin_role['id']}",
        headers=admin_headers,
        json={
            "name": "admin",
            "description": "项目管理员",
            "permissions": [permission.value for permission in ALL_PERMISSIONS if permission.value != "access:write"],
        },
    )
    assert reduce_admin.status_code == 422
    assert reduce_admin.json()["type"].endswith("/problems/validation-failed")

    delete_admin = client.delete(f"/api/v1/auth/roles/{admin_role['id']}", headers=admin_headers)
    assert delete_admin.status_code == 409
    assert delete_admin.json()["type"].endswith("/problems/role-in-use")

    missing = client.put(
        "/api/v1/auth/roles/9999",
        headers=admin_headers,
        json={"name": "missing", "description": "", "permissions": []},
    )
    assert missing.status_code == 404
    assert missing.json()["type"].endswith("/problems/role-not-found")

    deleted = client.delete(f"/api/v1/auth/roles/{role['id']}", headers=admin_headers)
    assert deleted.status_code == 204
    assert all(item["id"] != role["id"] for item in _roles(client, admin_headers))

    blank_create = client.post(
        "/api/v1/auth/roles",
        headers=admin_headers,
        json={"name": "  ", "description": "", "permissions": []},
    )
    assert blank_create.status_code == 422
    assert blank_create.json()["type"].endswith("/problems/validation-failed")

    duplicate_permission = client.post(
        "/api/v1/auth/roles",
        headers=admin_headers,
        json={"name": "去重角色", "description": "", "permissions": ["water:read", "water:read"]},
    )
    assert duplicate_permission.status_code == 200
    assert duplicate_permission.json()["permissions"] == ["water:read"]

    duplicate_rename = client.put(
        f"/api/v1/auth/roles/{duplicate_permission.json()['id']}",
        headers=admin_headers,
        json={"name": "admin", "description": "", "permissions": []},
    )
    assert duplicate_rename.status_code == 409
    assert duplicate_rename.json()["type"].endswith("/problems/role-name-taken")

    blank_update = client.put(
        f"/api/v1/auth/roles/{duplicate_permission.json()['id']}",
        headers=admin_headers,
        json={"name": " ", "description": "", "permissions": []},
    )
    assert blank_update.status_code == 422
    assert blank_update.json()["type"].endswith("/problems/validation-failed")


def test_members_lifecycle_device_scope_and_permission_effect(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    from tests.device_link import register_device_raw

    register_device_raw("dev-member-1")
    register_device_raw("dev-member-2")
    role_response = client.post(
        "/api/v1/auth/roles",
        headers=admin_headers,
        json={"name": "设备观察员", "description": "", "permissions": ["device:read", "config:read"]},
    )
    role = role_response.json()

    created = client.post(
        "/api/v1/auth/members",
        headers=admin_headers,
        json={
            "subject_type": "user",
            "subject_id": subject_for("observer"),
            "username": "observer",
            "name": "观察员",
            "role_ids": [role["id"]],
            "device_scope": {"all_devices": False, "device_ids": ["dev-member-2", "dev-member-1", "dev-member-1"]},
        },
    )
    assert created.status_code == 200
    member = created.json()
    assert member["subject_type"] == "user"
    assert member["roles"] == ["设备观察员"]
    assert member["role_ids"] == [role["id"]]
    assert member["all_devices"] is False
    assert member["device_ids"] == ["dev-member-1", "dev-member-2"]

    duplicate = client.post(
        "/api/v1/auth/members",
        headers=admin_headers,
        json={
            "subject_type": "user",
            "subject_id": subject_for("observer"),
            "username": "observer",
            "role_ids": [],
            "device_scope": {"all_devices": True, "device_ids": []},
        },
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["type"].endswith("/problems/member-exists")

    missing_scope = client.post(
        "/api/v1/auth/members",
        headers=admin_headers,
        json={
            "subject_type": "user",
            "subject_id": subject_for("no-scope"),
            "username": "no-scope",
            "role_ids": [],
        },
    )
    assert missing_scope.status_code == 422

    unknown_role = client.post(
        "/api/v1/auth/members",
        headers=admin_headers,
        json={
            "subject_type": "user",
            "subject_id": subject_for("other"),
            "username": "other",
            "role_ids": [9999],
            "device_scope": {"all_devices": True, "device_ids": []},
        },
    )
    assert unknown_role.status_code == 422
    assert unknown_role.json()["type"].endswith("/problems/validation-failed")

    unknown_device = client.put(
        f"/api/v1/auth/members/{member['id']}",
        headers=admin_headers,
        json={"role_ids": [role["id"]], "device_scope": {"all_devices": False, "device_ids": ["ghost-device"]}},
    )
    assert unknown_device.status_code == 422
    assert unknown_device.json()["type"].endswith("/problems/unknown-device")

    token = FAKE_IDP.access_token("observer", subject=subject_for("observer"))
    me_before = client.get("/api/v1/auth/me", headers=identity.bearer(token)).json()
    assert me_before["permissions"] == ["device:read", "config:read"]
    assert me_before["device_scope"] == {"all_devices": False, "device_ids": ["dev-member-1", "dev-member-2"]}

    updated = client.put(
        f"/api/v1/auth/members/{member['id']}",
        headers=admin_headers,
        json={"role_ids": [role["id"]], "device_scope": {"all_devices": True, "device_ids": []}},
    )
    assert updated.status_code == 200
    updated_member = updated.json()
    assert updated_member["all_devices"] is True
    assert updated_member["device_ids"] == []

    me_after = client.get("/api/v1/auth/me", headers=identity.bearer(token)).json()
    assert me_after["permissions"] == ["device:read", "config:read"]
    assert me_after["device_scope"] == {"all_devices": True, "device_ids": []}

    role_updated = client.put(
        f"/api/v1/auth/roles/{role['id']}",
        headers=admin_headers,
        json={"name": "设备观察员", "description": "", "permissions": ["water:read"]},
    )
    assert role_updated.status_code == 200
    me_role_changed = client.get("/api/v1/auth/me", headers=identity.bearer(token)).json()
    assert me_role_changed["permissions"] == ["water:read"]

    role_in_use = client.delete(f"/api/v1/auth/roles/{role['id']}", headers=admin_headers)
    assert role_in_use.status_code == 409
    assert role_in_use.json()["type"].endswith("/problems/role-in-use")

    deleted = client.delete(f"/api/v1/auth/members/{member['id']}", headers=admin_headers)
    assert deleted.status_code == 204
    assert all(item["id"] != member["id"] for item in _members(client, admin_headers))

    missing = client.delete(f"/api/v1/auth/members/{member['id']}", headers=admin_headers)
    assert missing.status_code == 404
    assert missing.json()["type"].endswith("/problems/member-not-found")

    blank_member = client.post(
        "/api/v1/auth/members",
        headers=admin_headers,
        json={
            "subject_type": "user",
            "subject_id": " ",
            "username": "blank-subject",
            "role_ids": [],
            "device_scope": {"all_devices": True, "device_ids": []},
        },
    )
    assert blank_member.status_code == 422
    assert blank_member.json()["type"].endswith("/problems/validation-failed")


def test_application_subject_member_can_be_registered(client: TestClient, admin_headers: dict[str, str]) -> None:
    created = client.post(
        "/api/v1/auth/members",
        headers=admin_headers,
        json={
            "subject_type": "application",
            "subject_id": "external-client-id",
            "username": "external-client",
            "name": "外部调用方",
            "role_ids": [],
            "device_scope": {"all_devices": True, "device_ids": []},
        },
    )
    assert created.status_code == 200
    body = created.json()
    assert body["subject_type"] == "application"
    assert body["subject_id"] == "external-client-id"
    assert body["roles"] == []


def test_read_only_access_operator_cannot_mutate(client: TestClient, admin_headers: dict[str, str]) -> None:
    reader = identity.issue_headers("access-reader", ["access:read"], {"all_devices": True, "device_ids": []})

    assert client.get("/api/v1/auth/roles", headers=reader).status_code == 200
    assert client.get("/api/v1/auth/members", headers=reader).status_code == 200
    assert client.get("/api/v1/auth/permissions", headers=reader).status_code == 200

    denied = client.post(
        "/api/v1/auth/roles",
        headers=reader,
        json={"name": "reader-created", "description": "", "permissions": []},
    )
    assert denied.status_code == 403
    assert denied.json()["type"].endswith("/problems/insufficient-scope")
    assert all(role["name"] != "reader-created" for role in _roles(client, admin_headers))


def test_directory_search_uses_casdoor_and_filters_keyword(client: TestClient, admin_headers: dict[str, str]) -> None:
    response = client.get("/api/v1/auth/users", params={"keyword": "ops"}, headers=admin_headers)

    assert response.status_code == 200
    users = response.json()
    assert users == [{"id": subject_for("ops-user"), "username": "ops-user", "name": "运维用户"}]
    queries = FAKE_IDP.directory_queries[-3:]
    assert [query["field"] for query in queries] == ["name", "displayName", "email"]
    for query in queries:
        assert query["owner"] == "ryanliu"
        assert query["p"] == "1"
        assert query["pageSize"] == "20"
        assert query["value"] == "ops"
        assert "keyword" not in query
        assert "page" not in query

    display = client.get("/api/v1/auth/users", params={"keyword": "运维"}, headers=admin_headers)
    assert display.status_code == 200
    assert display.json() == [{"id": subject_for("ops-user"), "username": "ops-user", "name": "运维用户"}]

    hits_before = FAKE_IDP.directory_hits
    empty = client.get("/api/v1/auth/users", params={"keyword": "  "}, headers=admin_headers)
    assert empty.status_code == 200
    assert empty.json() == []
    assert FAKE_IDP.directory_hits == hits_before


def test_directory_failure_maps_to_auth_unavailable(client: TestClient, admin_headers: dict[str, str]) -> None:
    FAKE_IDP.directory_status = 503

    response = client.get("/api/v1/auth/users", params={"keyword": "ryan"}, headers=admin_headers)

    assert response.status_code == 503
    assert response.json()["type"].endswith("/problems/auth-unavailable")


def test_directory_client_validates_configuration_and_payload() -> None:
    from app.modules.auth.directory import CasdoorDirectory, DirectoryUnavailableError

    def directory(
        handler: Callable[[httpx2.Request], httpx2.Response], *, organization: str = "ryanliu"
    ) -> CasdoorDirectory:
        return CasdoorDirectory(
            issuer="https://auth.example.test",
            client_id="client",
            client_secret="secret",
            organization=organization,
            transport=httpx2.MockTransport(handler),
        )

    incomplete = directory(lambda _request: httpx2.Response(200), organization="")
    with pytest.raises(DirectoryUnavailableError, match="配置不完整"):
        incomplete.search_users("ryan")

    with pytest.raises(DirectoryUnavailableError, match="不是 JSON 对象"):
        directory(lambda _request: httpx2.Response(200, json=[])).search_users("ryan")

    with pytest.raises(DirectoryUnavailableError, match="目录拒绝访问"):
        directory(lambda _request: httpx2.Response(200, json={"status": "error", "msg": "目录拒绝访问"})).search_users(
            "ryan"
        )

    requested_fields: list[str] = []

    def payload_handler(request: httpx2.Request) -> httpx2.Response:
        query = dict(parse_qsl(urlsplit(str(request.url)).query))
        requested_fields.append(query.get("field", ""))
        assert query["p"] == "1"
        assert query["pageSize"] == "20"
        assert query["value"] == "op"
        payload = {
            "status": "ok",
            "data": [
                None,
                {"id": "user-1", "name": "ops"},
                {"id": "", "name": "missing-id"},
                {"id": "user-2", "name": "two", "displayName": ""},
            ],
        }
        return httpx2.Response(200, json=payload)

    users = directory(payload_handler).search_users("op")
    assert requested_fields == ["name", "displayName", "email"]
    assert [(user.id, user.username, user.name) for user in users] == [
        ("user-1", "ops", "ops"),
        ("user-2", "two", "two"),
    ]


def test_access_writes_fail_closed_when_opa_unavailable(client: TestClient, admin_headers: dict[str, str]) -> None:
    FAKE_OPA.status = 503

    response = client.post(
        "/api/v1/auth/roles",
        headers=admin_headers,
        json={"name": "should-not-exist", "description": "", "permissions": []},
    )

    assert response.status_code == 503
    assert response.json()["type"].endswith("/problems/auth-unavailable")
    FAKE_OPA.status = 200
    assert all(role["name"] != "should-not-exist" for role in _roles(client, admin_headers))


def test_ensure_bootstrap_admin_creates_idempotent_admin(fresh_db: str) -> None:
    from app.core.config import settings
    from app.db.session import Database
    from app.modules.auth import access
    from app.modules.auth.models import (
        ProjectMember,
        ProjectMemberDevice,
        ProjectMemberRole,
        ProjectRole,
        ProjectRolePermission,
        SubjectType,
    )
    from app.modules.auth.permissions import ALL_PERMISSIONS

    _ = fresh_db
    subject = subject_for("bootstrap-admin")
    database = Database(settings.effective_database_url)
    try:
        with database.new_session() as session:
            session.execute(delete(ProjectMemberDevice))
            session.execute(delete(ProjectMemberRole))
            session.execute(delete(ProjectMember))
            session.execute(delete(ProjectRolePermission))
            session.execute(delete(ProjectRole))
            session.commit()

            access.ensure_bootstrap_admin(session, "")
            assert access.list_members(session) == []

            access.ensure_bootstrap_admin(session, subject)
            access.ensure_bootstrap_admin(session, subject)

            members = access.list_members(session)
            assert len(members) == 1
            assert members[0].subject_type is SubjectType.USER
            assert members[0].subject_id == subject
            assert members[0].username == subject
            assert members[0].roles == ("admin",)
            assert members[0].all_devices is True
            assert members[0].device_ids == ()
            facts = access.load_subject_facts(session, SubjectType.USER, subject)
            assert facts is not None
            assert facts.permissions == tuple(permission.value for permission in ALL_PERMISSIONS)
            admin_role = session.scalar(select(ProjectRole).where(ProjectRole.name == "admin"))
            assert admin_role is not None
            assert admin_role.is_system is True
            assert (
                session.scalar(
                    select(ProjectRolePermission.id).where(ProjectRolePermission.role_id == admin_role.id).limit(1)
                )
                is None
            )
    finally:
        database.dispose()


def test_admin_headers_seed_all_device_access(client: TestClient, admin_headers: dict[str, str]) -> None:
    me = client.get("/api/v1/auth/me", headers=admin_headers).json()
    assert me["subject"] == subject_for("admin")
    assert me["device_scope"] == {"all_devices": True, "device_ids": []}
    assert me["permissions"] == [permission.value for permission in ALL_PERMISSIONS]


def test_cannot_delete_current_member(client: TestClient, admin_headers: dict[str, str]) -> None:
    me = client.get("/api/v1/auth/me", headers=admin_headers).json()
    current = next(
        member
        for member in _members(client, admin_headers)
        if member["subject_type"] == me["subject_type"] and member["subject_id"] == me["subject"]
    )

    response = client.delete(f"/api/v1/auth/members/{current['id']}", headers=admin_headers)

    assert response.status_code == 422
    assert response.json()["detail"] == "不能删除当前登录成员"
    assert any(member["id"] == current["id"] for member in _members(client, admin_headers))


def test_last_system_admin_cannot_be_deleted_or_demoted(client: TestClient, admin_headers: dict[str, str]) -> None:
    admin_role = next(role for role in _roles(client, admin_headers) if role["is_system"])

    def create_system_admin(username: str) -> dict:
        response = client.post(
            "/api/v1/auth/members",
            headers=admin_headers,
            json={
                "subject_type": "user",
                "subject_id": subject_for(username),
                "username": username,
                "name": username,
                "role_ids": [admin_role["id"]],
                "device_scope": {"all_devices": True, "device_ids": []},
            },
        )
        assert response.status_code == 200
        return response.json()

    first = create_system_admin("sys-admin-1")

    demote = client.put(
        f"/api/v1/auth/members/{first['id']}",
        headers=admin_headers,
        json={"role_ids": [], "device_scope": {"all_devices": True, "device_ids": []}},
    )
    assert demote.status_code == 422
    assert demote.json()["detail"] == "至少保留一名系统管理员成员"

    delete = client.delete(f"/api/v1/auth/members/{first['id']}", headers=admin_headers)
    assert delete.status_code == 422
    assert delete.json()["detail"] == "至少保留一名系统管理员成员"

    second = create_system_admin("sys-admin-2")
    deleted_first = client.delete(f"/api/v1/auth/members/{first['id']}", headers=admin_headers)
    assert deleted_first.status_code == 204

    delete_last = client.delete(f"/api/v1/auth/members/{second['id']}", headers=admin_headers)
    assert delete_last.status_code == 422
    assert delete_last.json()["detail"] == "至少保留一名系统管理员成员"

    remaining = _members(client, admin_headers)
    assert any(member["id"] == second["id"] for member in remaining)
    assert all(role["name"] == "admin" for role in _roles(client, admin_headers) if role["is_system"])
    assert _roles(client, admin_headers)[0]["is_system"] is True
