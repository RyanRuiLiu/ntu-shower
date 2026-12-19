"""Casdoor access token 的动作权限与设备作用域判定。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from tests import device_link, identity


def test_scopes_gate_endpoints(client: TestClient, fresh_db: str) -> None:
    """scope 矩阵：仅含 devices:photo 的令牌执行分配返回 403；仅含 sessions:write 的令牌执行拍照返回 403。"""
    photo_token = identity.issue_access_token("photo-only-0001", ["devices:photo"], ["*"])
    session_token = identity.issue_access_token("session-only-001", ["sessions:write"], ["*"])

    r = client.post(
        "/api/v1/devices/dev-any-0001/assign",
        json={"door_no": 1, "cert_no": "C", "password": "P"},
        headers=identity.bearer(photo_token),
    )
    assert r.status_code == 403
    assert r.json()["type"].endswith("/problems/insufficient-scope")

    r = client.post("/api/v1/devices/dev-any-0001/photo", headers=identity.bearer(session_token))
    assert r.status_code == 403
    assert r.json()["type"].endswith("/problems/insufficient-scope")


def test_wildcard_scope_passes_guard_for_any_device(
    client: TestClient,
    fresh_db: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """作用域为通配 `*` 的令牌对任何设备放行：请求穿过全部守卫，落到喷头预检。"""
    from app.core.connections import manager

    device_link.register_trusted_device("dev-any-0001")
    monkeypatch.setattr(manager, "_connections", {"dev-any-0001": object()})
    token = identity.issue_access_token("wildcard-000001", ["sessions:write"], ["*"])

    r = client.post(
        "/api/v1/devices/dev-any-0001/assign",
        json={"door_no": 1, "cert_no": "C", "password": "P"},
        headers=identity.bearer(token),
    )

    assert r.status_code == 404
    assert r.json()["type"].endswith("/problems/door-not-found")


def test_list_scope_blocks_device_outside_list(client: TestClient, fresh_db: str) -> None:
    """作用域限定具体设备后，对列表外设备的操作被拒（对象级检查）。"""
    token = identity.issue_access_token("scoped-0000001", ["sessions:write"], ["dev-allow-0001"])

    r = client.post(
        "/api/v1/devices/dev-other-002/assign",
        json={"door_no": 1, "cert_no": "C", "password": "P"},
        headers=identity.bearer(token),
    )

    assert r.status_code == 403
    assert r.json()["type"].endswith("/problems/insufficient-scope")
