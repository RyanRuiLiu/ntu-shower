"""测试用 Casdoor 假身份提供方：签发测试 JWT，并通过 httpx2 MockTransport 提供发现文档、JWKS 与令牌端点。"""

from __future__ import annotations

import base64
import hashlib
import time
import uuid
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import httpx2
from joserfc import jwk
from joserfc import jwt as jose_jwt

ISSUER = "https://auth.example.test"
CLIENT_ID = "ntu-shower-test"
CLIENT_SECRET = "test-oidc-secret"
PUBLIC_BASE_URL = "https://shower.example.test"
RESOURCE = PUBLIC_BASE_URL
CALLBACK_URI = f"{PUBLIC_BASE_URL}/api/v1/auth/callback"
POST_LOGOUT_URI = f"{PUBLIC_BASE_URL}/"
LOGOUT_EVENT = "http://schemas.openid.net/event/backchannel-logout"

DEFAULT_USER: dict[str, Any] = {
    "sub": "ryanliu/ryan",
    "preferred_username": "ryan",
    "name": "Ryan Liu",
    "sid": "sid-test-001",
    "groups": ["ntu-shower-admin"],
}


class FakeCasdoor:
    """内存中的 Casdoor OIDC 提供方，供测试构造令牌与模拟授权码流程。"""

    def __init__(self) -> None:
        key_set = jwk.KeySet.generate_key_set(
            "RSA", 2048, {"kid": "test-key", "use": "sig", "alg": "RS256"}, private=True, count=1
        )
        self._private_key = key_set.keys[0]
        self.public_jwks: dict[str, Any] = key_set.as_dict(private=False)
        self.reset()

    def reset(self) -> None:
        self.discovery_status = 200
        self.jwks_status = 200
        self.token_status = 200
        self.omit_id_token = False
        self.discovery_hits = 0
        self.jwks_hits = 0
        self.token_requests: list[dict[str, str]] = []
        self.authorization_queries: list[dict[str, str]] = []
        self.codes: dict[str, dict[str, Any]] = {}
        self.user: dict[str, Any] = dict(DEFAULT_USER)

    def sign(self, claims: dict[str, Any], *, key: object = None, kid: str = "test-key") -> str:
        header = {"alg": "RS256", "kid": kid, "typ": "JWT"}
        return jose_jwt.encode(header, claims, key or self._private_key)

    def access_token(
        self,
        username: str = "ops-user",
        scopes: list[str] | None = None,
        device_scope: list[str] | None = None,
        *,
        client_id: str = "test-client",
        display_name: str = "",
        subject: str | None = None,
        audience: str = RESOURCE,
        issuer: str = ISSUER,
        token_type: str = "access-token",
        expires_in: int = 300,
        issued_at: int | None = None,
        overrides: dict[str, Any] | None = None,
        key: object = None,
        kid: str = "test-key",
    ) -> str:
        now = issued_at if issued_at is not None else int(time.time())
        scope_parts = list(scopes if scopes is not None else [])
        for item in device_scope or []:
            scope_parts.append("device:*" if item == "*" else f"device:{item}")
        claims: dict[str, Any] = {
            "iss": issuer,
            "sub": subject or f"ryanliu/{username}",
            "aud": audience,
            "exp": now + expires_in,
            "nbf": now - 5,
            "iat": now,
            "jti": uuid.uuid4().hex,
            "azp": client_id,
            "preferred_username": username,
            "scope": " ".join(scope_parts),
            "tokenType": token_type,
        }
        if display_name:
            claims["name"] = display_name
        if overrides:
            for name, value in overrides.items():
                if value is None:
                    claims.pop(name, None)
                else:
                    claims[name] = value
        return self.sign(claims, key=key, kid=kid)

    def logout_token(
        self,
        *,
        subject: str | None = "ryanliu/ryan",
        sid: str | None = "sid-test-001",
        jti: str | None = None,
        audience: str = CLIENT_ID,
        issuer: str = ISSUER,
        issued_at: int | None = None,
        expires_in: int | None = 120,
        overrides: dict[str, Any] | None = None,
        key: object = None,
    ) -> str:
        now = issued_at if issued_at is not None else int(time.time())
        claims: dict[str, Any] = {
            "iss": issuer,
            "aud": audience,
            "iat": now,
            "jti": jti or uuid.uuid4().hex,
            "events": {LOGOUT_EVENT: {}},
        }
        if subject is not None:
            claims["sub"] = subject
        if sid is not None:
            claims["sid"] = sid
        if expires_in is not None:
            claims["exp"] = now + expires_in
        if overrides:
            for name, value in overrides.items():
                if value is None:
                    claims.pop(name, None)
                else:
                    claims[name] = value
        return self.sign(claims, key=key)

    def metadata(self) -> dict[str, Any]:
        return {
            "issuer": ISSUER,
            "authorization_endpoint": f"{ISSUER}/login/oauth/authorize",
            "token_endpoint": f"{ISSUER}/api/login/oauth/access_token",
            "refresh_token_endpoint": f"{ISSUER}/api/login/oauth/refresh_token",
            "jwks_uri": f"{ISSUER}/.well-known/jwks",
            "end_session_endpoint": f"{ISSUER}/logout",
            "response_types_supported": ["code"],
            "subject_types_supported": ["public"],
            "id_token_signing_alg_values_supported": ["RS256"],
            "scopes_supported": ["openid", "profile"],
            "token_endpoint_auth_methods_supported": ["client_secret_basic", "client_secret_post"],
        }

    def authorize_from_redirect(self, location: str) -> tuple[str, str]:
        """记录授权请求并生成一次性授权码，返回 (code, state)。"""
        parsed = urlsplit(location)
        query = dict(parse_qsl(parsed.query))
        self.authorization_queries.append(query)
        code = f"code-{uuid.uuid4().hex}"
        self.codes[code] = {
            "nonce": query.get("nonce", ""),
            "code_challenge": query.get("code_challenge", ""),
            "redirect_uri": query.get("redirect_uri", ""),
            **self.user,
        }
        return code, query.get("state", "")

    def _id_token(self, record: dict[str, Any]) -> str:
        now = int(time.time())
        claims: dict[str, Any] = {
            "iss": ISSUER,
            "sub": record["sub"],
            "aud": CLIENT_ID,
            "azp": CLIENT_ID,
            "exp": now + 300,
            "iat": now,
            "nonce": record["nonce"],
            "tokenType": "id-token",
        }
        for name in ("sid", "preferred_username", "name", "groups"):
            if record.get(name):
                claims[name] = record[name]
        return self.sign(claims)

    def _token_response(self, params: dict[str, str]) -> httpx2.Response:
        self.token_requests.append(params)
        record = self.codes.pop(params.get("code", ""), None)
        if record is None:
            return httpx2.Response(400, json={"error": "invalid_grant", "error_description": "unknown code"})
        verifier = params.get("code_verifier", "")
        digest = hashlib.sha256(verifier.encode()).digest()
        challenge = base64.urlsafe_b64encode(digest).decode().rstrip("=")
        if challenge != record["code_challenge"]:
            return httpx2.Response(400, json={"error": "invalid_grant", "error_description": "pkce mismatch"})
        if self.token_status != 200:
            return httpx2.Response(self.token_status, json={"error": "server_error"})
        response: dict[str, Any] = {
            "access_token": "opaque-access-token",
            "token_type": "Bearer",
            "expires_in": 3600,
            "scope": "openid profile",
        }
        if not self.omit_id_token:
            response["id_token"] = self._id_token(record)
        return httpx2.Response(200, json=response, headers={"Cache-Control": "no-store"})

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        url = str(request.url)
        if url == f"{ISSUER}/.well-known/openid-configuration":
            self.discovery_hits += 1
            if self.discovery_status != 200:
                return httpx2.Response(self.discovery_status)
            return httpx2.Response(200, json=self.metadata())
        if url == f"{ISSUER}/.well-known/jwks":
            self.jwks_hits += 1
            if self.jwks_status != 200:
                return httpx2.Response(self.jwks_status)
            return httpx2.Response(200, json=self.public_jwks)
        if url == f"{ISSUER}/api/login/oauth/access_token":
            params = dict(parse_qsl(urlsplit(url).query))
            if request.content:
                params.update(dict(parse_qsl(request.content.decode("utf-8"))))
            return self._token_response(params)
        return httpx2.Response(404)


FAKE_IDP = FakeCasdoor()
