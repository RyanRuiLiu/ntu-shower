"""测试用 Casdoor 假身份提供方与 OPA 假决策服务。

Casdoor 仅模拟 OIDC 发现文档、JWKS、令牌端点与用户目录 `/api/get-users`；
OPA 模拟 Data API `POST /v1/data/ntu_shower/authz/allow`，按与策略相同的输入
语义返回布尔决策。业务权限与设备范围由测试夹具写入项目 SQLite。
"""

from __future__ import annotations

import base64
import hashlib
import json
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
OPA_URL = "http://opa.example.test"
CALLBACK_URI = f"{PUBLIC_BASE_URL}/api/v1/auth/callback"
POST_LOGOUT_URI = f"{PUBLIC_BASE_URL}/"
LOGOUT_EVENT = "http://schemas.openid.net/event/backchannel-logout"
ORG = "ryanliu"
ADMIN_SUBJECT = "11111111-1111-7111-8111-111111111111"


def subject_for(username: str) -> str:
    """返回测试用户在 Casdoor 中的稳定 UUID 主体标识。"""
    if username == "ryan":
        return ADMIN_SUBJECT
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"casdoor:{ISSUER}:{username}"))


DEFAULT_USER: dict[str, Any] = {
    "sub": ADMIN_SUBJECT,
    "preferred_username": "ryan",
    "name": "Ryan Liu",
    "sid": "sid-test-001",
    "groups": ["normal-user"],
}


def _basic_auth_ok(request: httpx2.Request) -> bool:
    raw_auth = request.headers.get("authorization", "")
    if not raw_auth.lower().startswith("basic "):
        return False
    try:
        decoded = base64.b64decode(raw_auth.split(" ", 1)[1]).decode("utf-8")
    except ValueError, UnicodeDecodeError:
        return False
    return decoded == f"{CLIENT_ID}:{CLIENT_SECRET}"


class FakeCasdoor:
    """内存中的 Casdoor OIDC 提供方与用户目录，供测试构造令牌与模拟授权码流程。"""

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
        self.directory_status = 200
        self.directory_hits = 0
        self.directory_queries: list[dict[str, str]] = []
        self.directory_users: list[dict[str, str]] = [
            {"id": ADMIN_SUBJECT, "name": "ryan", "displayName": "Ryan Liu", "email": "ryan@example.test"},
            {
                "id": subject_for("ops-user"),
                "name": "ops-user",
                "displayName": "运维用户",
                "email": "ops@example.test",
            },
        ]

    def sign(self, claims: dict[str, Any], *, key: object = None, kid: str = "test-key") -> str:
        header = {"alg": "RS256", "kid": kid, "typ": "JWT"}
        return jose_jwt.encode(header, claims, key or self._private_key)

    def access_token(
        self,
        username: str = "ops-user",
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
        claims: dict[str, Any] = {
            "iss": issuer,
            "sub": subject or subject_for(username),
            "aud": audience,
            "exp": now + expires_in,
            "nbf": now - 5,
            "iat": now,
            "jti": uuid.uuid4().hex,
            "azp": client_id,
            "type": "normal-user",
            "preferred_username": username,
            "scope": "openid profile",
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
        subject: str | None = ADMIN_SUBJECT,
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
        for name in ("sid", "preferred_username", "name", "displayName", "groups"):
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

    def _directory_response(self, request: httpx2.Request) -> httpx2.Response:
        query = dict(parse_qsl(urlsplit(str(request.url)).query))
        self.directory_hits += 1
        self.directory_queries.append(query)
        if self.directory_status != 200:
            return httpx2.Response(self.directory_status, json={"status": "error", "msg": "mock failure"})
        if not _basic_auth_ok(request):
            return httpx2.Response(401, json={"status": "error", "msg": "unauthorized"})
        if query.get("owner") != ORG:
            return httpx2.Response(200, json={"status": "error", "msg": "organization not found"})
        matched = list(self.directory_users)
        page = query.get("p", "")
        page_size = query.get("pageSize", "")
        if page and page_size:
            field = query.get("field", "")
            value = query.get("value", "").lower()
            if field and value:
                matched = [item for item in matched if value in item.get(field, "").lower()]
            offset = (int(page) - 1) * int(page_size)
            matched = matched[offset : offset + int(page_size)]
        return httpx2.Response(200, json={"status": "ok", "data": matched})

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
        if urlsplit(url).path == "/api/get-users":
            return self._directory_response(request)
        return httpx2.Response(404)


class FakeOPA:
    """内存中的 OPA Data API，按 ntu_shower.authz.allow 的输入语义计算决策。"""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.status = 200
        self.malformed = False
        self.requests: list[dict[str, Any]] = []

    def decide(self, input_doc: dict[str, Any]) -> bool:
        subject = input_doc.get("subject", {})
        resource = input_doc.get("resource", {})
        action = input_doc.get("action")
        permissions = subject.get("permissions", [])
        scope = subject.get("device_scope", {})
        if not any(
            isinstance(permission, dict)
            and permission.get("resource_type") == resource.get("type")
            and permission.get("action") == action
            for permission in permissions
        ):
            return False
        resource_scope = resource.get("scope")
        if resource_scope == "global":
            return True
        if resource_scope == "fleet":
            return bool(scope.get("all_devices"))
        if resource_scope == "device":
            device_id = resource.get("device_id")
            if not isinstance(device_id, str) or not device_id:
                return False
            if scope.get("all_devices"):
                return True
            return device_id in scope.get("device_ids", [])
        return False

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        if urlsplit(str(request.url)).path != "/v1/data/ntu_shower/authz/allow":
            return httpx2.Response(404)
        try:
            payload = json.loads(request.content or b"{}")
        except ValueError, UnicodeDecodeError:
            payload = None
        input_doc = payload.get("input") if isinstance(payload, dict) else None
        self.requests.append({"input": input_doc})
        if self.status != 200:
            return httpx2.Response(self.status, json={"error": "mock opa failure"})
        if self.malformed:
            return httpx2.Response(200, json={"result": "not-a-bool"})
        if not isinstance(input_doc, dict):
            return httpx2.Response(400, json={"code": "invalid_parameter", "message": "missing input"})
        return httpx2.Response(200, json={"result": self.decide(input_doc)})


FAKE_IDP = FakeCasdoor()
FAKE_OPA = FakeOPA()
