"""测试用 Casdoor access token 签发辅助。"""

from __future__ import annotations

from tests.fake_idp import FAKE_IDP


def issue_access_token(
    username: str,
    scopes: list[str],
    device_scope: list[str] | None = None,
    client_id: str = "",
) -> str:
    """签发测试用 OAuth 2.0 access token。"""
    return FAKE_IDP.access_token(
        username,
        scopes,
        device_scope if device_scope is not None else ["*"],
        client_id=client_id or "test-client",
    )


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}
