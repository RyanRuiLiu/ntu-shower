"""管理台 OIDC 登录、注销、后端注销端点与设备接入令牌。"""

from __future__ import annotations

import json
import time
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from starlette.websockets import WebSocketDisconnect
from tests import frames, identity
from tests.fake_idp import (
    ADMIN_SUBJECT,
    CALLBACK_URI,
    CLIENT_ID,
    FAKE_IDP,
    FAKE_OPA,
    ISSUER,
    LOGOUT_EVENT,
    POST_LOGOUT_URI,
)

from app.core.config import settings
from app.db.base import utcnow
from app.db.session import Database
from app.modules.auth import oidc
from app.modules.auth.models import LogoutTokenJti, WebSession
from app.modules.auth.oidc import OIDC_TX_COOKIE_NAME, SESSION_COOKIE_NAME
from app.modules.auth.permissions import ALL_PERMISSIONS
from app.modules.device import crud as devices

USER = "ryan"

ALL_PERMISSION_KEYS = [permission.value for permission in ALL_PERMISSIONS]


def _login(client: TestClient, next_path: str | None = None) -> tuple[str, dict[str, str], object]:
    params = {"next": next_path} if next_path is not None else None
    start = client.get("/api/v1/auth/login", params=params, follow_redirects=False)
    assert start.status_code == 302, start.text
    location = start.headers["location"]
    code, state = FAKE_IDP.authorize_from_redirect(location)
    callback = client.get("/api/v1/auth/callback", params={"code": code, "state": state}, follow_redirects=False)
    return location, dict(parse_qs(urlsplit(location).query)), callback


def _logs() -> list[LogoutTokenJti]:
    database = Database(settings.effective_database_url)
    try:
        with database.new_session() as session:
            return list(session.scalars(select(LogoutTokenJti)).all())
    finally:
        database.dispose()


def _sessions() -> list[WebSession]:
    database = Database(settings.effective_database_url)
    try:
        with database.new_session() as session:
            return list(session.scalars(select(WebSession)).all())
    finally:
        database.dispose()


def test_login_redirects_to_casdoor_with_pkce(client: TestClient, fresh_db: str) -> None:
    resp = client.get("/api/v1/auth/login", follow_redirects=False)

    assert resp.status_code == 302
    location = resp.headers["location"]
    assert location.startswith(f"{ISSUER}/login/oauth/authorize?")
    query = dict(parse_qs(urlsplit(location).query))
    assert query["response_type"] == ["code"]
    assert query["client_id"] == [CLIENT_ID]
    assert query["redirect_uri"] == [CALLBACK_URI]
    assert query["scope"] == ["openid profile"]
    assert query["code_challenge_method"] == ["S256"]
    assert len(query["code_challenge"][0]) == 43
    assert query["state"] != query["nonce"]
    assert resp.cookies.get(SESSION_COOKIE_NAME) is None
    assert resp.cookies.get(OIDC_TX_COOKIE_NAME)
    assert OIDC_TX_COOKIE_NAME.startswith("__Host-")
    tx_cookie = next(
        value for value in resp.headers.get_list("set-cookie") if value.startswith(f"{OIDC_TX_COOKIE_NAME}=")
    )
    tx_cookie_lower = tx_cookie.lower()
    assert "httponly" in tx_cookie_lower
    assert "samesite=lax" in tx_cookie_lower
    assert "path=/" in tx_cookie_lower
    assert "secure" in tx_cookie_lower
    assert "domain=" not in tx_cookie_lower


