"""OTA：manifest、下载、发布上传、target 过滤、force 不重推、rearm、保留裁剪与路径安全。"""

import io
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from tests import apk, device_link

from app.core import config as config_module
from app.modules.ota import crud as ota
from app.modules.ota import service


@pytest.fixture
def ota_dir(fresh_db: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """发布文件目录已随 fresh_db 落在临时区，这里取路径便于断言。"""
    return Path(config_module.settings.ota_dir)


def _db() -> AbstractContextManager[Session]:
    """持久化直调的短会话。"""
    from app.db.session import session_scope

    return session_scope()


def _repo(name: str, *args: object, **kwargs: object) -> object:
    """持久化直调：短会话。"""
    fn = getattr(ota, name)
    with _db() as session:
        return fn(session, *args, **kwargs)


def _publish(version: str, code: int, *, force: bool = False, targets: list[str] | None = None) -> None:
    service.store_release(version, f"apk-of-{version}".encode())
    with _db() as session:
        ota.insert_release(session, version, code, "0" * 64, force=force, target=targets or ["*"])


# ── 仓储层：发布判定 ──


def test_latest_for_respects_version_and_target(fresh_db: str) -> None:
    device_link.register_device_raw("dev-1")
    device_link.register_device_raw("dev-2")
    _publish("0.2.0", 2, targets=["dev-1", "dev-2"])

    rel = _repo("latest_for", "dev-1", 1)
    assert rel is not None
    assert rel["version"] == "0.2.0"
    assert _repo("latest_for", "dev-1", 2) is None  # 同版本号不重复推
    assert _repo("latest_for", "dev-3", 1) is None  # 未在目标列表


def test_force_release_semantics(fresh_db: str) -> None:
    """force 无视版本号推送，安装确认后停止；rearm 重新生效；常规发布不受确认影响。"""
    device_link.register_device_raw("dev-loop")
    _publish("0.2.5", 7, force=True, targets=["dev-loop"])

    rel = _repo("latest_for", "dev-loop", 7)
    assert rel is not None
    assert rel["force"] is True

    _repo("mark_installed_upto", "dev-loop", 7)
    assert _repo("latest_for", "dev-loop", 7) is None

    assert _repo("rearm", "dev-loop", "0.2.5") == (True, 1)
    rel = _repo("latest_for", "dev-loop", 7)
    assert rel is not None
    assert rel["version"] == "0.2.5"

    _publish("0.3.0", 8)
    rel = _repo("latest_for", "dev-loop", 7)
    assert rel is not None
    assert rel["version"] == "0.3.0"


def test_force_higher_version_wins_over_normal(fresh_db: str) -> None:
    _publish("0.2.0", 2)
    _publish("0.2.0", 2, force=True, targets=["dev-1"])

    rel = _repo("latest_for", "dev-1", 1)
    assert rel is not None
    assert rel["force"] is True


def test_mark_installed_upto_records_only_the_reported_version(fresh_db: str) -> None:
    """安装确认只记真实上报的版本：更早的非 force 发布不得伪造安装记录。"""
    device_link.register_device_raw("dev-x")
    _publish("0.1.0", 1)
    _publish("0.2.0", 2)

    _repo("mark_installed_upto", "dev-x", 2)
    assert _repo("is_installed", "dev-x", "0.2.0")
    assert not _repo("is_installed", "dev-x", "0.1.0")
    assert not _repo("is_installed", "dev-y", "0.2.0")


def test_delete_release(fresh_db: str) -> None:
    _publish("0.2.0", 2)

    assert _repo("delete_release", "0.2.0") is True
    assert _repo("delete_release", "0.2.0") is False
    assert (
        _repo(
            "list_releases",
        )
        == []
    )


# ── 服务层：路径安全与保留裁剪 ──


@pytest.mark.parametrize(
    "malicious",
    [
        "../../etc/passwd",
        "..",
        ".",
        "0.2.5/../../secret",
        "0.2.5/apk",
        "0.2",
        "0.2.5.6",
        "v0.2.5",
        "0.2.5 ",
        "0.2.5\n",
        "",
        "0.2.5;id",
    ],
)
def test_release_path_rejects_illegal_version(malicious: str) -> None:
    """版本号参与文件路径拼接，非法形状在 service 层也被拒绝（目录穿越防线）。"""
    with pytest.raises(service.InvalidVersionError):
        service.release_path(malicious)


def test_release_path_accepts_semver() -> None:
    path = service.release_path("0.3.1")

    assert path.name == "0.3.1.apk"


def test_store_release_writes_file_and_returns_sha256(ota_dir: Path) -> None:
    sha = service.store_release("0.1.0", b"apk-bytes")

    assert len(sha) == 64
    assert (ota_dir / "0.1.0.apk").read_bytes() == b"apk-bytes"


def test_prune_keeps_recent_and_sweeps_orphans(ota_dir: Path) -> None:
    _publish("0.1.0", 1)
    _publish("0.1.1", 2)
    _publish("0.1.2", 3)
    (ota_dir / "0.0.9.apk").write_bytes(b"orphan")

    with _db() as session:
        removed = service.prune_releases(session, keep=2)

    assert "0.1.0" in removed
    assert "0.0.9" in removed
    assert not (ota_dir / "0.1.0.apk").exists()
    assert not (ota_dir / "0.0.9.apk").exists()
    assert (ota_dir / "0.1.1.apk").exists()
    assert [
        rel["version"]
        for rel in _repo(
            "list_releases",
        )
    ] == ["0.1.2", "0.1.1"]


def test_prune_with_keep_larger_than_count_is_noop(ota_dir: Path) -> None:
    _publish("0.1.0", 1)

    with _db() as session:
        assert service.prune_releases(session, keep=5) == []
    assert (ota_dir / "0.1.0.apk").exists()


# ── API 层：manifest、下载、上传、rearm、下架 ──


def test_manifest_reports_up_to_date_without_release(client: TestClient) -> None:
    r = client.get("/ota/manifest", params={"device_id": "dev-ota-1", "version_code": 6})

    assert r.json() == {"up_to_date": True}


def test_manifest_reports_update_with_frozen_url_and_size(client: TestClient, ota_dir: Path) -> None:
    """manifest 是设备硬编码契约，字段集逐项断言：设备端在发起下载前就读 sha256，
    缺任一字段都会让升级在下载前静默中止（2026-10-02 实际发生，设备卡在旧版）。
    """
    _publish("0.2.5", 7, targets=["dev-ota-1"])

    r = client.get("/ota/manifest", params={"device_id": "dev-ota-1", "version_code": 6})

    body: dict[str, Any] = r.json()
    assert body["up_to_date"] is False
    assert body["version"] == "0.2.5"
    assert body["version_code"] == 7
    assert body["url"] == "/api/v1/ota/releases/0.2.5/download"
    assert body["sha256"] == "0" * 64
    assert body["size"] == len(b"apk-of-0.2.5")
    assert body["force"] is False
    assert body["rearm_epoch"] == 0


def test_manifest_requires_query_params(client: TestClient) -> None:
    """device_id 与 version_code 是必填 query：缺了当场 422。"""
    assert client.get("/ota/manifest").status_code == 422


def test_manifest_without_release_file_reports_up_to_date(client: TestClient, ota_dir: Path) -> None:
    """库里有记录、文件却不在：当作没有更新，不给设备一个下不动的地址。"""
    _repo("insert_release", "1.2.3", 8, "b" * 64, force=False, target=["dev-ota-2"])

    r = client.get("/ota/manifest", params={"device_id": "dev-ota-2", "version_code": 6})

    assert r.json() == {"up_to_date": True}


def test_download_serves_apk_and_validates_version(client: TestClient, ota_dir: Path) -> None:
    _publish("0.2.5", 7)

    ok = client.get("/api/v1/ota/releases/0.2.5/download")
    assert ok.status_code == 200
    assert ok.content == b"apk-of-0.2.5"

    assert client.get("/api/v1/ota/releases/9.9.9/download").status_code == 404  # 格式合法但未发布
    assert client.get("/api/v1/ota/releases/no-such/download").status_code == 422  # 格式非法，HTTP 边界拦截


def test_upload_publishes_and_notifies_target_devices(
    client: TestClient,
    admin_headers: dict[str, str],
    ota_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """上传登记发布并向在线目标设备即时推送；离线设备不补推。"""
    from app.core.connections import manager

    device_link.register_device_raw("dev-target-1")
    monkeypatch.setattr(
        manager,
        "_connections",
        {"dev-target-1": device_link.FakeGatewayWS(), "dev-other-9": device_link.FakeGatewayWS()},
    )

    r = client.post(
        "/api/v1/ota/releases",
        headers=admin_headers,
        data={"version": "0.2.5", "version_code": 7, "target": "dev-target-1"},
        files={"file": ("ntu-shower-0.2.5.apk", io.BytesIO(apk.build_apk("0.2.5", 7)), "application/octet-stream")},
    )

    assert r.status_code == 200
    body = r.json()
    assert body["notified_devices"] == ["dev-target-1"]
    assert len(body["sha256"]) == 64
    manifest = client.get("/ota/manifest", params={"device_id": "dev-target-1", "version_code": 6}).json()
    assert manifest["up_to_date"] is False


def test_upload_rejects_apk_whose_content_version_differs(
    client: TestClient,
    admin_headers: dict[str, str],
    ota_dir: Path,
) -> None:
    """发布声明与 APK 内容版本不一致即拒：正是 2026-10-24 全线空转循环的根因。"""
    r = client.post(
        "/api/v1/ota/releases",
        headers=admin_headers,
        data={"version": "0.4.40", "version_code": 84},
        files={"file": ("stale.apk", io.BytesIO(apk.build_apk("0.4.39", 83)), "application/octet-stream")},
    )

    assert r.status_code == 422
    assert r.json()["type"].endswith("/problems/ota-apk-mismatch")
    assert client.get("/api/v1/ota/releases", headers=admin_headers).json() == []


def test_upload_rejects_unreadable_apk(client: TestClient, admin_headers: dict[str, str], ota_dir: Path) -> None:
    r = client.post(
        "/api/v1/ota/releases",
        headers=admin_headers,
        data={"version": "0.4.40", "version_code": 84},
        files={"file": ("broken.apk", io.BytesIO(b"garbage"), "application/octet-stream")},
    )

    assert r.status_code == 422
    assert r.json()["type"].endswith("/problems/ota-apk-mismatch")


def test_upload_requires_admin(client: TestClient, ops_headers: dict[str, str]) -> None:
    assert client.post("/api/v1/ota/releases").status_code == 401
    assert client.post("/api/v1/ota/releases", headers=ops_headers).status_code == 403


def test_upload_rejects_oversize(
    client: TestClient,
    admin_headers: dict[str, str],
    ota_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(config_module.settings, "max_ota_bytes", 8)

    r = client.post(
        "/api/v1/ota/releases",
        headers=admin_headers,
        data={"version": "9.9.9", "version_code": 99},
        files={"file": ("big.apk", b"x" * 9)},
    )

    assert r.status_code == 413
    assert r.json()["type"].endswith("/problems/release-too-large")


def test_upload_rejects_illegal_version_in_form(client: TestClient, admin_headers: dict[str, str]) -> None:
    """版本号在 HTTP 边界即按形状校验：不合法的进不了存储层。"""
    r = client.post(
        "/api/v1/ota/releases",
        headers=admin_headers,
        data={"version": "no-such", "version_code": 1},
        files={"file": ("x.apk", b"PK")},
    )

    assert r.status_code == 422


def test_delete_release_removes_row_and_file(client: TestClient, admin_headers: dict[str, str], ota_dir: Path) -> None:
    _publish("0.1.0", 1)

    r = client.delete("/api/v1/ota/releases/0.1.0", headers=admin_headers)
    assert r.status_code == 200
    assert r.json()["deleted"] is True
    assert not (ota_dir / "0.1.0.apk").exists()
    assert client.delete("/api/v1/ota/releases/0.1.0", headers=admin_headers).json()["deleted"] is False


def test_rearm_endpoint_increments_epoch_with_or_without_confirmation(
    client: TestClient, admin_headers: dict[str, str], ota_dir: Path
) -> None:
    """无论是否有安装确认，每次有效 rearm 都递增该设备的重推世代。"""
    device_link.register_device_raw("dev-rearm-1")
    _publish("0.3.1", 8, force=True)

    first = client.post("/api/v1/ota/releases/0.3.1/rearm", headers=admin_headers, json={"device_id": "dev-rearm-1"})
    assert first.status_code == 200
    assert first.json() == {"version": "0.3.1", "device_id": "dev-rearm-1", "rearmed": True, "rearm_epoch": 1}
    manifest = client.get("/ota/manifest", params={"device_id": "dev-rearm-1", "version_code": 8}).json()
    assert manifest["rearm_epoch"] == 1

    second = client.post("/api/v1/ota/releases/0.3.1/rearm", headers=admin_headers, json={"device_id": "dev-rearm-1"})
    assert second.json()["rearmed"] is True
    assert second.json()["rearm_epoch"] == 2


def test_rearm_rejects_non_force_release(client: TestClient, admin_headers: dict[str, str]) -> None:
    """rearm 只对 force 发布有意义：普通发布靠 version_code 判定，删确认行是假操作，显式 422。"""
    device_link.register_device_raw("dev-rearm-2")
    _publish("0.3.2", 9)
    _repo("mark_installed_upto", "dev-rearm-2", 9)

    r = client.post("/api/v1/ota/releases/0.3.2/rearm", headers=admin_headers, json={"device_id": "dev-rearm-2"})

    assert r.status_code == 422
    assert r.json()["type"].endswith("/problems/release-not-force")


def test_upload_rejects_non_increasing_version_code(
    client: TestClient, admin_headers: dict[str, str], ota_dir: Path
) -> None:
    """非 force 发布的 version_code 必须大于当前最大：更小的永远不会被拉取，是死发布。
    force 豁免——调试重发同一版本正是它的用途。
    """
    _publish("0.5.0", 50)

    stale = client.post(
        "/api/v1/ota/releases",
        headers=admin_headers,
        data={"version": "0.4.9", "version_code": 49},
        files={"file": ("old.apk", io.BytesIO(apk.build_apk("0.4.9", 49)), "application/octet-stream")},
    )
    assert stale.status_code == 422
    assert stale.json()["type"].endswith("/problems/release-version-not-increasing")

    forced = client.post(
        "/api/v1/ota/releases",
        headers=admin_headers,
        data={"version": "0.4.9", "version_code": 49, "force": "true"},
        files={"file": ("old.apk", io.BytesIO(apk.build_apk("0.4.9", 49)), "application/octet-stream")},
    )
    assert forced.status_code == 200


def test_upload_rejects_unknown_or_retired_target(
    client: TestClient, admin_headers: dict[str, str], ota_dir: Path
) -> None:
    """target 指向不存在或已停用的设备 = 发布静默永不生效，在闸门里拒掉并列出无效 id。"""
    device_link.register_device_raw("dev-gone-1")
    assert client.patch("/api/v1/devices/dev-gone-1", headers=admin_headers, json={"retired": True}).status_code == 200

    apk_bytes = io.BytesIO(apk.build_apk("0.6.0", 60))
    ghost = client.post(
        "/api/v1/ota/releases",
        headers=admin_headers,
        data={"version": "0.6.0", "version_code": 60, "target": "dev-ghost-1,dev-gone-1"},
        files={"file": ("x.apk", apk_bytes, "application/octet-stream")},
    )

    assert ghost.status_code == 422
    body = ghost.json()
    assert body["type"].endswith("/problems/release-target-invalid")
    assert "dev-ghost-1" in body["detail"]
    assert "dev-gone-1" in body["detail"]


def test_release_list_requires_ota_read(client: TestClient, admin_headers: dict[str, str], ota_dir: Path) -> None:
    """清单不是设备的消费面（设备走 manifest），收回管理面：无身份 401。"""
    _publish("0.2.0", 2)

    assert client.get("/api/v1/ota/releases").status_code == 401
    releases = client.get("/api/v1/ota/releases", headers=admin_headers).json()
    assert any(rel["version"] == "0.2.0" for rel in releases)
