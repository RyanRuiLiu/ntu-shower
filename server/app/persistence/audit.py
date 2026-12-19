"""审计横切层：api_call、command_audit 与 job_run 三张表的模型与存取。

审计属于横切基础设施，不属于业务模块：写入方为全部模块与网关生命周期，读取方为
audit 域的只读接口。本模块保留 CommandAudit 与 JobRun 两张表；ApiCall 的模型位于
models.py，写入与查询位于 api_calls.py。三张表均为仅追加的时间序列，因此每条均包含时刻列与索引；
保留期统一为单一数值（全部表跟随 audit_retention_days，登记与执行见
app/infrastructure/retention.py 的 RETENTIONS 与 api_calls.prune）。设备网关连接与断开事实
的唯一来源是 devices 的 device_link_events，本表不重复记录（同一事实仅保留一处）。

JobRun 的 session_id 外键指向 door_sessions（字符串表名，无需导入会话模型）：
审计记录引用业务记录，业务记录不反向依赖审计层。
"""

from __future__ import annotations

import json
from collections.abc import Collection
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, ForeignKey, Index, Integer, String, Text, func, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.contracts import AuthMethod, CommandAuditRecord, CommandStatus, JobOutcome, SubjectType
from app.contracts import JobRun as JobRunView
from app.core import outcomes, reason_codes
from app.core.clock import format_rfc3339
from app.core.logging import log_event, trace_id_var
from app.db.base import Base, CreatedAtMixin, UtcDateTime, enum_column, utcnow
from app.db.session import session_scope
from app.persistence.models import ApiCall