def test_callback_completes_login_and_creates_server_session(client: TestClient, fresh_db: str) -> None:
    identity.seed_admin(USER, display_name="Ryan Liu")
    _location, query, callback = _login(client, "/#/devices")

    assert callback.status_code == 302
    assert callback.headers["location"] == "/#/devices"
    session_cookie = callback.cookies.get(SESSION_COOKIE_NAME)
    assert session_cookie
    set_cookie = next(
        value for value in callback.headers.get_list("set-cookie") if value.startswith(f"{SESSION_COOKIE_NAME}=")
    )
    assert SESSION_COOKIE_NAME.startswith("__Host-")
    assert "HttpOnly" in set_cookie
    assert "SameSite=lax" in set_cookie
    assert "Path=/" in set_cookie
    assert f"Max-Age={settings.session_absolute_s}" in set_cookie
    assert "Secure" in set_cookie
    assert "Domain=" not in set_cookie

    rows = _sessions()
    assert len(rows) == 1
    assert rows[0].token_hash != session_cookie
    assert len(rows[0].token_hash) == 64
    assert rows[0].subject == ADMIN_SUBJECT
    assert rows[0].client_id == CLIENT_ID
    assert rows[0].sid == "sid-test-001"
    assert not hasattr(rows[0], "groups")
    assert session_cookie not in {rows[0].token_hash, rows[0].id_token}
    assert query["nonce"]

    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200
    body = me.json()
    assert body == {
        "subject": ADMIN_SUBJECT,
        "subject_type": "user",
        "username": "ryan",
        "name": "Ryan Liu",
        "roles": ["admin"],
        "permissions": ALL_PERMISSION_KEYS,
        "device_scope": {"all_devices": True, "device_ids": []},
        "client_id": CLIENT_ID,
    }


def test_me_maps_casdoor_access_token_claims(client: TestClient, fresh_db: str) -> None:
    identity.seed_admin(USER, display_name="Ryan")
    token = FAKE_IDP.access_token(
        USER,
        overrides={"preferred_username": None, "name": "ryan", "displayName": "Ryan"},
    )

    me = client.get("/api/v1/auth/me", headers=identity.bearer(token))

    assert me.status_code == 200
    body = me.json()
    assert body["subject"] == ADMIN_SUBJECT
    assert body["subject_type"] == "user"
    assert body["username"] == "ryan"
    assert body["name"] == "Ryan"


def test_callback_maps_casdoor_id_token_profile_claims(client: TestClient, fresh_db: str) -> None:
    identity.seed_admin(USER, display_name="ryan")
    FAKE_IDP.user = {
        "sub": ADMIN_SUBJECT,
        "name": "ryan",
        "displayName": "Ryan",
        "sid": "sid-test-001",
        "groups": ["normal-user"],
    }

    _, _, callback = _login(client)

    assert callback.status_code == 302
    rows = _sessions()
    assert len(rows) == 1
    assert rows[0].username == "ryan"
    assert rows[0].name == "Ryan"
    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["username"] == "ryan"
    assert me.json()["name"] == "Ryan"
    assert me.json()["subject"] == ADMIN_SUBJECT


def test_callback_without_project_membership_ignores_group_claims(client: TestClient, fresh_db: str) -> None:
    FAKE_IDP.user = {
        **FAKE_IDP.user,
        "groups": ["normal-user", "unrelated-project-group"],
    }

    _, _, callback = _login(client)

    assert callback.status_code == 302
    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json() == {
        "subject": ADMIN_SUBJECT,
        "subject_type": "user",
        "username": "ryan",
        "name": "Ryan Liu",
        "roles": [],
        "permissions": [],
        "device_scope": {"all_devices": False, "device_ids": []},
        "client_id": CLIENT_ID,
    }
    assert client.get("/api/v1/devices").status_code == 200
    denied = client.get("/api/v1/config")
    assert denied.status_code == 403
    assert denied.json()["type"].endswith("/problems/insufficient-scope")


def test_callback_project_permission_grants_single_action(client: TestClient, fresh_db: str) -> None:
    identity.seed_member(USER, ["session:write"], {"all_devices": True, "device_ids": []})

    _, _, callback = _login(client)

    assert callback.status_code == 302
    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200
    body = me.json()
    assert body["permissions"] == ["session:write"]
    assert body["device_scope"] == {"all_devices": True, "device_ids": []}
    assert client.get("/api/v1/devices").status_code == 200
    denied = client.get("/api/v1/config")
    assert denied.status_code == 403
    assert denied.json()["type"].endswith("/problems/insufficient-scope")


