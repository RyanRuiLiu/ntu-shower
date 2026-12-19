"""审计域 API：三类审计的只读出口（`audit:read`）。

api_call（HTTP 请求）的写入在 infrastructure 层的审计中间件；command_audit（命令级）与
job_run（后台任务的自动动作）的写入在各自的动作方。这里只暴露查询，查询本身
也照常被审计。三张表以 trace_id 串联：接口审计记录授权主体（subject_type、subject_id、
username、name）、OAuth 客户端（client_id）与认证方式（auth_method）；
命令流水与后台任务记录与触发它们的接口调用或自动化执行共用同一 trace_id。
设备网关的连接与断开在 devices 的 link events，不在本表。
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Security
from sqlalchemy.orm import Session

from app.contracts import AuthMethod, SubjectType
from app.core.errors import problem_responses
from app.db.deps import get_db
from app.modules.audit.schemas import CommandAuditRecord, JobRun
from app.modules.auth.dependencies import device_query_filter, require_fleet
from app.modules.auth.permissions import Permission
from app.persistence import audit as command_audit
from app.persistence.api_calls import ApiCallRecord
from app.persistence.api_calls import list_calls as list_api_calls

admin_router = APIRouter(
    prefix="/api/v1",
    tags=["audit"],
    responses=problem_responses(401, 403, 422),
)


@admin_router.get(
    "/audit/calls",
    dependencies=[Security(require_fleet(Permission.AUDIT_READ))],
    summary="接口调用审计",
)
def list_calls(
    auth_method: Annotated[AuthMethod | None, Query(description="按认证方式过滤")] = None,
    subject_type: Annotated[SubjectType | None, Query(description="按授权主体类型过滤")] = None,
    subject_id: Annotated[str | None, Query(max_length=128, description="按授权主体标识过滤")] = None,
    client_id: Annotated[str | None, Query(max_length=128, description="按 OAuth 客户端标识过滤")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[ApiCallRecord]:
    """接口调用审计。"""
    return list_api_calls(
        auth_method=auth_method.value if auth_method else None,
        subject_type=subject_type.value if subject_type else None,
        subject_id=subject_id,
        client_id=client_id,
        limit=limit,
    )


@admin_router.get("/audit/commands", summary="命令审计")
def list_commands(
    device_id: str | None = Depends(device_query_filter(Permission.AUDIT_READ)),
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    session: Session = Depends(get_db),
) -> list[CommandAuditRecord]:
    """命令级审计：参数、结果与设备回报（与 calls 以 trace_id 关联）。"""
    return command_audit.list_commands(session, device_id=device_id, limit=limit)


@admin_router.get("/audit/job-runs", summary="后台任务审计")
def list_job_runs(
    device_id: str | None = Depends(device_query_filter(Permission.AUDIT_READ)),
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    session: Session = Depends(get_db),
) -> list[JobRun]:
    """后台任务审计：自动化任务执行结果与关联 trace_id（与命令流水、接口调用按 trace_id 串联）。"""
    return command_audit.list_job_runs(session, device_id=device_id, limit=limit)
