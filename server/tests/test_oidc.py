"""Casdoor access token 与 OIDC Back-Channel Logout 令牌校验。"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import httpx2
import pytest
from joserfc import jwk
from tests.fake_idp import ADMIN_SUBJECT, CLIENT_ID, FAKE_IDP, ISSUER, LOGOUT_EVENT, RESOURCE

from app.modules.auth import oidc
from app.modules.auth.models import SubjectType
from app.modules.auth.oidc import (
    InvalidTokenError,
    TokenVerifier,
    VerificationUnavailableError,
)


def _verifier() -> TokenVerifier:
    return TokenVerifier(
        issuer=ISSUER,
        audience=RESOURCE,
        client_id=CLIENT_ID,
        transport=httpx2.MockTransport(FAKE_IDP.handle),
    )


def _with_handler(handler: Callable[[httpx2.Request], httpx2.Response]) -> TokenVerifier:
    return TokenVerifier(
        issuer=ISSUER,
        audience=RESOURCE,
        client_id=CLIENT_ID,
        transport=httpx2.MockTransport(handler),
    )


def test_access_token_identity_ignores_business_like_scope_claim() -> None:
    token = FAKE_IDP.access_token(
        "ryan",
        display_name="Ryan Liu",
        overrides={"scope": "session:write device:*"},
    )

    identity = _verifier().verify_access_token(token)

    assert identity.subject == ADMIN_SUBJECT
    assert identity.subject_type is SubjectType.USER
    assert identity.username == "ryan"
    assert identity.name == "Ryan Liu"
    assert identity.client_id == "test-client"


def test_access_token_maps_casdoor_name_and_display_name_claims() -> None:
    """Casdoor JWT 格式：name 是用户名，displayName 是展示名，subject 仍为 sub UUID。"""
    token = FAKE_IDP.access_token(
        "ryan",
        overrides={"preferred_username": None, "name": "ryan", "displayName": "Ryan"},
    )

    identity = _verifier().verify_access_token(token)

    assert identity.subject == ADMIN_SUBJECT
    assert identity.subject_type is SubjectType.USER
    assert identity.username == "ryan"
    assert identity.name == "Ryan"
    assert identity.client_id == "test-client"


def test_access_token_casdoor_empty_display_name_falls_back_to_username() -> None:
    token = FAKE_IDP.access_token(
        "ryan",
        overrides={"preferred_username": None, "name": "ryan", "displayName": ""},
    )

    identity = _verifier().verify_access_token(token)

    assert identity.subject == ADMIN_SUBJECT
    assert identity.username == "ryan"
    assert identity.name == "ryan"


def test_access_token_standard_oidc_name_without_preferred_username_stays_display_name() -> None:
    token = FAKE_IDP.access_token(
        "ignored",
        overrides={"preferred_username": None, "name": "Ryan Liu", "sub": "ryanliu/from-sub"},
    )

    identity = _verifier().verify_access_token(token)

    assert identity.subject == "ryanliu/from-sub"
    assert identity.username == "from-sub"
    assert identity.name == "Ryan Liu"


def test_access_token_maps_casdoor_machine_claims() -> None:
    token = FAKE_IDP.access_token(
        "flash-app",
        overrides={
            "sub": "ryanliu/flash-app",
            "type": "application",
            "preferred_username": None,
            "name": "flash-app",
            "displayName": "Flash App",
            "azp": "tools-client",
        },
    )

    identity = _verifier().verify_access_token(token)

    assert identity.subject == "tools-client"
    assert identity.subject_type is SubjectType.APPLICATION
    assert identity.username == "flash-app"
    assert identity.name == "Flash App"
    assert identity.client_id == "tools-client"


def test_access_token_uses_azp_for_casdoor_machine_identity() -> None:
    """Casdoor v4.37 的 Client Credentials 令牌同时带 sub（owner/应用名）与 type=application；
    应用主体必须取 azp（application.ClientId），不能把 sub 当作用户 UUID。
    """
    token = FAKE_IDP.access_token(
        "flash-app",
        display_name="Flash App",
        overrides={
            "sub": "ryanliu/flash-app",
            "type": "application",
            "preferred_username": "flash-app",
            "azp": "tools-client",
        },
    )

    identity = _verifier().verify_access_token(token)

    assert identity.subject == "tools-client"
    assert identity.subject_type is SubjectType.APPLICATION
    assert identity.username == "flash-app"
    assert identity.name == "Flash App"
    assert identity.client_id == "tools-client"


@pytest.mark.parametrize(
    "overrides",
    [
        {"sub": "ryanliu/flash-app", "type": "application", "azp": None},
        {"sub": None, "type": None, "azp": "tools-client"},
        {"sub": None, "azp": None},
    ],
)
def test_access_token_requires_subject_and_client_identity(overrides: dict[str, Any]) -> None:
    token = FAKE_IDP.access_token(overrides={**overrides, "preferred_username": None, "name": None})

    with pytest.raises(InvalidTokenError):
        _verifier().verify_access_token(token)


def test_access_token_rejects_machine_identity_without_azp() -> None:
    token = FAKE_IDP.access_token(
        "flash-app",
        overrides={"sub": "ryanliu/flash-app", "type": "application", "azp": None},
    )

    with pytest.raises(InvalidTokenError):
        _verifier().verify_access_token(token)


def test_access_token_falls_back_from_subject() -> None:
    token = FAKE_IDP.access_token(
        "ignored",
        overrides={"preferred_username": None, "name": None, "sub": "ryanliu/from-sub"},
    )

    identity = _verifier().verify_access_token(token)

    assert identity.subject == "ryanliu/from-sub"
    assert identity.subject_type is SubjectType.USER
    assert identity.username == "from-sub"
    assert identity.name == "from-sub"


@pytest.mark.parametrize(
    "overrides",
    [
        {"iss": "https://evil.example"},
        {"aud": "another-resource"},
        {"tokenType": "id-token"},
        {"tokenType": None},
        {"scope": ["openid", "profile"]},
        {"preferred_username": None, "name": "ryan", "displayName": 123},
        {"exp": int(time.time()) - 600},
        {"iat": int(time.time()) + 600},
        {"nbf": int(time.time()) + 600},
        {"exp": None},
        {"iat": None},
        {"iss": None},
        {"aud": None},
    ],
)
def test_access_token_rejects_invalid_claims(overrides: dict[str, Any]) -> None:
    token = FAKE_IDP.access_token(overrides=overrides)

    with pytest.raises(InvalidTokenError):
        _verifier().verify_access_token(token)


def test_access_token_requires_subject_identifier() -> None:
    token = FAKE_IDP.access_token(
        overrides={"sub": None, "preferred_username": None, "azp": None, "name": None},
    )

    with pytest.raises(InvalidTokenError):
        _verifier().verify_access_token(token)


@pytest.mark.parametrize("claim", ["sub", "azp", "preferred_username", "name"])
def test_access_token_rejects_empty_string_claims(claim: str) -> None:
    token = FAKE_IDP.access_token(overrides={claim: ""})

    with pytest.raises(InvalidTokenError):
        _verifier().verify_access_token(token)


def test_access_token_rejects_bad_signature_and_malformed_tokens() -> None:
    other_key = jwk.KeySet.generate_key_set("RSA", 2048, {"kid": "test-key"}, private=True, count=1).keys[0]
    verifier = _verifier()

    for token in ("not-a-jwt", FAKE_IDP.access_token(key=other_key)):
        with pytest.raises(InvalidTokenError):
            verifier.verify_access_token(token)


def test_unknown_kid_refreshes_jwks_once_and_then_fails() -> None:
    token = FAKE_IDP.access_token(kid="unknown-kid")
    verifier = _verifier()

    with pytest.raises(InvalidTokenError):
        verifier.verify_access_token(token)

    assert FAKE_IDP.discovery_hits == 2
    assert FAKE_IDP.jwks_hits == 2


def test_provider_metadata_is_cached_between_verifications() -> None:
    verifier = _verifier()
    verifier.verify_access_token(FAKE_IDP.access_token())
    verifier.verify_access_token(FAKE_IDP.access_token())

    assert FAKE_IDP.discovery_hits == 1
    assert FAKE_IDP.jwks_hits == 1


def test_provider_unavailable_on_network_and_http_failures() -> None:
    FAKE_IDP.discovery_status = 503
    with pytest.raises(VerificationUnavailableError):
        _verifier().verify_access_token(FAKE_IDP.access_token())

    def failing(_request: httpx2.Request) -> httpx2.Response:
        message = "unreachable"
        raise httpx2.ConnectError(message)

    with pytest.raises(VerificationUnavailableError):
        _with_handler(failing).verify_access_token(FAKE_IDP.access_token())

    def invalid_json(_request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, content=b"not-json")

    with pytest.raises(VerificationUnavailableError):
        _with_handler(invalid_json).verify_access_token(FAKE_IDP.access_token())

    def non_object(_request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, json=["not", "an", "object"])

    with pytest.raises(VerificationUnavailableError):
        _with_handler(non_object).verify_access_token(FAKE_IDP.access_token())


def test_provider_rejects_malformed_discovery_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    token = FAKE_IDP.access_token()
    original = FAKE_IDP.metadata()

    def metadata_with(**changes: object) -> Callable[[], dict[str, Any]]:
        def override() -> dict[str, Any]:
            data = dict(original)
            for key, value in changes.items():
                if value is None:
                    data.pop(key, None)
                else:
                    data[key] = value
            return data

        return override

    cases = [
        {"issuer": "https://other.example"},
        {"issuer": None},
        {"jwks_uri": None},
        {"jwks_uri": ""},
        {"id_token_signing_alg_values_supported": "RS256"},
        {"id_token_signing_alg_values_supported": ["HS256"]},
    ]
    for changes in cases:
        monkeypatch.setattr(FAKE_IDP, "metadata", metadata_with(**changes))
        with pytest.raises(VerificationUnavailableError):
            _verifier().verify_access_token(token)


def test_provider_defaults_to_rs256_when_algorithm_claim_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    original = FAKE_IDP.metadata()

    def metadata_without_algorithms() -> dict[str, Any]:
        data = dict(original)
        data.pop("id_token_signing_alg_values_supported")
        return data

    monkeypatch.setattr(FAKE_IDP, "metadata", metadata_without_algorithms)

    identity = _verifier().verify_access_token(FAKE_IDP.access_token())

    assert identity.username == "ops-user"


def test_provider_ignores_unsupported_algorithms_when_supported_present(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = FAKE_IDP.metadata()

    def metadata_with_mixed_algorithms() -> dict[str, Any]:
        data = dict(original)
        data["id_token_signing_alg_values_supported"] = ["HS256", 256, "RS256"]
        return data

    monkeypatch.setattr(FAKE_IDP, "metadata", metadata_with_mixed_algorithms)

    identity = _verifier().verify_access_token(FAKE_IDP.access_token())

    assert identity.username == "ops-user"


def test_provider_rejects_invalid_jwks_and_jwks_failure() -> None:
    FAKE_IDP.jwks_status = 503
    with pytest.raises(VerificationUnavailableError):
        _verifier().verify_access_token(FAKE_IDP.access_token())

    FAKE_IDP.jwks_status = 200

    def broken_jwks(request: httpx2.Request) -> httpx2.Response:
        if request.url.path.endswith("jwks"):
            return httpx2.Response(200, json={"keys": "invalid"})
        return FAKE_IDP.handle(request)

    with pytest.raises(VerificationUnavailableError):
        _with_handler(broken_jwks).verify_access_token(FAKE_IDP.access_token())


def test_logout_token_valid_with_sid_only_and_default_expiry() -> None:
    issued_at = int(time.time())
    token = FAKE_IDP.logout_token(subject=None, sid="sid-1", issued_at=issued_at, expires_in=None)

    claims = _verifier().verify_logout_token(token)

    assert claims.subject is None
    assert claims.session_id == "sid-1"
    assert claims.jti
    assert int(claims.expires_at.timestamp()) == issued_at + 300


def test_logout_token_rejects_invalid_claims() -> None:
    bad_tokens = [
        FAKE_IDP.logout_token(audience="other-client"),
        FAKE_IDP.logout_token(issuer="https://evil.example"),
        FAKE_IDP.logout_token(subject=None, sid=None),
        FAKE_IDP.logout_token(overrides={"nonce": "forbidden"}),
        FAKE_IDP.logout_token(overrides={"events": {}}),
        FAKE_IDP.logout_token(overrides={"events": {LOGOUT_EVENT: "invalid"}}),
        FAKE_IDP.logout_token(overrides={"events": "not-an-object"}),
        FAKE_IDP.logout_token(overrides={"jti": None}),
        FAKE_IDP.logout_token(overrides={"sub": 123}),
        FAKE_IDP.logout_token(overrides={"exp": "not-a-number"}, expires_in=None),
        FAKE_IDP.logout_token(issued_at=int(time.time()) - 600, expires_in=60),
        FAKE_IDP.logout_token(issued_at=int(time.time()) - 400, expires_in=None),
        "malformed",
    ]
    verifier = _verifier()
    for token in bad_tokens:
        with pytest.raises(InvalidTokenError):
            verifier.verify_logout_token(token)


def test_module_level_verifiers_use_shared_instance(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(oidc, "_verifier", None)
    verifier = oidc.get_token_verifier()
    assert isinstance(verifier, TokenVerifier)
    assert oidc.get_token_verifier() is verifier
    assert verifier.issuer == ISSUER
    assert verifier.audience == RESOURCE
    assert verifier.client_id == CLIENT_ID


def test_module_level_helpers_delegate_to_current_verifier() -> None:
    access = FAKE_IDP.access_token("ryan")
    logout = FAKE_IDP.logout_token()

    assert oidc.verify_access_token(access).username == "ryan"
    assert oidc.verify_logout_token(logout).session_id == "sid-test-001"


def test_token_verifier_normalizes_issuer_whitespace() -> None:
    verifier = TokenVerifier(
        issuer=f" {ISSUER}/ ",
        audience=RESOURCE,
        client_id=CLIENT_ID,
        transport=httpx2.MockTransport(FAKE_IDP.handle),
    )
    assert verifier.issuer == ISSUER
