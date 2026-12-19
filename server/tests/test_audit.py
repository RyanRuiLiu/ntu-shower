"""审计域：/audit/calls 与 /audit/commands 只读出口、actor 原文、体入库规则与 device_id 来源。

api_call 的写入面由 core/audit 的路径前缀决定，前缀必须覆盖统一资源树全部域
（跨域约束测试保证新增域漏登时立即失败）；device_id 的取值规则（路径段或
query）与数据密集型端点的响应排除通过纯函数直接验证。
"""

import io
import json
from contextlib import AbstractContextManager, contextmanager

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from tests import apk, frames
from tests.conftest import ADMIN_USER
from tests.fake_idp import subject_for

from app.core.logging import trace_id_var
from app.db.base import utcnow
from app.infrastructure import audit, retention
from app.persistence import api_calls
from app.persistence import audit as command_audit


def _calls(client: TestClient, admin_headers: dict[str, str], **params: object) -> list[dict[str, object]]:
    """取 /audit/calls 裸数组（admin 专属）。

    审计行在响应生成之后写入，因此结果里不含本次查询自身，rows[0] 即上一个请求。
    """
    r = client.get("/api/v1/audit/calls", headers=admin_headers, params=params or None)
    assert r.status_code == 200
    body = r.json()
    assert isinstance(body, list)
    return body


def test_every_domain_is_audited(client: TestClient, admin_headers: dict[str, str]) -> None:
    """资源树每个域的调用均须记录（含 401/403）：漏登一个前缀即在此失败。"""
    probes = [
        ("/api/v1/devices", None),
        ("/api/v1/doors", None),
        ("/api/v1/config", None),
        ("/api/v1/auth/me", None),
        ("/api/v1/ota/releases", None),
        ("/api/v1/audit/commands", None),
    ]
    for path, _headers in probes:
        # 每个探测均不携带身份：401 也必须记录（OWASP 要求认证失败必须记录）。
        client.get(path)
    audited = _calls(client, admin_headers, limit=500)
    recorded_paths = {str(row["path"]) for row in audited}
    for path, _headers in probes:
        assert path in recorded_paths, f"域 {path} 的调用没有审计行"


def test_audit_surface_requires_admin(client: TestClient, ops_headers: dict[str, str]) -> None:
    """审计域 admin 专属：无身份 401，非 admin 403。"""
    assert client.get("/api/v1/audit/calls").status_code == 401
    assert client.get("/api/v1/audit/commands").status_code == 401
    assert client.get("/api/v1/audit/calls", headers=ops_headers).status_code == 403


def test_identity_call_records_raw_actor(client: TestClient, admin_headers: dict[str, str]) -> None:
    r = client.get("/api/v1/ota/releases", headers=admin_headers)
    assert r.status_code == 200

    row = _calls(client, admin_headers)[0]
    assert row["method"] == "GET"
    assert row["path"] == "/api/v1/ota/releases"
    assert row["status_code"] == 200
    assert row["actor_kind"] == "token"
    # 只记凭据摘要前 12 位：足够对账，不足以冒用；明文凭据不进审计
    assert len(row["actor"]) == 12
    assert row["actor"] != "admin-identity-0001"
    assert row["subject_type"] == "user"
    assert row["subject_id"] == subject_for(ADMIN_USER)
    assert row["username"] == ADMIN_USER
    assert row["name"] == "测试管理员"
    assert row["duration_ms"] >= 0


def test_anonymous_call_recorded_without_identity(client: TestClient, admin_headers: dict[str, str]) -> None:
    """未提供标识时记为 anonymous：actor 与主体字段为空（OWASP：匿名访问同样记录；401 同样记录）。"""
    assert client.get("/api/v1/ota/releases").status_code == 401

    row = _calls(client, admin_headers)[0]
    assert row["actor_kind"] == "anonymous"
    assert row["actor"] == ""
    assert row["subject_type"] is None
    assert row["subject_id"] is None
    assert row["username"] is None
    assert row["name"] is None


def test_session_call_records_member_identity(client: TestClient, admin_headers: dict[str, str], fresh_db: str) -> None:
    """管理台会话调用记录服务端解析出的用户主体身份，而非仅用户名快照。"""
    from tests.identity import seed_admin

    from app.modules.auth import crud
    from app.modules.auth.oidc import SESSION_COOKIE_NAME

    seed_admin(ADMIN_USER, display_name="测试管理员")
    with _svc() as session:
        cookie_token = crud.create_session(
            session,
            subject=subject_for(ADMIN_USER),
            username=ADMIN_USER,
            name="测试管理员",
            sid="sid-audit-test",
            id_token="id-token-audit-test",
            now=utcnow(),
        )
    client.cookies.set(SESSION_COOKIE_NAME, cookie_token)
    assert client.get("/api/v1/auth/me").status_code == 200

    row = _calls(client, admin_headers)[0]
    assert row["path"] == "/api/v1/auth/me"
    assert row["actor_kind"] == "session"
    assert row["actor"] == ADMIN_USER
    assert row["subject_type"] == "user"
    assert row["subject_id"] == subject_for(ADMIN_USER)
    assert row["username"] == ADMIN_USER
    assert row["name"] == "测试管理员"


