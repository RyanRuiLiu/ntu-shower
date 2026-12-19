"""Casdoor OIDC 客户端与令牌校验。

管理台登录由 Authlib 完成 Authorization Code + PKCE（S256）与 ID Token 校验；
API access token 与 OIDC Back-Channel Logout 令牌依据发现文档与 JWKS 在本地校验。
"""

from __future__ import annotations

import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, cast

import httpx2
from authlib.integrations.starlette_client import OAuth
from joserfc import jwk
from joserfc import jwt as jose_jwt
from joserfc.errors import InvalidKeyIdError, JoseError, MissingKeyError
from joserfc.jwt import JWTClaimsRegistry

from app.core.config import settings
from app.modules.auth.models import SubjectType

#: 管理台服务端会话 Cookie 名称；`__Host-` 前缀要求 Secure、Path=/ 且不设 Domain。
SESSION_COOKIE_NAME = "__Host-ntu-shower-session"
#: Authlib OIDC 授权事务 Cookie 名称（state、nonce、PKCE verifier 与回跳路径）；前缀约束同上。
OIDC_TX_COOKIE_NAME = "__Host-ntu-shower-oidc-tx"
#: 授权事务 Cookie 有效期（秒）。
OIDC_TX_MAX_AGE_S = 600

OIDC_SCOPE = "openid profile"
BACKCHANNEL_LOGOUT_EVENT = "http://schemas.openid.net/event/backchannel-logout"

_HTTP_TIMEOUT_S = 10.0
_PROVIDER_CACHE_TTL_S = 60.0 * 60.0
_CLOCK_LEEWAY_S = 60
_LOGOUT_TOKEN_MAX_AGE_S = 300

#: 资源服务器接受的签名算法白名单。
_ALLOWED_SIGNING_ALGORITHMS = frozenset(
    {"RS256", "RS384", "RS512", "ES256", "ES384", "ES512", "PS256", "PS384", "PS512", "EdDSA"}
)


oauth = OAuth()
oauth.register(
    name="casdoor",
    client_id=settings.oidc_client_id,
    client_secret=settings.oidc_client_secret,
    server_metadata_url=f"{settings.oidc_issuer.rstrip('/')}/.well-known/openid-configuration",
    client_kwargs={
        "scope": OIDC_SCOPE,
        "code_challenge_method": "S256",
        "timeout": _HTTP_TIMEOUT_S,
    },
)


class InvalidTokenError(Exception):
    """令牌格式、签名或声明不满足校验规则。"""


class VerificationUnavailableError(Exception):
    """无法从 Casdoor 获取发现文档或 JWKS，暂时无法校验令牌。"""


@dataclass(frozen=True)
class TokenIdentity:
    """通过校验的 Casdoor access token 身份视图；业务权限由项目 SQLite 与 OPA 决定。"""

    subject: str
    subject_type: SubjectType
    username: str
    name: str
    client_id: str


@dataclass(frozen=True)
class LogoutTokenClaims:
    """通过校验的 OIDC Back-Channel Logout 令牌声明。"""

    subject: str | None
    session_id: str | None
    jti: str
    expires_at: datetime


def _optional_str_claim(claims: Mapping[str, Any], name: str, *, allow_empty: bool = False) -> str | None:
    value = claims.get(name)
    if value is None:
        return None
    if not isinstance(value, str) or (not value and not allow_empty):
        msg = f"令牌声明 {name} 无效"
        raise InvalidTokenError(msg)
    return value


def profile_from_claims(claims: Mapping[str, Any], *, fallback_username: str) -> tuple[str, str]:
    """从 OIDC/Casdoor 身份声明解析 `(username, name)`。

    - 标准 OIDC Core 1.0：`preferred_username` 是用户名，`name` 是展示名。
    - Casdoor JWT/JWT-Empty：没有 `preferred_username`，`name` 是用户名，
      `displayName` 是展示名；以 `displayName` 声明是否存在识别该格式，
      `displayName` 没有 omitempty，空串时展示名回退到用户名。
    - 标准 OIDC 令牌缺少 `preferred_username` 时，`name` 仍只作为展示名。
    """
    preferred_username = _optional_str_claim(claims, "preferred_username")
    name_claim = _optional_str_claim(claims, "name")
    if preferred_username is not None:
        return preferred_username, name_claim or preferred_username
    if "displayName" in claims:
        display_name = _optional_str_claim(claims, "displayName", allow_empty=True)
        username = name_claim or fallback_username
        return username, display_name or username
    if name_claim is not None:
        return fallback_username, name_claim
    return fallback_username, fallback_username


