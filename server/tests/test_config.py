"""远程配置：默认值与覆盖合并、只存差异、入参校验、推送回执与 spec 渲染契约。"""

import json
import threading
from typing import Any

import pytest
from fastapi.testclient import TestClient
from tests import device_link

from app.core import config as config_module
from app.db.session import session_scope
from app.modules.config import crud as config_store_persistence
from app.modules.config import store
from app.modules.config.spec import CONFIG_SPECS, ConfigKind

# ── 存储层：默认值、覆盖、只存差异 ──


def test_defaults_come_from_spec_registry(fresh_db: str) -> None:
    with session_scope() as session:
        revision, overrides = store.get_global_overrides(session)

        assert revision == 1
        assert overrides == {}
        effective = store.global_effective(session)
        assert effective["bath_db_archive_enabled"] is True
        assert effective["automation_trace_enabled"] is False


def test_put_global_stores_only_differences(fresh_db: str) -> None:
    """提交整个表单也只留下真正的差异：默认值保持可演进。"""
    with session_scope() as session:
        revision, overrides = store.put_global_overrides(
            session, {"automation_trace_enabled": True, "bath_db_archive_enabled": True}
        )

        assert revision == 2
        # bath_db_archive_enabled 等于默认值，被剔除——只留真正的差异
        assert overrides == {"automation_trace_enabled": True}


def test_update_global_keeps_the_keys_it_did_not_touch(fresh_db: str) -> None:
    """在名单上执行一次增删操作，其余键保持不变。

    `_as_overrides` 判断"哪些配置偏离默认值"时依据**传入的配置**，因此 `augment` 必须
    返回完整的全局有效配置。若只返回被修改项，管理员设置的开关会因"未出现在输入中"
    而被视为默认值剔除，表现为"向名单添加用户后自动结算被关闭"。
    """
    with session_scope() as session:
        store.put_global_overrides(
            session, {"auto_settle_enabled": True, "auto_settle_students": {"9999999001": "000000"}}
        )

        store.update_global(
            session,
            lambda config: {**config, "auto_settle_students": {"9999999001": "000000", "9999999003": "111111"}},
        )

        effective = store.global_effective(session)
        assert effective["auto_settle_enabled"] is True
        assert effective["auto_settle_students"] == {"9999999001": "000000", "9999999003": "111111"}


def test_update_global_drops_a_roster_emptied_back_to_default(fresh_db: str) -> None:
    """名单清空至与默认值相同时，该键从覆盖项中移除并回退默认值，语义一致。"""
    with session_scope() as session:
        store.put_global_overrides(session, {"auto_settle_students": {"9999999001": "000000"}})

        store.update_global(session, lambda config: {**config, "auto_settle_students": {}})

        _revision, overrides = store.get_global_overrides(session)
        assert "auto_settle_students" not in overrides
        assert store.global_effective(session)["auto_settle_students"] == {}


#: 生产环境 `global_config` 中实际存在的覆盖键集合（2026-10-04 只读查询结果，值采用同结构
#: 测试数据；`boot_time_sync_enabled` 于 2026-10-05 改名为 `time_sync_enabled`，覆盖键同步变更）。
#: **生产环境四个开关均为开启状态，四份名单各包含一名用户**，因此下方两项测试基于真实场景：
#: `update_global` 若遗漏任意键，该键将因"等于默认值"被剔除，实际效果等同于关闭功能或删除用户登记。
PRODUCTION_OVERRIDES = {
    "auto_settle_enabled": True,
    "renew_session_enabled": True,
    "renew_wait_enabled": True,
    "hold_enabled": True,
    "automation_trace_enabled": True,
    "time_sync_enabled": True,
    "auto_settle_students": {"9999999001": "000000"},
    "renew_session_students": {"9999999003": "111111"},
    "renew_wait_students": {"9999999002": "000000"},
    "hold_students": {"9999000004": "111111"},
}