def test_callback_combines_multiple_project_roles_in_catalog_order(client: TestClient, fresh_db: str) -> None:
    identity.seed_member_roles(
        USER,
        [
            ("sessions-operator", ["session:write"]),
            ("water-observer", ["water:read", "water:write"]),
        ],
        {"all_devices": True, "device_ids": []},
    )

    _, _, callback = _login(client)

    assert callback.status_code == 302
    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200
    body = me.json()
    assert body["roles"] == ["sessions-operator", "water-observer"]
    assert body["permissions"] == ["session:write", "water:read", "water:write"]
    assert body["device_scope"] == {"all_devices": True, "device_ids": []}


def test_session_permission_changes_apply_without_relogin(client: TestClient, fresh_db: str) -> None:
    identity.seed_admin(USER)
    _login(client)
    assert client.get("/api/v1/auth/me").json()["permissions"] == ALL_PERMISSION_KEYS
    assert client.get("/api/v1/config").status_code == 200

    identity.remove_member(USER)
    assert client.get("/api/v1/auth/me").json()["permissions"] == []
    assert client.get("/api/v1/config").status_code == 403

    identity.seed_member(USER, ["config:read"], {"all_devices": True, "device_ids": []})
    assert client.get("/api/v1/auth/me").json()["permissions"] == ["config:read"]
    assert client.get("/api/v1/config").status_code == 200


def test_session_authorization_sends_project_facts_to_opa(client: TestClient, fresh_db: str) -> None:
    identity.seed_admin(USER)
    _login(client)
    FAKE_OPA.requests.clear()

    config = client.get("/api/v1/config")

    assert config.status_code == 200
    assert len(FAKE_OPA.requests) == 1
    input_doc = FAKE_OPA.requests[0]["input"]
    assert input_doc["subject"]["id"] == ADMIN_SUBJECT
    assert input_doc["subject"]["type"] == "user"
    assert input_doc["subject"]["roles"] == ["admin"]
    assert input_doc["subject"]["device_scope"] == {"all_devices": True, "device_ids": []}
    assert input_doc["resource"] == {"type": "config", "scope": "fleet"}
    assert input_doc["action"] == "read"


def test_session_fails_closed_when_opa_is_unavailable(client: TestClient, fresh_db: str) -> None:
    identity.seed_admin(USER)
    _login(client)

    FAKE_OPA.status = 503
    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200

    config = client.get("/api/v1/config")
    assert config.status_code == 503
    assert config.json()["type"].endswith("/problems/auth-unavailable")


def test_me_fails_closed_on_invalid_opa_response(client: TestClient, fresh_db: str) -> None:
    identity.seed_admin(USER)
    _login(client)
    FAKE_OPA.malformed = True

    response = client.get("/api/v1/config")

    assert response.status_code == 503
    assert response.json()["type"].endswith("/problems/auth-unavailable")


def test_callback_derives_identity_when_profile_claims_are_absent(client: TestClient, fresh_db: str) -> None:
    FAKE_IDP.user = {"sub": "ryanliu/fallback-user", "sid": ""}

    _, _, callback = _login(client)

    assert callback.status_code == 302
    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["username"] == "fallback-user"
    assert me.json()["name"] == "fallback-user"


def test_callback_syncs_existing_member_identity(client: TestClient, fresh_db: str) -> None:
    from app.core.config import settings
    from app.db.session import Database
    from app.modules.auth import access
    from app.modules.auth.models import SubjectType

    database = Database(settings.effective_database_url)
    try:
        with database.new_session() as session:
            access.create_member(
                session,
                subject_type=SubjectType.USER,
                subject_id=ADMIN_SUBJECT,
                username=ADMIN_SUBJECT,
                name="",
                role_ids=[],
                all_devices=True,
                device_ids=[],
            )
    finally:
        database.dispose()

    _, _, callback = _login(client)

    assert callback.status_code == 302
    database = Database(settings.effective_database_url)
    try:
        with database.new_session() as session:
            member = next(item for item in access.list_members(session) if item.subject_id == ADMIN_SUBJECT)
            assert member.username == "ryan"
            assert member.name == "Ryan Liu"
    finally:
        database.dispose()


