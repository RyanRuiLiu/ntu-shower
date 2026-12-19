"""HTTP 调用审计的存储：写行、查询、保留期清理。

审计的存储归持久化层（核心层不向上依赖 auth/db/models），HTTP 侧的采集与装配在
app/infrastructure/audit.py。全部保留表的清理共用一个事务，见 [prune]——登记清单
（infrastructure/retention.py 的 RETENTIONS）横跨各域，不止审计两表。
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any, cast

from sqlalchemy import delete
from sqlalchemy.orm import Session
from typing_extensions import TypedDict

from app.core.logging import request_id_var, trace_id_var
from app.db.base import utcnow
from app.db.session import session_scope
from app.persistence import audit as audit_store


class ApiCallRecord(TypedDict):
    """一行调用审计（`GET /audit/calls` 的行）。

    列即 api_call 表的列；可空字段对应"本行没有该事实"（如匿名调用没有主体）。
    `request_body` 与 `response_body` 为 JSON 体；认证凭据字段在采集阶段脱敏，数据量
    过大的响应为占位说明（见 infrastructure/audit.store_body）。
    """

    requested_at: str
    request_id: str
    trace_id: str
    auth_method: str
    credential_hash: str | None
    subject_type: str | None
    subject_id: str | None
    client_id: str | None
    username: str | None
    name: str | None
    client_ip: str | None
    user_agent: str | None
    method: str
    path: str
    query: str | None
    request_body: str | None
    status_code: int
    duration_ms: int
    problem_type: str | None
    detail: str | None
    response_body: str | None


def record(
    *,
    method: str,
    path: str,
    query: str = "",
    status_code: int = 0,
    duration_ms: int = 0,
    auth_method: str = "",
    credential_hash: str = "",
    subject_type: str = "",
    subject_id: str = "",
    client_id: str = "",
    username: str = "",
    name: str = "",
    client_ip: str = "",
    user_agent: str = "",
    request_body: str = "",
    response_body: str = "",
    problem_type: str = "",
    detail: str = "",
) -> None:
    """写一行 HTTP 审计。关联字段取自中间件置位的 contextvar。

    与命令审计以 trace_id 关联：本行与 command_audit 各带一份，查两边即得全链路。
    `query` 与 `request_body` 中的认证凭据已由中间件脱敏；`detail` 是失败响应的
    中文说明（RFC 9457 的 detail）。
    """
    with session_scope() as session:
        audit_store.insert_api_call(
            session,
            method=method,
            path=path,
            status_code=status_code,
            duration_ms=duration_ms,
            auth_method=auth_method,
            credential_hash=credential_hash or None,
            subject_type=subject_type or None,
            subject_id=subject_id or None,
            client_id=client_id or None,
            username=username or None,
            name=name or None,
            client_ip=client_ip or None,
            user_agent=user_agent or None,
            query=query or None,
            request_body=request_body or None,
            response_body=response_body or None,
            problem_type=problem_type or None,
            detail=detail or None,
            request_id=request_id_var.get(),
            trace_id=trace_id_var.get(),
        )


def list_calls(
    *,
    auth_method: str | None = None,
    subject_type: str | None = None,
    subject_id: str | None = None,
    client_id: str | None = None,
    limit: int = 100,
) -> list[ApiCallRecord]:
    """按时间倒序取审计记录（/api/v1/audit/calls）。"""
    with session_scope() as session:
        return cast(
            "list[ApiCallRecord]",
            audit_store.list_api_calls(
                session,
                auth_method=auth_method,
                subject_type=subject_type,
                subject_id=subject_id,
                client_id=client_id,
                limit=limit,
            ),
        )


def prune(session: Session, retention_days: int, retentions: tuple[tuple[Any, Any], ...]) -> int:
    """删除超过统一保留期的行，返回删除总行数。

    保留期统一单一数值：全部表跟随 `retention_days`（audit_retention_days），
    不按表分散——改一处即全库生效。全部 DELETE 共用一个事务：要么都清、
    要么都不清。各表时刻列均有索引，DELETE 只触及本轮 aged-out 的增量行；
    空闲页的归还由 retention.maybe_vacuum 的夜间窗口承担。

    `retentions` 由调用方（app 根的 retention）传入：保留期清单横跨各域的
    表，持久化层不得反向 import 各域模型，清单住在装配侧。
    """
    removed = 0
    for table, column in retentions:
        cutoff = utcnow() - timedelta(days=retention_days)
        result = session.execute(delete(table).where(column < cutoff))
        removed += int(getattr(result, "rowcount", 0) or 0)
    session.commit()
    return removed


__all__: list[str] = ["ApiCallRecord", "list_calls", "prune", "record"]