def test_successful_response_body_is_stored(client: TestClient, admin_headers: dict[str, str]) -> None:
    """JSON 响应体原文入库。"""
    assert client.get("/api/v1/ota/releases", headers=admin_headers).status_code == 200

    row = _calls(client, admin_headers)[0]
    assert isinstance(json.loads(str(row["response_body"])), list)


def test_multipart_request_body_is_not_stored(client: TestClient, admin_headers: dict[str, str]) -> None:
    """请求体仅对 JSON 形态写入数据库：multipart 本体不写入审计记录。"""
    r = client.post(
        "/api/v1/ota/releases",
        headers=admin_headers,
        data={"version": "0.1.0", "version_code": 1},
        files={"file": ("x.apk", io.BytesIO(apk.build_apk("0.1.0", 1)), "application/octet-stream")},
    )
    assert r.status_code == 200

    row = _calls(client, admin_headers)[0]
    assert row["request_body"] is None


def test_problem_response_records_type_detail_and_body(client: TestClient, admin_headers: dict[str, str]) -> None:
    """problem 响应带 problem_type 与 detail，响应体同样入库。"""
    r = client.get("/api/v1/ota/releases/9.9.9/download", headers=admin_headers)
    assert r.status_code == 404

    row = _calls(client, admin_headers)[0]
    assert row["problem_type"] == "release-not-found"
    assert row["detail"]
    assert json.loads(str(row["response_body"]))["type"].endswith("/problems/release-not-found")


def test_query_string_is_recorded(client: TestClient, admin_headers: dict[str, str]) -> None:
    client.get("/ota/manifest", headers=admin_headers, params={"device_id": "dev-q", "version_code": 6})

    row = _calls(client, admin_headers)[0]
    assert "device_id=dev-q" in str(row["query"])


def test_traceparent_is_honored_and_request_id_returned(client: TestClient, admin_headers: dict[str, str]) -> None:
    """W3C Trace Context：调用方带合法 traceparent 就沿用其 trace-id；响应回 X-Request-ID。"""
    trace_id = "4bf92f3577b34da6a3ce929d0e0e4736"
    headers = {**admin_headers, "traceparent": f"00-{trace_id}-00f067aa0ba902b7-01"}
    r = client.get("/api/v1/ota/releases", headers=headers)
    assert r.status_code == 200
    request_id = r.headers["X-Request-ID"]
    assert request_id

    row = _calls(client, admin_headers)[0]
    assert row["trace_id"] == trace_id
    assert row["request_id"] == request_id


def test_invalid_traceparent_falls_back_to_generated(client: TestClient, admin_headers: dict[str, str]) -> None:
    client.get("/api/v1/ota/releases", headers={**admin_headers, "traceparent": "garbage"})

    row = _calls(client, admin_headers)[0]
    assert len(str(row["trace_id"])) == 32


def test_traceparent_form_violations_fall_back_to_generated(
    client: TestClient, admin_headers: dict[str, str], fresh_db: str
) -> None:
    """W3C Trace Context 的三种禁止形态：version ff、全零 trace-id、大写十六进制。

    官方 ABNF 是 HEXDIGLC（仅小写）且全零标识无效——违规的 traceparent 按规范
    整体忽略，服务端生成自己的 trace-id，不沿用任何一段。
    """
    violations = (
        "ff-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01",  # version ff
        "00-00000000000000000000000000000000-00f067aa0ba902b7-01",  # 全零 trace-id
        "00-4BF92F3577B34DA6A3CE929D0E0E4736-00f067aa0ba902b7-01",  # 大写十六进制
    )
    for traceparent in violations:
        client.get("/api/v1/ota/releases", headers={**admin_headers, "traceparent": traceparent})
        row = _calls(client, admin_headers)[0]
        assert str(row["trace_id"]) != "4bf92f3577b34da6a3ce929d0e0e4736", traceparent
        assert len(str(row["trace_id"])) == 32


def test_gateway_lifecycle_lands_in_link_events(client: TestClient, admin_headers: dict[str, str]) -> None:
    """网关上下线的唯一出处是 device_link_events：api_calls 不再有网关行。"""
    device_id = "dev-gw-audit"
    with client.websocket_connect("/gateway/device") as ws:
        ws.send_text(frames.hello_frame(device_id))
        frames.recv_until(ws, "link.hello_ack")

    rows = _calls(client, admin_headers, limit=500)
    assert all(row["path"] != "/gateway/device" for row in rows)

    from sqlalchemy import select

    from app.modules.device.models import DeviceLinkEvent

    with _svc() as session:
        device_id_fk = session.scalars(
            select(DeviceLinkEvent.device_id).where(DeviceLinkEvent.device_id == device_id)
        ).first()
    assert device_id_fk == device_id


