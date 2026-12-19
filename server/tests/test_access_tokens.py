"""项目角色权限与设备范围对 access token 调用方的授权判定。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from tests import device_link, identity


def test_permissions_gate_endpoints(client: TestClient, fresh_db: str) -> None:
    """权限矩阵：仅有 device:photo 的成员执行分配返回 403；仅有 session:write 的成员执行拍照返回 403。"""
    all_devices = {"all_devices": True, "device_ids": []}
    photo_token = identity.issue_access_token("photo-only-0001", ["device:photo"], all_devices)
    session_token = identity.issue_access_token("session-only-001", ["session:write"], all_devices)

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


def test_all_devices_scope_passes_guard_for_any_device(
    client: TestClient,
    fresh_db: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """全部设备范围的成员对任何设备放行：请求穿过全部守卫，落到喷头预检。"""
    from app.core.connections import manager

    device_link.register_trusted_device("dev-any-0001")
    monkeypatch.setattr(manager, "_connections", {"dev-any-0001": object()})
    token = identity.issue_access_token("wildcard-000001", ["session:write"], {"all_devices": True, "device_ids": []})

    r = client.post(
        "/api/v1/devices/dev-any-0001/assign",
        json={"door_no": 1, "cert_no": "C", "password": "P"},
        headers=identity.bearer(token),
    )

    assert r.status_code == 404
    assert r.json()["type"].endswith("/problems/door-not-found")


def test_device_scope_blocks_device_outside_list(client: TestClient, fresh_db: str) -> None:
    """设备范围限定具体设备后，对范围外设备的操作被拒。"""
    token = identity.issue_access_token(
        "scoped-0000001", ["session:write"], {"all_devices": False, "device_ids": ["dev-allow-0001"]}
    )

    r = client.post(
        "/api/v1/devices/dev-other-002/assign",
        json={"door_no": 1, "cert_no": "C", "password": "P"},
        headers=identity.bearer(token),
    )

    assert r.status_code == 403
    assert r.json()["type"].endswith("/problems/insufficient-scope")