def test_callback_does_not_overwrite_display_name_with_username(client: TestClient, fresh_db: str) -> None:
    from app.core.config import settings
    from app.db.session import Database
    from app.modules.auth import access
    from app.modules.auth.models import SubjectType

    database = Database(settings.effective_database_url)
    try:
        with database.new_session() as session:
            access.create_member(
                session,
                subject_type=SubjectType.USER,
                subject_id=ADMIN_SUBJECT,
                username=ADMIN_SUBJECT,
                name="Ryan Liu",
                role_ids=[],
                all_devices=True,
                device_ids=[],
            )
    finally:
        database.dispose()
    FAKE_IDP.user = {**FAKE_IDP.user, "preferred_username": "ryan", "name": "ryan"}

    _, _, callback = _login(client)

    assert callback.status_code == 302
    database = Database(settings.effective_database_url)
    try:
        with database.new_session() as session:
            member = next(item for item in access.list_members(session) if item.subject_id == ADMIN_SUBJECT)
            assert member.username == "ryan"
            assert member.name == "Ryan Liu"
    finally:
        database.dispose()


def test_callback_always_sets_secure_host_prefix_cookie(
    client: TestClient, fresh_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "public_base_url", "http://shower.example.test")

    _, _, callback = _login(client)

    assert callback.status_code == 302
    set_cookie = next(
        value for value in callback.headers.get_list("set-cookie") if value.startswith(f"{SESSION_COOKIE_NAME}=")
    )
    assert "Secure" in set_cookie
    assert "Path=/" in set_cookie
    assert "Domain=" not in set_cookie


def test_callback_rejects_external_or_malformed_next(client: TestClient, fresh_db: str) -> None:
    for unsafe in ("https://evil.example/path", "//evil.example", "/\\evil.example", "relative"):
        client.cookies.clear()
        _, _, callback = _login(client, unsafe)
        assert callback.status_code == 302
        assert callback.headers["location"] == "/"


def test_callback_without_transaction_cookie_is_invalid(client: TestClient, fresh_db: str) -> None:
    start = client.get("/api/v1/auth/login", follow_redirects=False)
    code, state = FAKE_IDP.authorize_from_redirect(start.headers["location"])
    client.cookies.clear()

    callback = client.get("/api/v1/auth/callback", params={"code": code, "state": state})

    assert callback.status_code == 401
    assert callback.json()["type"].endswith("/problems/invalid-token")


def test_callback_rejects_state_mismatch(client: TestClient, fresh_db: str) -> None:
    start = client.get("/api/v1/auth/login", follow_redirects=False)
    code, _ = FAKE_IDP.authorize_from_redirect(start.headers["location"])

    callback = client.get("/api/v1/auth/callback", params={"code": code, "state": "wrong-state"})

    assert callback.status_code == 401
    assert callback.json()["type"].endswith("/problems/invalid-token")


def test_callback_rejects_provider_error(client: TestClient, fresh_db: str) -> None:
    start = client.get("/api/v1/auth/login", follow_redirects=False)
    _, state = FAKE_IDP.authorize_from_redirect(start.headers["location"])

    callback = client.get("/api/v1/auth/callback", params={"error": "access_denied", "state": state})

    assert callback.status_code == 401
    assert callback.json()["type"].endswith("/problems/invalid-token")