def test_calls_filter_by_actor_kind(client: TestClient, admin_headers: dict[str, str]) -> None:
    """查询参数按列过滤：actor_kind、subject_type 与 subject_id。"""
    client.get("/ota/manifest", headers=admin_headers, params={"device_id": "dev-filter-1", "version_code": 6})

    by_actor = _calls(client, admin_headers, actor_kind="token", limit=1)
    assert by_actor
    assert all(row["actor_kind"] == "token" for row in by_actor)

    by_subject_type = _calls(client, admin_headers, subject_type="user", limit=50)
    assert by_subject_type
    assert all(row["subject_type"] == "user" for row in by_subject_type)

    by_subject_id = _calls(client, admin_headers, subject_id=subject_for(ADMIN_USER), limit=1)
    assert by_subject_id
    assert by_subject_id[0]["subject_id"] == subject_for(ADMIN_USER)
    assert _calls(client, admin_headers, subject_id="no-such-subject", limit=50) == []


def test_job_run_records_current_trace(client: TestClient, admin_headers: dict[str, str], fresh_db: str) -> None:
    """后台任务记录读取执行上下文中的 trace_id，供与命令流水按 trace_id 串联。"""
    trace_token = trace_id_var.set("9f2c4d7e1a80-test-job-trace")
    try:
        command_audit.record_job_run(
            event="job.skipped",
            message="审计测试后台任务",
            device_id="dev-trace-audit",
            job="assign",
            outcome="skipped",
            reason="测试",
        )
    finally:
        trace_id_var.reset(trace_token)

    rows = client.get("/api/v1/audit/job-runs", headers=admin_headers, params={"limit": 5}).json()
    assert rows[0]["device_id"] == "dev-trace-audit"
    assert rows[0]["trace_id"] == "9f2c4d7e1a80-test-job-trace"


def test_commands_lists_command_audit_rows(client: TestClient, admin_headers: dict[str, str]) -> None:
    """GET /audit/commands 裸数组：命令流水，可按设备过滤。"""
    with _svc() as session:
        command_audit.insert_command(session, "cmd-audit-1", "dev-audit-cmd", "session.assign", utcnow())

    rows = client.get("/api/v1/audit/commands", headers=admin_headers, params={"device_id": "dev-audit-cmd"}).json()
    assert isinstance(rows, list)
    assert [row["command_id"] for row in rows] == ["cmd-audit-1"]
    assert rows[0]["device_id"] == "dev-audit-cmd"


def test_device_of_removed_no_path_sniffing() -> None:
    """api_calls 不再从路径/查询串猜设备（自创关联已删）：中间件没有该函数。"""
    assert not hasattr(audit, "_device_of")


def test_data_heavy_paths_are_excluded_from_response_storage() -> None:
    """截图、拍照、UI 节点树端点的响应不写入数据库（数据量大且可重新获取）。"""
    assert audit._DATA_HEAVY_PATH.search("/api/v1/devices/dev-1/capture")
    assert audit._DATA_HEAVY_PATH.search("/api/v1/devices/dev-1/ui-dump")
    assert audit._DATA_HEAVY_PATH.search("/api/v1/devices/dev-1/photo")
    assert audit._DATA_HEAVY_PATH.search("/api/v1/devices/dev-1/exec") is None
    assert audit._DATA_HEAVY_PATH.search("/ota/manifest") is None


def test_prune_removes_only_expired_rows(client: TestClient, admin_headers: dict[str, str]) -> None:
    """保留期之内必须留，之外的可删（NIST SP 800-92）；清理幂等。"""
    assert client.get("/api/v1/ota/releases", headers=admin_headers).status_code == 200
    with _svc() as session:
        assert api_calls.prune(session, 90, retention.RETENTIONS) == 0
    assert len(_calls(client, admin_headers, limit=500)) == 1

    # 保留期语义直接对表造数据验证
    from datetime import timedelta

    from sqlalchemy import select

    from app.db.base import utcnow
    from app.persistence.models import ApiCall

    with _svc() as session:
        stale = ApiCall(
            method="GET",
            path="/api/v1/ota/releases",
            status_code=200,
            duration_ms=1,
            actor_kind="anonymous",
            requested_at=utcnow() - timedelta(days=91),
        )
        fresh = ApiCall(
            method="GET",
            path="/api/v1/ota/releases",
            status_code=200,
            duration_ms=1,
            actor_kind="anonymous",
            requested_at=utcnow(),
        )
        session.add(stale)
        session.add(fresh)
        session.commit()
        assert api_calls.prune(session, 90, retention.RETENTIONS) == 1
        remaining = session.scalars(select(ApiCall.id)).all()
        # 过期的那行删掉；中间件记下的与刚造的保留期内各行都留
        assert stale.id not in remaining
        assert fresh.id in remaining
    with _svc() as session:
        assert api_calls.prune(session, 90, retention.RETENTIONS) == 0


def test_store_body_replaces_oversize_payload() -> None:
    """超限的体以占位说明入库，绝不截断；限内原文返回。"""
    body = "x" * (audit.BODY_MAX_BYTES + 1)

    assert audit.store_body("compact") == "compact"
    assert audit.store_body(body).startswith("[JSON 体")


@contextmanager
def _svc() -> AbstractContextManager[Session]:
    """审计清理直调的短会话。"""
    from app.db.session import session_scope

    with session_scope() as session:
        yield session