def test_update_global_keeps_every_override_that_production_actually_has(fresh_db: str) -> None:
    """修改一份名单，其余九个覆盖键逐键保持不变。

    键集合取自生产环境，并非任意构造；遗漏任意键都会使对应开关或名单回退默认值。
    """
    with session_scope() as session:
        store.put_global_overrides(session, dict(PRODUCTION_OVERRIDES))
        before = store.get_global_overrides(session)[1]
        assert before == PRODUCTION_OVERRIDES, "测试夹具未能完整写入数据库，后续比较不成立"

        new_cert = "9999000005"
        store.update_global(
            session,
            lambda config: {
                **config,
                "auto_settle_students": {**config["auto_settle_students"], new_cert: "000000"},
            },
        )

        after = store.get_global_overrides(session)[1]
        for key, value in before.items():
            if key == "auto_settle_students":
                continue
            assert after[key] == value, f"{key} 被这次登记改动了"
        assert after["auto_settle_students"] == {**before["auto_settle_students"], new_cert: "000000"}


def test_concurrent_joins_keep_every_entry(fresh_db: str) -> None:
    """并发登记不丢失记录。

    `update_global` 为"读取完整配置 → 修改一项 → 写回完整配置"，若三步不在同一锁内，
    两个线程会读取同一份旧名单，后写者将完全覆盖先写者的修改，名单仅保留最后一名用户。
    **必须使用真实线程**：顺序调用每一步均可看到上一步结果，无法验证并发问题。
    """
    cert_nos = [f"2530110{index:03d}" for index in range(16)]
    start = threading.Barrier(len(cert_nos))

    def join(cert_no: str) -> None:
        start.wait()
        with session_scope() as session:  # 会话不可跨线程共享，每个线程独立创建。
            store.update_global(
                session,
                lambda config: {
                    **config,
                    "auto_settle_students": {**config["auto_settle_students"], cert_no: "000000"},
                },
            )

    threads = [threading.Thread(target=join, args=(cert_no,)) for cert_no in cert_nos]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    with session_scope() as session:
        assert set(store.global_effective(session)["auto_settle_students"]) == set(cert_nos)


