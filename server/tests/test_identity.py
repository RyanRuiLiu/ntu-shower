"""当前调用方身份视图测试。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from tests import identity
from tests.fake_idp import FAKE_IDP


def test_me_without_credentials_is_unauthenticated(client: TestClient) -> None:
    r = client.get("/api/v1/auth/me")

    assert r.status_code == 401
    assert r.json()["type"].endswith("/problems/unauthenticated")


def test_unknown_token_is_invalid(client: TestClient) -> None:
    r = client.get("/api/v1/auth/me", headers={"Authorization": "Bearer not-a-valid-token"})

    assert r.status_code == 401
    assert r.json()["type"].endswith("/problems/invalid-token")


def test_auth_me_reports_token_identity(client: TestClient, ops_headers: dict[str, str]) -> None:
    r = client.get("/api/v1/auth/me", headers=ops_headers)

    assert r.status_code == 200
    body = r.json()
    assert body["username"] == "ops-user"
    assert body["name"] == "测试用"
    assert body["scopes"] == ["sessions:write", "devices:photo"]
    assert body["device_scope"] == ["*"]
    assert body["client_id"] == "测试客户端"


def test_me_reports_scoped_device_list(client: TestClient) -> None:
    token = FAKE_IDP.access_token(
        "scoped-user",
        ["devices:read", "openid"],
        ["dev-a", "dev-b", "dev-a"],
        client_id="tools-client",
    )
    r = client.get("/api/v1/auth/me", headers=identity.bearer(token))

    assert r.status_code == 200
    body = r.json()
    assert body["scopes"] == ["devices:read"]
    assert body["device_scope"] == ["dev-a", "dev-b"]
    assert body["client_id"] == "tools-client"


def test_token_verification_unavailable_returns_503(
    client: TestClient, ops_headers: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.modules.auth import oidc

    verifier = oidc.get_token_verifier()
    monkeypatch.setattr(verifier, "verify_access_token", _raise_unavailable)

    r = client.get("/api/v1/auth/me", headers=ops_headers)

    assert r.status_code == 503
    assert r.json()["type"].endswith("/problems/auth-unavailable")


def _raise_unavailable(_token: str) -> None:
    from app.modules.auth.oidc import VerificationUnavailableError

    message = "认证服务不可用"
    raise VerificationUnavailableError(message)