class CommandAudit(CreatedAtMixin, Base):
    """下发给设备的命令及其终态，保留期跟随 audit_retention_days 配置（默认 90 天）。"""

    __tablename__ = "command_audits"
    __table_args__ = (Index("ix_command_audits_device_id_created_at", "device_id", "created_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    #: 端到端幂等标识，重复投递不会生成第二条记录。
    command_id: Mapped[str] = mapped_column(String(64), unique=True)
    device_id: Mapped[str | None] = mapped_column(String(64), default=None)
    action: Mapped[str] = mapped_column(String(64))
    params: Mapped[dict[str, Any] | None] = mapped_column(JSON, default=None)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, index=True, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(UtcDateTime, default=None)
    status: Mapped[CommandStatus | None] = mapped_column(enum_column(CommandStatus, "command_status"), default=None)
    reason_code: Mapped[str | None] = mapped_column(String(64), default=None)
    terminal_message: Mapped[str | None] = mapped_column(Text, default=None)
    trace_id: Mapped[str] = mapped_column(String(64), default="")
    #: 命令发起来源：`api` 或内部任务的 `模块.任务` 标识；历史行为 None。
    origin: Mapped[str | None] = mapped_column(String(64), default=None)
    #: 设备在成功时回传的数据，字段名由 core.outcomes.ACTION_DATA 登记；
    #: 与 device.command_result 帧及 CommandOutcome.data 使用同一术语。
    data: Mapped[dict[str, Any] | None] = mapped_column(JSON, default=None)


class JobRun(CreatedAtMixin, Base):
    """后台任务的一次执行记录，保留期跟随 audit_retention_days。"""

    __tablename__ = "job_runs"
    __table_args__ = (Index("ix_job_runs_device_id_occurred_at", "device_id", "occurred_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(UtcDateTime, index=True)
    device_id: Mapped[str | None] = mapped_column(String(64), default=None)
    door_no: Mapped[int | None] = mapped_column(Integer, default=None)
    session_id: Mapped[int | None] = mapped_column(ForeignKey("door_sessions.id", ondelete="SET NULL"), default=None)
    cert_no: Mapped[str | None] = mapped_column(String(32), default=None)
    job: Mapped[str] = mapped_column(String(32))
    action: Mapped[str | None] = mapped_column(String(32), default=None)
    outcome: Mapped[JobOutcome] = mapped_column(enum_column(JobOutcome, "job_outcome"))
    reason: Mapped[str | None] = mapped_column(String(128), default=None)
    threshold_s: Mapped[int | None] = mapped_column(Integer, default=None)
    trace_id: Mapped[str | None] = mapped_column(String(64), default=None)


def _dumps(value: dict[str, Any] | None) -> str | None:
    if value is None:
        return None
    return json.dumps(value, ensure_ascii=False)


def insert_command(
    session: Session,
    command_id: str,
    device_id: str,
    action: str,
    created_at: datetime,
    trace_id: str = "",
    params: dict[str, Any] | None = None,
    *,
    origin: str,
) -> None:
    if not origin:
        msg = "命令审计必须记录来源"
        raise ValueError(msg)
    session.add(
        CommandAudit(
            command_id=command_id,
            device_id=device_id or None,
            action=action,
            created_at=created_at,
            trace_id=trace_id,
            origin=str(origin),
            params=params,
        )
    )
    session.commit()


def finish(
    session: Session,
    command_id: str,
    status: CommandStatus,
    reason_code: str,
    terminal_message: str,
    finished_at: datetime,
    data: dict[str, Any] | None = None,
) -> None:
    row = session.scalars(select(CommandAudit).where(CommandAudit.command_id == command_id)).one_or_none()
    if row is None:
        return
    row.finished_at = finished_at
    row.status = status
    row.reason_code = reason_code
    row.terminal_message = terminal_message
    row.data = data
    session.commit()


def abort_pending(session: Session, now: datetime) -> int:
    """启动时收尾上一进程遗留的 pending 命令，返回受影响行数。"""
    rows = session.scalars(select(CommandAudit).where(CommandAudit.status.is_(None))).all()
    for row in rows:
        row.finished_at = now
        row.status = CommandStatus(outcomes.FAILED.value)
        row.reason_code = reason_codes.COMMAND_ABORTED.code
        row.terminal_message = "服务重启，命令未收尾"
    session.commit()
    return len(rows)


def list_commands(session: Session, device_id: str | None = None, limit: int = 50) -> list[CommandAuditRecord]:
    statement = select(CommandAudit).order_by(CommandAudit.id.desc()).limit(limit)
    if device_id:
        statement = statement.where(CommandAudit.device_id == device_id)
    rows = list(session.scalars(statement).all())
    trace_ids = {row.trace_id for row in rows if row.trace_id}
    calls_by_trace: dict[str, dict[str, str | None]] = {}
    if trace_ids:
        calls = session.execute(
            select(
                ApiCall.trace_id,
                ApiCall.auth_method,
                ApiCall.subject_type,
                ApiCall.subject_id,
                ApiCall.client_id,
                ApiCall.username,
                ApiCall.name,
            )
            .where(ApiCall.trace_id.in_(trace_ids))
            .order_by(ApiCall.id.desc())
        ).all()
        for trace_id, auth_method, subject_type, subject_id, client_id, username, name in calls:
            calls_by_trace.setdefault(
                trace_id,
                {
                    "auth_method": str(auth_method) if auth_method else None,
                    "subject_type": str(subject_type) if subject_type else None,
                    "subject_id": subject_id,
                    "client_id": client_id,
                    "username": username,
                    "name": name,
                },
            )
    empty_actor: dict[str, str | None] = {
        "auth_method": None,
        "subject_type": None,
        "subject_id": None,
        "client_id": None,
        "username": None,
        "name": None,
    }
    records: list[CommandAuditRecord] = []
    for row in rows:
        actor = calls_by_trace.get(row.trace_id, empty_actor)
        records.append(
            {
                "command_id": row.command_id,
                "device_id": row.device_id,
                "action": row.action,
                "params": _dumps(row.params),
                "created_at": format_rfc3339(row.created_at),
                "finished_at": format_rfc3339(row.finished_at) if row.finished_at else None,
                "status": str(row.status) if row.status else None,
                "reason_code": row.reason_code,
                "terminal_message": row.terminal_message,
                "trace_id": row.trace_id or None,
                "origin": row.origin,
                "data": _dumps(row.data),
                "auth_method": actor["auth_method"],
                "subject_type": actor["subject_type"],
                "subject_id": actor["subject_id"],
                "client_id": actor["client_id"],
                "username": actor["username"],
                "name": actor["name"],
            }
        )
    return records


def insert_job_run(
    session: Session,
    device_id: str,
    door_no: int | None,
    cert_no: str | None,
    job: str,
    outcome: JobOutcome,
    occurred_at: datetime,
    *,
    action: str | None = None,
    session_id: int | None = None,
    reason: str = "",
    threshold_s: int | None = None,
    trace_id: str | None = None,
) -> None:
    session.add(
        JobRun(
            occurred_at=occurred_at,
            device_id=device_id or None,
            door_no=door_no,
            session_id=session_id,
            cert_no=cert_no,
            job=job,
            outcome=outcome,
            action=action,
            reason=reason or None,
            threshold_s=threshold_s,
            trace_id=trace_id or None,
        )
    )
    session.commit()


def record_job_run(
    *,
    event: str,
    message: str,
    device_id: str,
    job: str,
    outcome: str,
    level: str = "INFO",
    door_no: int | None = None,
    cert_no: str | None = None,
    action: str | None = None,
    session_id: int | None = None,
    reason: str = "",
    threshold_s: int | None = None,
    extra: dict[str, object] | None = None,
) -> None:
    """后台任务终态的唯一写入路径：日志与 job_runs 表共用同一路径。

    sessions（自动结算与续期）与 power（电源计划）两个域共用；分散在各域分别写入
    会导致"记录了日志但未写入数据表"的不一致。`event` 为完整日志事件名（各域自带
    前缀，如 `job.settled`、`power.hold-applied`）；`extra` 仅写入日志（状态码与
    设备原始说明等供人工查看的细节）。door_no、cert_no 为设备级记录的可空事实：不针对
    某个喷头（例如 hold 施加）时为 None，不设置占位值。
    """
    log_fields: dict[str, object] = {"device_id": device_id, "job": job, **(extra or {})}
    if door_no is not None:
        log_fields.setdefault("door_no", door_no)
    if cert_no:
        log_fields.setdefault("cert_no", cert_no)
    log_event(level, event, message, **log_fields)
    with session_scope() as session:
        insert_job_run(
            session,
            occurred_at=utcnow(),
            device_id=device_id,
            door_no=door_no,
            cert_no=cert_no,
            job=job,
            outcome=JobOutcome(outcome),
            action=action,
            session_id=session_id,
            reason=reason,
            threshold_s=threshold_s,
            trace_id=trace_id_var.get(),
        )


def _job_run_view(row: JobRun) -> JobRunView:
    """将模型记录转换为视图字典；构造仅在此处实现，读取方不重复映射字段。"""
    return {
        "id": int(row.id),
        "occurred_at": format_rfc3339(row.occurred_at),
        "device_id": row.device_id,
        "door_no": row.door_no,
        "session_id": row.session_id,
        "cert_no": row.cert_no,
        "job": row.job,
        "action": row.action,
        "outcome": str(row.outcome),
        "reason": row.reason,
        "threshold_s": row.threshold_s,
        "trace_id": row.trace_id,
    }


def list_job_runs(session: Session, device_id: str | None = None, limit: int = 50) -> list[JobRunView]:
    statement = select(JobRun).order_by(JobRun.id.desc()).limit(limit)
    if device_id:
        statement = statement.where(JobRun.device_id == device_id)
    return [_job_run_view(row) for row in session.scalars(statement).all()]


def list_window_job_runs(
    session: Session,
    jobs: Collection[str],
    since: datetime,
    device_id: str | None = None,
) -> list[JobRunView]:
    """按功能集合与时刻窗取行（id 升序），供续期意图派生重放。

    意图的真相是 job_runs 本身（`settled` 行即"结算已成功、等待喷头空闲后补分配"的登记），
    派生按窗口重放这些行。`device_id` 缺省取全部设备：对账轮不按设备枚举，
    一次取回后按设备分组。
    """
    statement = select(JobRun).where(JobRun.job.in_(jobs), JobRun.occurred_at >= since).order_by(JobRun.id.asc())
    if device_id:
        statement = statement.where(JobRun.device_id == device_id)
    return [_job_run_view(row) for row in session.scalars(statement).all()]


def count_pending(session: Session) -> int:
    """未收尾的命令数，供启动自检与测试使用。"""
    return int(session.scalar(select(func.count()).select_from(CommandAudit).where(CommandAudit.status.is_(None))) or 0)


def insert_api_call(
    session: Session,
    *,
    method: str,
    path: str,
    status_code: int,
    duration_ms: int,
    auth_method: str = "",
    credential_hash: str | None = None,
    subject_type: str | None = None,
    subject_id: str | None = None,
    client_id: str | None = None,
    username: str | None = None,
    name: str | None = None,
    client_ip: str | None = None,
    user_agent: str | None = None,
    query: str | None = None,
    request_body: str | None = None,
    response_body: str | None = None,
    problem_type: str | None = None,
    detail: str | None = None,
    request_id: str = "",
    trace_id: str = "",
) -> None:
    """写一行 api_calls 审计。HTTP 请求经中间件写入。"""
    requested_at = utcnow()
    session.add(
        ApiCall(
            method=method,
            path=path,
            status_code=status_code,
            duration_ms=duration_ms,
            auth_method=AuthMethod(auth_method) if auth_method else AuthMethod.NONE,
            credential_hash=credential_hash,
            subject_type=SubjectType(subject_type) if subject_type else None,
            subject_id=subject_id,
            client_id=client_id,
            username=username,
            name=name,
            client_ip=client_ip,
            user_agent=user_agent,
            query=query,
            request_body=request_body,
            response_body=response_body,
            problem_type=problem_type,
            detail=detail,
            request_id=request_id,
            trace_id=trace_id,
            requested_at=requested_at,
        )
    )
    session.commit()


def list_api_calls(
    session: Session,
    *,
    auth_method: str | None = None,
    subject_type: str | None = None,
    subject_id: str | None = None,
    client_id: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """按时间倒序取审计行（/api/v1/audit/calls），requested_at 是 RFC 3339。"""
    stmt = select(ApiCall).order_by(ApiCall.id.desc()).limit(limit)
    if auth_method:
        stmt = stmt.where(ApiCall.auth_method == auth_method)
    if subject_type:
        stmt = stmt.where(ApiCall.subject_type == subject_type)
    if subject_id:
        stmt = stmt.where(ApiCall.subject_id == subject_id)
    if client_id:
        stmt = stmt.where(ApiCall.client_id == client_id)
    rows = session.scalars(stmt).all()
    out: list[dict[str, Any]] = []
    for row in rows:
        out.append(
            {
                "requested_at": format_rfc3339(row.requested_at),
                "request_id": row.request_id,
                "trace_id": row.trace_id,
                "auth_method": str(row.auth_method),
                "credential_hash": row.credential_hash,
                "subject_type": str(row.subject_type) if row.subject_type else None,
                "subject_id": row.subject_id,
                "client_id": row.client_id,
                "username": row.username,
                "name": row.name,
                "client_ip": row.client_ip,
                "user_agent": row.user_agent,
                "method": row.method,
                "path": row.path,
                "query": row.query,
                "request_body": row.request_body,
                "status_code": row.status_code,
                "duration_ms": row.duration_ms,
                "problem_type": row.problem_type,
                "detail": row.detail,
                "response_body": row.response_body,
            }
        )
    return out


__all__: list[str] = [
    "abort_pending",
    "count_pending",
    "finish",
    "insert_api_call",
    "insert_command",
    "insert_job_run",
    "list_api_calls",
    "list_commands",
    "list_job_runs",
    "record_job_run",
]
