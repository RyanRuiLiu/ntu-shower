"""令牌与凭据的生成、摘要与提取（纯加密工具，无业务语义）。

服务对象是设备接入令牌与服务端会话令牌。位于 core：持久化层存取凭据材料需要使用它们，
放在 auth 层会造成持久化层反向依赖认证层。

令牌是 32 字节随机串，熵足够，库内只保存 SHA-256 摘要，不保存明文。
"""

from __future__ import annotations

import hashlib
import secrets

TOKEN_BYTES = 32
#: 审计凭据摘要保留的十六进制前缀长度：足以跨请求关联，不足以还原或冒用凭据。
CREDENTIAL_HASH_CHARS = 12


def generate_token() -> str:
    """生成一个新令牌（URL 安全字符，可直接放入 Cookie 或 Authorization 头）。"""
    return secrets.token_urlsafe(TOKEN_BYTES)


def hash_token(token: str) -> str:
    """令牌摘要。查询与比对一律用摘要，不比对明文。"""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def credential_hash(credential: str) -> str:
    """审计用凭据关联摘要：只保留哈希前缀，不保存凭据明文。"""
    return hash_token(credential)[:CREDENTIAL_HASH_CHARS]


def extract_bearer(header: str | None) -> str | None:
    """从 `Authorization: Bearer <token>` 中取出令牌；格式不符返回 None。"""
    if not header:
        return None
    scheme, _, value = header.partition(" ")
    if scheme.lower() != "bearer" or not value.strip():
        return None
    return value.strip()


__all__: list[str] = [
    "CREDENTIAL_HASH_CHARS",
    "TOKEN_BYTES",
    "credential_hash",
    "extract_bearer",
    "generate_token",
    "hash_token",
]