class TokenVerifier:
    """按 OIDC 发现文档与 JWKS 校验 Casdoor 签发的 JWT。"""

    def __init__(
        self,
        *,
        issuer: str,
        audience: str,
        client_id: str,
        transport: httpx2.BaseTransport | None = None,
        timeout_s: float = _HTTP_TIMEOUT_S,
    ) -> None:
        self.issuer = issuer.strip().rstrip("/")
        self.audience = audience
        self.client_id = client_id
        self._timeout_s = timeout_s
        self._transport = transport
        self._lock = threading.Lock()
        self._key_set: jwk.KeySet | None = None
        self._algorithms: tuple[str, ...] = ("RS256",)
        self._loaded_at = 0.0

    def _client(self) -> httpx2.Client:
        return httpx2.Client(timeout=self._timeout_s, transport=self._transport, follow_redirects=False)

    def _fetch_json(self, url: str) -> dict[str, Any]:
        try:
            with self._client() as client:
                response = client.get(url)
                response.raise_for_status()
                data = response.json()
        except (httpx2.HTTPError, ValueError) as exc:
            msg = f"无法获取身份服务元数据：{url}"
            raise VerificationUnavailableError(msg) from exc
        if not isinstance(data, dict):
            msg = f"身份服务元数据不是 JSON 对象：{url}"
            raise VerificationUnavailableError(msg)
        return cast(dict[str, Any], data)

    def _fetch_provider(self) -> tuple[jwk.KeySet, tuple[str, ...]]:
        discovery_url = f"{self.issuer}/.well-known/openid-configuration"
        metadata = self._fetch_json(discovery_url)
        issuer = metadata.get("issuer")
        if not isinstance(issuer, str) or issuer != self.issuer:
            msg = "身份服务发现文档的 issuer 与 OIDC_ISSUER 不一致"
            raise VerificationUnavailableError(msg)
        jwks_uri = metadata.get("jwks_uri")
        if not isinstance(jwks_uri, str) or not jwks_uri:
            msg = "身份服务发现文档缺少 jwks_uri"
            raise VerificationUnavailableError(msg)
        raw_algorithms = metadata.get("id_token_signing_alg_values_supported")
        if raw_algorithms is None:
            algorithms = ["RS256"]
        elif isinstance(raw_algorithms, list):
            algorithms = [
                algorithm
                for algorithm in raw_algorithms
                if isinstance(algorithm, str) and algorithm in _ALLOWED_SIGNING_ALGORITHMS
            ]
        else:
            algorithms = []
        if not algorithms:
            msg = "身份服务未提供受支持的签名算法"
            raise VerificationUnavailableError(msg)
        jwks_data = self._fetch_json(jwks_uri)
        try:
            key_set = jwk.KeySet.import_key_set(cast(Any, jwks_data))
        except JoseError as exc:
            msg = "身份服务 JWKS 格式无效"
            raise VerificationUnavailableError(msg) from exc
        return key_set, tuple(dict.fromkeys(algorithms))

    def _provider(self, *, force: bool = False) -> tuple[jwk.KeySet, tuple[str, ...]]:
        with self._lock:
            now = time.monotonic()
            if force or self._key_set is None or now - self._loaded_at > _PROVIDER_CACHE_TTL_S:
                self._key_set, self._algorithms = self._fetch_provider()
                self._loaded_at = now
            return self._key_set, self._algorithms

    def _decode(self, token: str) -> dict[str, Any]:
        key_set, algorithms = self._provider()
        try:
            decoded = jose_jwt.decode(token, key_set, algorithms=list(algorithms))
        except InvalidKeyIdError, MissingKeyError:
            key_set, algorithms = self._provider(force=True)
            try:
                decoded = jose_jwt.decode(token, key_set, algorithms=list(algorithms))
            except JoseError as exc:
                msg = "令牌签名或格式无效"
                raise InvalidTokenError(msg) from exc
        except JoseError as exc:
            msg = "令牌签名或格式无效"
            raise InvalidTokenError(msg) from exc
        return decoded.claims

    def verify_access_token(self, token: str) -> TokenIdentity:
        """校验 Casdoor access token 并解析身份；`scope` 不承载业务权限。"""
        claims = self._decode(token)
        registry = JWTClaimsRegistry(
            now=lambda: int(time.time()),
            leeway=_CLOCK_LEEWAY_S,
            iss={"essential": True, "value": self.issuer},
            aud={"essential": True, "value": self.audience},
            exp={"essential": True},
            iat={"essential": True},
        )
        try:
            registry.validate(claims)
        except JoseError as exc:
            msg = "令牌声明无效"
            raise InvalidTokenError(msg) from exc
        if claims.get("tokenType") != "access-token":
            msg = "令牌不是 access token"
            raise InvalidTokenError(msg)
        scope_claim = claims.get("scope", "")
        if not isinstance(scope_claim, str):
            msg = "令牌 scope 声明无效"
            raise InvalidTokenError(msg)
        client_id = _optional_str_claim(claims, "azp")
        if not client_id:
            msg = "令牌缺少 OAuth 客户端标识 azp"
            raise InvalidTokenError(msg)
        subject_claim = _optional_str_claim(claims, "sub")
        #: Casdoor v4.37 为 Client Credentials 生成 type=application 的合成用户，
        #: 其 sub 是 owner/applicationName，而 azp 才是 application.ClientId。
        #: 应用主体必须以 azp 标识；不能以 sub 是否存在判断主体类型。
        identity_type = _optional_str_claim(claims, "type")
        if identity_type == "application":
            subject = client_id
            subject_type = SubjectType.APPLICATION
            fallback_username = client_id
        else:
            if not subject_claim:
                msg = "令牌缺少主体标识"
                raise InvalidTokenError(msg)
            subject = subject_claim
            subject_type = SubjectType.USER
            fallback_username = subject.rsplit("/", 1)[-1]
        username, name = profile_from_claims(claims, fallback_username=fallback_username)
        if not username:
            msg = "令牌缺少主体标识"
            raise InvalidTokenError(msg)
        return TokenIdentity(
            subject=subject,
            subject_type=subject_type,
            username=username,
            name=name,
            client_id=client_id,
        )

    def verify_logout_token(self, token: str) -> LogoutTokenClaims:
        """按 OIDC Back-Channel Logout 1.0 校验注销令牌。"""
        claims = self._decode(token)
        registry = JWTClaimsRegistry(
            now=lambda: int(time.time()),
            leeway=_CLOCK_LEEWAY_S,
            iss={"essential": True, "value": self.issuer},
            aud={"essential": True, "value": self.client_id},
            iat={"essential": True},
            jti={"essential": True},
        )
        try:
            registry.validate(claims)
        except JoseError as exc:
            msg = "注销令牌声明无效"
            raise InvalidTokenError(msg) from exc
        if "nonce" in claims:
            msg = "注销令牌不得包含 nonce"
            raise InvalidTokenError(msg)
        events = claims.get("events")
        if (
            not isinstance(events, dict)
            or BACKCHANNEL_LOGOUT_EVENT not in events
            or not isinstance(events[BACKCHANNEL_LOGOUT_EVENT], dict)
        ):
            msg = "注销令牌缺少 backchannel-logout 事件声明"
            raise InvalidTokenError(msg)
        issued_at = claims.get("iat")
        if isinstance(issued_at, bool) or not isinstance(issued_at, (int, float)):
            msg = "注销令牌 iat 声明无效"
            raise InvalidTokenError(msg)
        if time.time() - issued_at > _LOGOUT_TOKEN_MAX_AGE_S:
            msg = "注销令牌签发时间过早"
            raise InvalidTokenError(msg)
        expires = claims.get("exp")
        if isinstance(expires, bool) or not isinstance(expires, (int, float)):
            expires_at = datetime.fromtimestamp(issued_at + _LOGOUT_TOKEN_MAX_AGE_S, UTC)
        else:
            expires_at = datetime.fromtimestamp(expires, UTC)
        subject = _optional_str_claim(claims, "sub")
        session_id = _optional_str_claim(claims, "sid")
        if subject is None and session_id is None:
            msg = "注销令牌缺少 sub 与 sid"
            raise InvalidTokenError(msg)
        jti = _optional_str_claim(claims, "jti")
        if jti is None:
            msg = "注销令牌缺少 jti"
            raise InvalidTokenError(msg)
        return LogoutTokenClaims(subject=subject, session_id=session_id, jti=jti, expires_at=expires_at)


_verifier_lock = threading.Lock()
_verifier: TokenVerifier | None = None


def get_token_verifier() -> TokenVerifier:
    """返回进程内共享的令牌校验器。"""
    global _verifier
    with _verifier_lock:
        if _verifier is None:
            _verifier = TokenVerifier(
                issuer=settings.oidc_issuer,
                audience=settings.oidc_resource,
                client_id=settings.oidc_client_id,
            )
        return _verifier


def verify_access_token(token: str) -> TokenIdentity:
    return get_token_verifier().verify_access_token(token)


def verify_logout_token(token: str) -> LogoutTokenClaims:
    return get_token_verifier().verify_logout_token(token)


__all__: list[str] = [
    "BACKCHANNEL_LOGOUT_EVENT",
    "OIDC_SCOPE",
    "OIDC_TX_COOKIE_NAME",
    "OIDC_TX_MAX_AGE_S",
    "SESSION_COOKIE_NAME",
    "InvalidTokenError",
    "LogoutTokenClaims",
    "TokenIdentity",
    "TokenVerifier",
    "VerificationUnavailableError",
    "get_token_verifier",
    "oauth",
    "profile_from_claims",
    "verify_access_token",
    "verify_logout_token",
]