def test_callback_rejects_nonce_mismatch(client: TestClient, fresh_db: str) -> None:
    start = client.get("/api/v1/auth/login", follow_redirects=False)
    code, state = FAKE_IDP.authorize_from_redirect(start.headers["location"])
    FAKE_IDP.codes[code]["nonce"] = "other-nonce"

    callback = client.get("/api/v1/auth/callback", params={"code": code, "state": state})

    assert callback.status_code == 401
    assert callback.json()["type"].endswith("/problems/invalid-token")


def test_callback_rejects_token_response_without_id_token(client: TestClient, fresh_db: str) -> None:
    FAKE_IDP.omit_id_token = True

    _, _, callback = _login(client)

    assert callback.status_code == 401
    assert callback.json()["type"].endswith("/problems/invalid-token")


def test_callback_maps_token_endpoint_http_failure_to_unavailable(client: TestClient, fresh_db: str) -> None:
    start = client.get("/api/v1/auth/login", follow_redirects=False)
    code, state = FAKE_IDP.authorize_from_redirect(start.headers["location"])
    FAKE_IDP.token_status = 500

    callback = client.get("/api/v1/auth/callback", params={"code": code, "state": state})

    assert callback.status_code == 503
    assert callback.json()["type"].endswith("/problems/auth-unavailable")


def test_callback_maps_token_endpoint_oauth_error_to_invalid_login(client: TestClient, fresh_db: str) -> None:
    start = client.get("/api/v1/auth/login", follow_redirects=False)
    code, state = FAKE_IDP.authorize_from_redirect(start.headers["location"])
    FAKE_IDP.codes[code]["code_challenge"] = "mismatched-challenge"

    callback = client.get("/api/v1/auth/callback", params={"code": code, "state": state})

    assert callback.status_code == 401
    assert callback.json()["type"].endswith("/problems/invalid-token")


def test_login_and_callback_return_503_when_provider_is_unavailable(client: TestClient, fresh_db: str) -> None:
    FAKE_IDP.discovery_status = 503
    login = client.get("/api/v1/auth/login", follow_redirects=False)
    assert login.status_code == 503
    assert login.json()["type"].endswith("/problems/auth-unavailable")

    FAKE_IDP.discovery_status = 200
    start = client.get("/api/v1/auth/login", follow_redirects=False)
    code, state = FAKE_IDP.authorize_from_redirect(start.headers["location"])

    oidc.oauth.casdoor.server_metadata.clear()
    FAKE_IDP.token_status = 503
    callback = client.get("/api/v1/auth/callback", params={"code": code, "state": state})
    assert callback.status_code == 503
    assert callback.json()["type"].endswith("/problems/auth-unavailable")


def test_tampered_session_cookie_is_rejected(client: TestClient, fresh_db: str) -> None:
    _, _, callback = _login(client)
    token = callback.cookies[SESSION_COOKIE_NAME] + "tampered"
    client.cookies.clear()
    client.cookies.set(SESSION_COOKIE_NAME, token)

    assert client.get("/api/v1/auth/me").status_code == 401


