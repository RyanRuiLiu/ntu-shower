"""Casdoor `/api/enforce` 权限判定客户端。"""

from __future__ import annotations

import httpx2
import pytest
from tests.fake_idp import (
    ADMIN_ROLE,
    ADMIN_SUBJECT,
    CLIENT_ID,
    CLIENT_SECRET,
    FAKE_IDP,
    ISSUER,
)

from app.modules.auth.authorizer import AuthorizationUnavailableError, CasdoorAuthorizer
from app.modules.auth.permissions import ACTION_SCOPES


def _authorizer(
    *,
    client_id: str = CLIENT_ID,
    client_secret: str = CLIENT_SECRET,
    resource: str = "ntu-shower",
) -> CasdoorAuthorizer:
    return CasdoorAuthorizer(
        issuer=ISSUER,
        client_id=client_id,
        client_secret=client_secret,
        resource=resource,
        transport=httpx2.MockTransport(FAKE_IDP.handle),
    )


def test_admin_role_resolves_every_action_permission() -> None:
    scopes, device_scope = _authorizer().allowed_scopes(ADMIN_SUBJECT)

    assert scopes == ["*"]
    assert device_scope == ["*"]
    requests = FAKE_IDP.enforce_requests
    assert len(requests) == len(ACTION_SCOPES)
    assert {item["permissionId"] for item in requests} == {
        f"ryanliu/{name}"
        for name in (
            "ntu-shower-sessions-write",
            "ntu-shower-devices-read",
            "ntu-shower-devices-photo",
            "ntu-shower-devices-write",
            "ntu-shower-config-read",
            "ntu-shower-config-write",
            "ntu-shower-freelist-read",
            "ntu-shower-freelist-write",
            "ntu-shower-ota-read",
            "ntu-shower-ota-write",
            "ntu-shower-bridge-write",
            "ntu-shower-water-read",
            "ntu-shower-water-write",
            "ntu-shower-jobs-read",
            "ntu-shower-audit-read",
        )
    }
    assert all(item["subject"] == ADMIN_SUBJECT for item in requests)
    assert all(item["resource"] == "ntu-shower" for item in requests)
    assert all(item["auth_ok"] and item["body_ok"] for item in requests)


def test_direct_permission_overrides_missing_role_membership() -> None:
    FAKE_IDP.role_users[ADMIN_ROLE] = set()
    FAKE_IDP.permission_users["sessions:write"].add(ADMIN_SUBJECT)

    scopes, device_scope = _authorizer().allowed_scopes(ADMIN_SUBJECT)

    assert scopes == ["sessions:write"]
    assert device_scope == ["*"]
    assert _authorizer().is_allowed(ADMIN_SUBJECT, "sessions:write") is True
    assert _authorizer().is_allowed(ADMIN_SUBJECT, "config:read") is False


def test_multiple_roles_and_direct_permissions_combine() -> None:
    FAKE_IDP.role_users[ADMIN_ROLE] = set()
    FAKE_IDP.role_users["operator-a"] = {ADMIN_SUBJECT}
    FAKE_IDP.role_users["observer-b"] = {ADMIN_SUBJECT}
    FAKE_IDP.permission_roles["sessions:write"].add("operator-a")
    FAKE_IDP.permission_roles["water:read"].add("observer-b")
    FAKE_IDP.permission_users["water:write"].add(ADMIN_SUBJECT)

    scopes, device_scope = _authorizer().allowed_scopes(ADMIN_SUBJECT)

    assert scopes == ["sessions:write", "water:read", "water:write"]
    assert device_scope == ["*"]


def test_invalid_subject_or_scope_is_denied_without_calling_casdoor() -> None:
    authorizer = _authorizer()

    assert authorizer.is_allowed("no-slash", "sessions:write") is False
    assert authorizer.is_allowed("ryanliu/user/extra", "sessions:write") is False
    assert authorizer.is_allowed("", "sessions:write") is False
    assert authorizer.is_allowed(ADMIN_SUBJECT, "*") is False
    assert authorizer.is_allowed(ADMIN_SUBJECT, "unknown:scope") is False
    assert authorizer.allowed_scopes("invalid-subject") == ([], [])
    assert FAKE_IDP.enforce_requests == []


def test_project_resource_isolation_denies_cross_project_enforcement() -> None:
    scopes, device_scope = _authorizer(resource="other-project").allowed_scopes(ADMIN_SUBJECT)

    assert scopes == []
    assert device_scope == []
    assert all(item["resource"] == "other-project" for item in FAKE_IDP.enforce_requests)


def test_wrong_client_credentials_fail_closed() -> None:
    with pytest.raises(AuthorizationUnavailableError):
        _authorizer(client_secret="wrong-secret").is_allowed(ADMIN_SUBJECT, "sessions:write")


def test_missing_project_permission_fails_closed() -> None:
    with pytest.raises(AuthorizationUnavailableError):
        _authorizer().is_allowed("other-org/user", "sessions:write")


@pytest.mark.parametrize("mode", ["http-503", "status-error", "malformed-data"])
def test_enforce_failures_raise_unavailable(mode: str) -> None:
    if mode == "http-503":
        FAKE_IDP.enforce_status = 503
    elif mode == "status-error":
        FAKE_IDP.enforce_error = True
    else:
        FAKE_IDP.enforce_malformed = True

    with pytest.raises(AuthorizationUnavailableError):
        _authorizer().allowed_scopes(ADMIN_SUBJECT)