def test_concurrent_device_overrides_keep_revisions_unique(fresh_db: str) -> None:
    """并发写入设备覆盖：修订号逐次递增且不重复。

    写入侧在线程池中执行（ADR-0029），读—改—写不再由事件循环串行保证。**必须使用真实线程**：
    顺序调用每一步均可看到上一步结果，无法验证覆盖与重号问题。
    """
    device_link.register_device_raw("dev-concurrent")
    workers = 16
    start = threading.Barrier(workers)
    revisions: list[int] = []
    revisions_lock = threading.Lock()

    def write() -> None:
        start.wait()
        with session_scope() as session:
            revision, _overrides = store.put_device_overrides(
                session, "dev-concurrent", {"automation_trace_enabled": True}
            )
        with revisions_lock:
            revisions.append(revision)

    threads = [threading.Thread(target=write) for _ in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(revisions) == list(range(1, workers + 1))
    with session_scope() as session:
        assert store.get_device_overrides(session, "dev-concurrent")[0] == workers


def test_device_overrides_drop_server_keys(fresh_db: str) -> None:
    """设备覆盖包含服务端键时，读取侧将其过滤。

    服务端键在服务器运行且不按设备区分，写入侧（config 域的
    `_validated_device_overrides`）已拒绝该输入。读取侧再次过滤是为确保 `effective(device)`
    与 `global_effective()` 在**构造上**返回相同结果：后台任务依据前者判定，接口依据后者报告状态，
    若结果不一致，表现为"开关已开启但未生效"，且数据库中无异常记录。
    """
    device_link.register_device_raw("dev-A")
    with session_scope() as session:
        # 通过持久化层直接写入数据库，绕过 store 写入入口校验；写入入口本应拒绝服务端键。
        config_store_persistence.put_device(
            session, "dev-A", 7, {"bath_db_archive_enabled": False, "auto_settle_enabled": False}
        )

        _revision, overrides = store.get_device_overrides(session, "dev-A")

        assert overrides == {"bath_db_archive_enabled": False}
        assert (
            store.effective(session, "dev-A")["auto_settle_enabled"]
            == store.global_effective(session)["auto_settle_enabled"]
        )


def test_default_change_reaches_devices_with_overrides(fresh_db: str) -> None:
    """设备覆盖不得阻止全局变更生效：默认值变更后，有覆盖与无覆盖的设备均须同步。"""
    device_link.register_device_raw("dev-A")
    device_link.register_device_raw("dev-B")
    with session_scope() as session:
        store.put_device_overrides(session, "dev-A", {"automation_trace_enabled": True})
        store.put_global_overrides(session, {"bath_db_archive_enabled": False})

        assert store.effective(session, "dev-A")["bath_db_archive_enabled"] is False
        assert store.effective(session, "dev-B")["bath_db_archive_enabled"] is False
        assert store.effective(session, "dev-A")["automation_trace_enabled"] is True


def test_device_override_wins_over_global_default(fresh_db: str) -> None:
    device_link.register_device_raw("dev-1")
    with session_scope() as session:
        store.put_global_overrides(session, {"automation_trace_enabled": False})
        store.put_device_overrides(session, "dev-1", {"automation_trace_enabled": True})

        assert store.effective(session, "dev-1")["automation_trace_enabled"] is True
        assert store.effective(session, "dev-other")["automation_trace_enabled"] is False


def test_device_override_leaves_other_keys_following_global(fresh_db: str) -> None:
    device_link.register_device_raw("dev-1")
    with session_scope() as session:
        store.put_global_overrides(session, {"bath_db_archive_enabled": False})
        store.put_device_overrides(session, "dev-1", {"automation_trace_enabled": True})

        effective = store.effective(session, "dev-1")
        assert effective["automation_trace_enabled"] is True
        assert effective["bath_db_archive_enabled"] is False


def test_device_effective_excludes_server_only_keys(fresh_db: str) -> None:
    """服务端专属键不下发至设备。"""
    with session_scope() as session:
        device_view = store.device_effective(session, "dev-1")

        assert "renew_wait_enabled" not in device_view
        assert "time_sync_enabled" not in device_view
        assert "bath_db_archive_enabled" in device_view


def test_unknown_keys_in_stored_overrides_are_ignored(fresh_db: str) -> None:
    """数据库中存有登记表已不存在的键时，生效值不得包含该键，也不得抛出异常。

    本用例覆盖一条真实失效路径：**删除键定义后，生产数据库中的覆盖记录仍存在**。
    而 `device_effective` 与配置路由的 `_device_scope` 均需按键查询登记表，查询失败将抛出
    KeyError；两处均位于设备上线流程（`link.hello_ack`），表现为设备连接后立即断开。

    通过持久化层直接写库而不调用 `put_*`：这些入口本应拒绝未知键，此处构造的是
    "登记表已变更而数据库未变更"的状态。
    """
    with session_scope() as session:
        store.put_global_overrides(session, {"automation_trace_enabled": True})
        config_store_persistence.put_global(session, 1, {"automation_trace_enabled": True, "gone_key": 1})

        effective = store.global_effective(session)
        assert effective["automation_trace_enabled"] is True
        assert "gone_key" not in effective
        assert store.device_effective(session, "dev-1")["automation_trace_enabled"] is True


def test_put_device_override_bumps_revision(fresh_db: str) -> None:
    device_link.register_device_raw("dev-1")
    with session_scope() as session:
        rev1, _ = store.put_device_overrides(session, "dev-1", {"automation_trace_enabled": True})
        rev2, _ = store.put_device_overrides(session, "dev-1", {"automation_trace_enabled": False})

        assert rev2 > rev1


# ── 校验 ──


def test_validate_rejects_invalid_values(fresh_db: str) -> None:
    """未知键、越界值、类型不符、布尔值冒充整数、映射值非文本均须拒绝。"""
    with pytest.raises(store.InvalidConfigError, match="未知配置键"):
        store.validate({"bogus_key": 1})
    with pytest.raises(store.InvalidConfigError, match="不得小于"):
        store._check_value("example", ConfigKind.INT, 1000, 60000, 999)
    with pytest.raises(store.InvalidConfigError, match="不得大于"):
        store._check_value("example", ConfigKind.INT, 1000, 60000, 60001)
    with pytest.raises(store.InvalidConfigError, match="需要整数"):
        store._check_value("example", ConfigKind.INT, 1000, 60000, True)
    with pytest.raises(store.InvalidConfigError, match="需要布尔值"):
        store.validate({"bath_db_archive_enabled": "yes"})
    with pytest.raises(store.InvalidConfigError, match="需要布尔值"):
        store.validate({"automation_trace_enabled": 42})
    with pytest.raises(store.InvalidConfigError, match="需要映射"):
        store.validate({"renew_wait_students": ["not", "a", "map"]})
    with pytest.raises(store.InvalidConfigError, match="都必须是文本"):
        store.validate({"renew_wait_students": {"2021001": 12345}})


def test_validate_passes_normalized_values(fresh_db: str) -> None:
    assert store._check_value("example", ConfigKind.INT, 1000, 60000, 45000) == 45000
    checked = store.validate(
        {
            "bath_db_archive_enabled": False,
            "automation_trace_enabled": True,
            "renew_wait_students": {"2021001": "pw"},
        }
    )

    assert checked == {
        "bath_db_archive_enabled": False,
        "automation_trace_enabled": True,
        "renew_wait_students": {"2021001": "pw"},
    }


def test_device_defaults_are_registered(fresh_db: str) -> None:
    """设备侧自动化、数据库与采集默认值随登记表生效。"""
    with session_scope() as session:
        effective = store.global_effective(session)

        assert effective["automation_trace_enabled"] is False
        assert effective["bath_db_archive_enabled"] is True
        assert effective["time_sync_enabled"] is False
        assert effective["renew_wait_enabled"] is False


def test_defaults_returns_independent_maps(fresh_db: str) -> None:
    """TEXT_MAP 默认值为可变对象，返回副本以避免污染登记表。"""
    first = store.defaults()
    first["renew_wait_students"]["2021001"] = "pw"

    assert store.defaults()["renew_wait_students"] == {}


def test_describe_covers_every_spec(fresh_db: str) -> None:
    described = store.describe()

    assert len(described) == len(CONFIG_SPECS)
    assert all(
        {"key", "kind", "scope", "default", "title", "description", "minimum", "maximum", "unit", "group"} <= set(item)
        for item in described
    )


# ── API 层：spec 契约、全局与设备配置 ──


def test_config_spec_rendering_contract(client: TestClient, admin_headers: dict[str, str]) -> None:
    """spec 端点渲染登记表：分区、分组与每键的控件元数据。"""
    spec = client.get("/api/v1/config/spec", headers=admin_headers).json()

    # 两个页签按键的适用位置划分：服务端键在服务器运行且不下发；设备键下发至设备。
    assert [s["key"] for s in spec["sections"]] == ["server", "device"]
    assert [s["title"] for s in spec["sections"]] == ["后台任务", "设备下发"]
    groups = {g["key"]: g for g in spec["groups"]}
    assert groups["automation"]["section"] == "device"
    assert groups["renew_wait"]["section"] == "server"
    assert groups["power"]["section"] == "server"
    archive = next(item for item in spec["specs"] if item["key"] == "bath_db_archive_enabled")
    assert archive["kind"] == "bool"
    assert archive["scope"] == "device"
    assert archive["default"] is True
    assert archive["group"] == "bath_db"


def test_device_override_rejects_server_only_keys(
    client: TestClient,
    admin_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    fresh_db: str,
) -> None:
    """服务端键不按设备区分，写入单台设备覆盖时须拒绝。

    若接受该输入：`device_effective` 会将其过滤且永不下发，而 `effective` 会按其生效，
    形成"同一阈值在各设备取值不同"的状态，既无法下发又可在接口中返回。
    """
    # 设备在线但不回应 ack：推送需等待设备，默认 15 秒会导致测试超时。
    monkeypatch.setattr(config_module.settings, "config_ack_timeout_s", 0.2)
    device_id = "dev-no-server-key"

    with device_link.trusted_online(client, device_id, admin_headers):
        rejected = client.put(
            f"/api/v1/devices/{device_id}/config",
            headers=admin_headers,
            json={"config": {"renew_wait_threshold_s": 200}},
        )
        assert rejected.status_code == 422
        assert "renew_wait_threshold_s" in rejected.json()["detail"]

        # 设备域的键照旧可以覆盖
        accepted = client.put(
            f"/api/v1/devices/{device_id}/config",
            headers=admin_headers,
            json={"config": {"automation_trace_enabled": True}},
        )
        assert accepted.status_code == 200
        override = client.get(f"/api/v1/devices/{device_id}/config", headers=admin_headers).json()
        assert override["overrides"] == {"automation_trace_enabled": True}


def test_config_surface_requires_admin(client: TestClient, ops_headers: dict[str, str]) -> None:
    """配置域整个是 admin 面：无身份 401，非 admin 403。"""
    assert client.get("/api/v1/config").status_code == 401
    assert client.get("/api/v1/config/spec", headers=ops_headers).status_code == 403
    assert client.put("/api/v1/config", json={"config": {}}).status_code == 401


def test_global_config_roundtrip(client: TestClient, admin_headers: dict[str, str]) -> None:
    r = client.get("/api/v1/config", headers=admin_headers)
    assert r.status_code == 200
    assert r.json()["revision"] == 1

    updated = client.put("/api/v1/config", headers=admin_headers, json={"config": {"automation_trace_enabled": True}})
    assert updated.status_code == 200
    assert updated.json()["revision"] == 2

    global_cfg = client.get("/api/v1/config", headers=admin_headers).json()
    assert global_cfg["config"]["automation_trace_enabled"] is True
    assert global_cfg["config"]["bath_db_archive_enabled"] is True  # 未覆盖的键仍是默认值


def test_global_update_rejects_invalid_values(client: TestClient, admin_headers: dict[str, str]) -> None:
    unknown = client.put("/api/v1/config", headers=admin_headers, json={"config": {"nonexistent_key": 1}})
    assert unknown.status_code == 422
    assert unknown.json()["type"].endswith("/problems/invalid-config")

    wrong_type = client.put(
        "/api/v1/config", headers=admin_headers, json={"config": {"automation_trace_enabled": "yes"}}
    )
    assert wrong_type.status_code == 422


def test_global_update_returns_noticed_devices(
    client: TestClient,
    admin_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PUT /config 返回 notified 数组：每个在线设备一条推送回执，没有在线设备则为空。"""
    monkeypatch.setattr(config_module.settings, "config_ack_timeout_s", 0.2)

    empty = client.put("/api/v1/config", headers=admin_headers, json={"config": {"automation_trace_enabled": True}})
    assert empty.status_code == 200
    assert empty.json()["notified"] == []

    from app.core.connections import manager

    monkeypatch.setattr(manager, "_connections", {"dev-cfg-anon": device_link.FakeGatewayWS()})
    notified = client.put(
        "/api/v1/config", headers=admin_headers, json={"config": {"bath_db_archive_enabled": False}}
    ).json()["notified"]
    assert notified == [{"device_id": "dev-cfg-anon", "notified": True, "applied": False, "reason": "ack timeout"}]


def test_device_config_ack_round_trip(
    client: TestClient,
    admin_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """设备在线并回 ack：推送已送达且已生效。"""
    monkeypatch.setattr(config_module.settings, "config_ack_timeout_s", 2.0)
    outcome: dict[str, Any] = {}

    with device_link.trusted_online(client, "dev-cfg-ack", admin_headers) as ws:

        def call() -> None:
            outcome["r"] = client.put(
                "/api/v1/devices/dev-cfg-ack/config",
                headers=admin_headers,
                json={"config": {"automation_trace_enabled": True}},
            )

        thread = threading.Thread(target=call)
        thread.start()
        while True:
            frame = json.loads(ws.receive_text())
            if frame["type"] == "config.update":
                break
        ws.send_text(
            json.dumps({"v": 1, "type": "config.update_ack", "id": "ack-1", "ts": "t", "payload": {"revision": 1}})
        )
        thread.join(timeout=10)

    body = outcome["r"].json()
    assert outcome["r"].status_code == 200
    assert body["notified"] is True
    assert body["applied"] is True
    assert body["config"]["automation_trace_enabled"] is True


def test_device_config_lifecycle_without_ack(
    client: TestClient,
    admin_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """设备在线但不应答：notified 为真、applied 为假并携带原因；覆盖配置仍正常写入数据库。"""
    monkeypatch.setattr(config_module.settings, "config_ack_timeout_s", 0.2)

    with device_link.trusted_online(client, "dev-cfg-1", admin_headers):
        r = client.put(
            "/api/v1/devices/dev-cfg-1/config",
            headers=admin_headers,
            json={"config": {"automation_trace_enabled": True}},
        )
        body = r.json()
        assert {k: body[k] for k in ("device_id", "revision", "notified", "applied", "reason")} == {
            "device_id": "dev-cfg-1",
            "revision": 1,
            "notified": True,
            "applied": False,
            "reason": "ack timeout",
        }

        override = client.get("/api/v1/devices/dev-cfg-1/config", headers=admin_headers).json()
        assert override["overrides"] == {"automation_trace_enabled": True}
        assert override["config"]["automation_trace_enabled"] is True


def test_device_config_rejected_when_offline(client: TestClient, admin_headers: dict[str, str], fresh_db: str) -> None:
    device_link.register_trusted_device("dev-cfg-off")

    r = client.put("/api/v1/devices/dev-cfg-off/config", headers=admin_headers, json={"config": {}})

    assert r.status_code == 409