def test_idle_and_absolute_timeouts_are_enforced_server_side(
    client: TestClient, fresh_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _login(client)
    database = Database(settings.effective_database_url)
    try:
        with database.new_session() as session:
            row = session.scalar(select(WebSession))
            assert row is not None
            row.last_seen_at = utcnow() - timedelta(seconds=settings.session_idle_s + 1)
            session.commit()
    finally:
        database.dispose()
    assert client.get("/api/v1/auth/me").status_code == 401

    client.cookies.clear()
    _login(client)
    database = Database(settings.effective_database_url)
    try:
        with database.new_session() as session:
            row = session.scalar(select(WebSession))
            assert row is not None
            row.created_at = utcnow() - timedelta(seconds=settings.session_absolute_s + 1)
            session.commit()
    finally:
        database.dispose()
    assert client.get("/api/v1/auth/me").status_code == 401


def test_logout_revokes_local_session_and_redirects_to_casdoor(client: TestClient, fresh_db: str) -> None:
    _login(client)
    stored = _sessions()
    assert len(stored) == 1

    resp = client.get("/api/v1/auth/logout", follow_redirects=False)

    assert resp.status_code == 302
    location = resp.headers["location"]
    assert location.startswith(f"{ISSUER}/logout?")
    query = dict(parse_qs(urlsplit(location).query))
    assert query["id_token_hint"] == [stored[0].id_token]
    assert query["post_logout_redirect_uri"] == [POST_LOGOUT_URI]
    assert query["client_id"] == [CLIENT_ID]
    assert query["state"]
    assert resp.cookies.get(SESSION_COOKIE_NAME) is None
    assert _sessions() == []
    assert client.get("/api/v1/auth/me").status_code == 401


def test_logout_without_session_still_redirects(client: TestClient, fresh_db: str) -> None:
    resp = client.get("/api/v1/auth/logout", follow_redirects=False)

    assert resp.status_code == 302
    query = dict(parse_qs(urlsplit(resp.headers["location"]).query))
    assert "id_token_hint" not in query
    assert query["post_logout_redirect_uri"] == [POST_LOGOUT_URI]
    assert query["state"]


def test_logout_returns_503_when_provider_is_unavailable(
    client: TestClient, fresh_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _login(client)

    oidc.oauth.casdoor.server_metadata.clear()
    FAKE_IDP.discovery_status = 503

    resp = client.get("/api/v1/auth/logout", follow_redirects=False)

    assert resp.status_code == 503
    assert resp.json()["type"].endswith("/problems/auth-unavailable")


def test_backchannel_logout_by_sid_revokes_matching_session(client: TestClient, fresh_db: str) -> None:
    _login(client)
    token = FAKE_IDP.logout_token()

    resp = client.post("/api/v1/auth/backchannel-logout", data={"logout_token": token})

    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
    assert resp.headers["cache-control"] == "no-store"
    assert _sessions() == []
    assert client.get("/api/v1/auth/me").status_code == 401
    assert len(_logs()) == 1


def test_backchannel_logout_replay_is_rejected(client: TestClient, fresh_db: str) -> None:
    _login(client)
    token = FAKE_IDP.logout_token(jti="fixed-jti")
    assert client.post("/api/v1/auth/backchannel-logout", data={"logout_token": token}).status_code == 200

    replay = client.post("/api/v1/auth/backchannel-logout", data={"logout_token": token})

    assert replay.status_code == 400
    assert replay.json()["type"].endswith("/problems/invalid-logout-token")


def test_backchannel_logout_sid_mismatch_keeps_session(client: TestClient, fresh_db: str) -> None:
    _login(client)
    token = FAKE_IDP.logout_token(subject=ADMIN_SUBJECT, sid="other-sid")

    resp = client.post("/api/v1/auth/backchannel-logout", data={"logout_token": token})

    assert resp.status_code == 200
    assert len(_sessions()) == 1
    assert client.get("/api/v1/auth/me").status_code == 200


def test_backchannel_logout_by_subject_revokes_all_sessions(client: TestClient, fresh_db: str) -> None:
    _login(client)
    _login(client)
    assert len(_sessions()) == 2
    token = FAKE_IDP.logout_token(subject=ADMIN_SUBJECT, sid=None)

    resp = client.post("/api/v1/auth/backchannel-logout", data={"logout_token": token})

    assert resp.status_code == 200
    assert _sessions() == []


@pytest.mark.parametrize("omit_token", [True, False])
def test_backchannel_logout_rejects_missing_or_malformed_token(
    client: TestClient, fresh_db: str, omit_token: bool
) -> None:
    data = {} if omit_token else {"logout_token": "not-a-jwt"}

    resp = client.post("/api/v1/auth/backchannel-logout", data=data)

    assert resp.status_code == 400
    assert resp.json()["type"].endswith("/problems/invalid-logout-token")


def test_backchannel_logout_rejects_invalid_claims(client: TestClient, fresh_db: str) -> None:
    cases = [
        FAKE_IDP.logout_token(audience="other-client"),
        FAKE_IDP.logout_token(issuer="https://evil.example"),
        FAKE_IDP.logout_token(subject=None, sid=None),
        FAKE_IDP.logout_token(overrides={"nonce": "forbidden"}),
        FAKE_IDP.logout_token(overrides={"events": {}}),
        FAKE_IDP.logout_token(overrides={"events": {LOGOUT_EVENT: "invalid"}}),
        FAKE_IDP.logout_token(overrides={"events": "not-an-object"}),
        FAKE_IDP.logout_token(overrides={"jti": None}),
        FAKE_IDP.logout_token(overrides={"sub": 123}),
    ]
    for token in cases:
        resp = client.post("/api/v1/auth/backchannel-logout", data={"logout_token": token})
        assert resp.status_code == 400, resp.json()
        assert resp.json()["type"].endswith("/problems/invalid-logout-token")


def test_backchannel_logout_rejects_expired_and_stale_tokens(client: TestClient, fresh_db: str) -> None:
    expired = FAKE_IDP.logout_token(issued_at=int(time.time()) - 600, expires_in=60)
    stale = FAKE_IDP.logout_token(issued_at=int(time.time()) - 400, expires_in=None)

    for token in (expired, stale):
        resp = client.post("/api/v1/auth/backchannel-logout", data={"logout_token": token})
        assert resp.status_code == 400
        assert resp.json()["type"].endswith("/problems/invalid-logout-token")


def test_backchannel_logout_rejects_bad_signature(client: TestClient, fresh_db: str) -> None:
    from joserfc import jwk

    other_key = jwk.KeySet.generate_key_set("RSA", 2048, {"kid": "other-key"}, private=True, count=1).keys[0]
    token = FAKE_IDP.logout_token(key=other_key)

    resp = client.post("/api/v1/auth/backchannel-logout", data={"logout_token": token})

    assert resp.status_code == 400
    assert resp.json()["type"].endswith("/problems/invalid-logout-token")


def test_backchannel_logout_returns_503_when_provider_is_unavailable(client: TestClient, fresh_db: str) -> None:
    FAKE_IDP.discovery_status = 503

    resp = client.post("/api/v1/auth/backchannel-logout", data={"logout_token": FAKE_IDP.logout_token()})

    assert resp.status_code == 503
    assert resp.json()["type"].endswith("/problems/auth-unavailable")


def test_device_token_required(client: TestClient, fresh_db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """开启校验后：无令牌拒绝；有效令牌放行；换一台设备自报则拒绝。"""
    device_id = "dev-token-0001"
    database = Database(settings.effective_database_url)
    try:
        with database.new_session() as session:
            devices.register(
                session,
                device_id=device_id,
                app_version="0.6.5",
                version_code=605,
                os_version="4.4.4",
                capabilities=[],
                ip="127.0.0.1",
                booted_at=utcnow(),
                seen_at=utcnow(),
            )
            token = devices.issue(session, device_id)
    finally:
        database.dispose()
    assert token is not None

    monkeypatch.setattr(settings, "require_device_token", True)

    with client.websocket_connect("/gateway/device") as ws:
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_text()
        assert int(closed.value.code) == 1008

    with client.websocket_connect("/gateway/device", headers={"Authorization": f"Bearer {token}"}) as ws:
        ws.send_text(frames.frame("link.hello", {"device_id": device_id}))
        ack = frames.recv_until(ws, "link.hello_ack")
        assert ack["type"] == "link.hello_ack"

    with client.websocket_connect("/gateway/device", headers={"Authorization": f"Bearer {token}"}) as ws:
        ws.send_text(frames.frame("link.hello", {"device_id": "another-device"}))
        error_frame = json.loads(ws.receive_text())
        assert error_frame["type"] == "link.error"
        with pytest.raises(WebSocketDisconnect):
            ws.receive_text()
