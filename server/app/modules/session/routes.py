"""会话域 API：分配、结算（POST /devices/{device_id}/<动词>）。

目标设备一律由路径给出，请求体只带业务参数。cert_no/password 是浴室系统的
业务凭证，随操作直传设备，真正的凭证验证发生在浴室服务器端。

领域逻辑（预检、下发、过载拒绝）在 service.perform_*：scheduler、power 与
HTTP 复用同一条路径。HTTP 侧只多做一件事：把命令放进每设备串行执行器，
与后台自动化共用同一条决策边界。

守卫：`sessions:write` + 对象级 device_scope 检查（auth.dependencies），外部业务
系统凭最小权限密钥即可调用（RFC 6749 scope 语义）。摄像头拍照（devices:photo）
是设备能力，归设备域（devices/routes.py）。
"""

from typing import cast
from uuid import uuid4

from fastapi import APIRouter, Depends, Security

from app.contracts import CommandOutcome
from app.core import device_automation, outcomes, problems, reason_codes
from app.core.config import settings
from app.core.errors import problem_responses
from app.core.problems import ApiProblemError
from app.db.session import session_scope
from app.modules.auth.dependencies import caller, device_scope_guard
from app.modules.session import service
from app.modules.session.schemas import AssignRequest, SettleRequest

router = APIRouter(prefix="/api/v1", tags=["sessions"])

#: 分配/结算的公共错误面：守卫三件套（401/403/404）、设备与喷头状态冲突（409）、
#: 请求体校验（422）。执行器排队超时沿用命令层的超时结果，不新增 HTTP 状态。
_ACTION_RESPONSES = problem_responses(401, 403, 404, 409, 422)


def _queue_timeout_outcome() -> CommandOutcome:
    return CommandOutcome(
        status=outcomes.TIMEOUT.value,
        reason_code=reason_codes.DEADLINE_EXCEEDED.code,
        terminal_message=reason_codes.describe(reason_codes.DEADLINE_EXCEEDED.code),
        data=None,
    )


@router.post(
    "/devices/{device_id}/assign",
    dependencies=[Security(caller, scopes=["sessions:write"]), Depends(device_scope_guard)],
    responses=_ACTION_RESPONSES,
)
async def assign(device_id: str, req: AssignRequest) -> CommandOutcome:
    """分配喷头。要求 sessions:write 且设备在密钥作用域内。"""

    async def job(context: device_automation.JobContext) -> CommandOutcome:
        with session_scope() as job_session:
            budget = settings.assign_timeout_s if context.remaining_s is None else context.remaining_s
            return await service.perform_assign(job_session, device_id, req, timeout_s=budget)

    try:
        result = await device_automation.run(
            device_id,
            f"session.assign:{uuid4().hex}",
            job,
            timeout_s=settings.assign_timeout_s,
        )
    except device_automation.QueueFullError as exc:
        raise ApiProblemError(problems.SERVER_OVERLOADED, "设备自动化队列已满，请稍后重试") from exc
    except device_automation.JobTimeoutError:
        return _queue_timeout_outcome()
    return cast(CommandOutcome, result)


@router.post(
    "/devices/{device_id}/settle",
    dependencies=[Security(caller, scopes=["sessions:write"]), Depends(device_scope_guard)],
    responses=_ACTION_RESPONSES,
)
async def settle(device_id: str, req: SettleRequest) -> CommandOutcome:
    """结算。要求 sessions:write 且设备在密钥作用域内。"""

    async def job(context: device_automation.JobContext) -> CommandOutcome:
        with session_scope() as job_session:
            budget = settings.settle_timeout_s if context.remaining_s is None else context.remaining_s
            return await service.perform_settle(job_session, device_id, req, timeout_s=budget)

    try:
        result = await device_automation.run(
            device_id,
            f"session.settle:{uuid4().hex}",
            job,
            timeout_s=settings.settle_timeout_s,
        )
    except device_automation.QueueFullError as exc:
        raise ApiProblemError(problems.SERVER_OVERLOADED, "设备自动化队列已满，请稍后重试") from exc
    except device_automation.JobTimeoutError:
        return _queue_timeout_outcome()
    return cast(CommandOutcome, result)
