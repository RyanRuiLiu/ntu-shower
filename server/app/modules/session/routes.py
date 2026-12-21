"""会话域 API：分配、结算（POST /devices/{device_id}/<动词>）。

目标设备一律由路径给出，请求体只带业务参数。cert_no/password 是浴室系统的
业务凭证，随操作直传设备，真正的凭证验证发生在浴室服务器端。

领域逻辑（预检、下发、过载拒绝）在 service.perform_*：scheduler、power 与
HTTP 复用同一条路径。HTTP 侧只多做一件事：把命令放进每设备串行执行器，
与后台自动化共用同一条决策边界。

守卫：分配与结算使用 `session:write`，释放使用 `session:release`，均叠加对象级设备范围检查
（auth.dependencies），外部业务系统凭 Casdoor access token 与项目成员角色即可调用
（OAuth scope 不承载业务权限）。摄像头拍照（device:photo）是设备能力，归设备域（devices/routes.py）。
"""

from typing import cast
from uuid import uuid4

from fastapi import APIRouter, Security

from app.contracts import CommandOrigin, CommandOutcome
from app.core import device_automation, outcomes, problems, reason_codes
from app.core.config import settings
from app.core.errors import problem_responses
from app.core.problems import ApiProblemError
from app.modules.auth.dependencies import require_device
from app.modules.auth.permissions import Permission
from app.modules.session import service
from app.modules.session.schemas import AssignRequest, ReleaseRequest, SettleRequest

router = APIRouter(prefix="/api/v1", tags=["sessions"])

#: 会话动作的公共错误面：守卫三件套（401/403/404）、设备与喷头状态冲突（409）、
#: 请求体校验（422）。执行器排队超时沿用命令层的超时结果，不新增 HTTP 状态。
_ACTION_RESPONSES = problem_responses(401, 403, 404, 409, 422)


def _queue_timeout_outcome() -> CommandOutcome:
    return CommandOutcome(
        status=outcomes.TIMEOUT.value,
        reason_code=reason_codes.DEADLINE_EXCEEDED.code,
        terminal_message=reason_codes.describe(reason_codes.DEADLINE_EXCEEDED.code),
        data=None,
    )


def _release_timeout_outcome(door_no: int) -> CommandOutcome:
    """释放任务超时：设备侧可能已写入关阀时间，提示必须说明稍后仍可能生效。"""
    return CommandOutcome(
        status=outcomes.TIMEOUT.value,
        reason_code=reason_codes.SESSION_RELEASE_TIMEOUT.code,
        terminal_message=service.release_timeout_message(door_no),
        data=None,
    )


@router.post(
    "/devices/{device_id}/assign",
    dependencies=[Security(require_device(Permission.SESSION_WRITE))],
    responses=_ACTION_RESPONSES,
)
async def assign(device_id: str, req: AssignRequest) -> CommandOutcome:
    """分配喷头。要求 session:write 且设备在设备范围内。"""

    async def job(context: device_automation.JobContext) -> CommandOutcome:
        budget = settings.assign_timeout_s if context.remaining_s is None else context.remaining_s
        return await service.perform_assign(device_id, req, timeout_s=budget)

    try:
        result = await device_automation.run(
            device_id,
            f"session.assign:{uuid4().hex}",
            job,
            timeout_s=settings.assign_timeout_s,
            origin=CommandOrigin.API,
        )
    except device_automation.QueueFullError as exc:
        raise ApiProblemError(problems.SERVER_OVERLOADED, "设备自动化队列已满，请稍后重试") from exc
    except device_automation.JobTimeoutError:
        return _queue_timeout_outcome()
    return cast(CommandOutcome, result)


@router.post(
    "/devices/{device_id}/settle",
    dependencies=[Security(require_device(Permission.SESSION_WRITE))],
    responses=_ACTION_RESPONSES,
)
async def settle(device_id: str, req: SettleRequest) -> CommandOutcome:
    """结算。要求 session:write 且设备在设备范围内。"""

    async def job(context: device_automation.JobContext) -> CommandOutcome:
        budget = settings.settle_timeout_s if context.remaining_s is None else context.remaining_s
        return await service.perform_settle(device_id, req, timeout_s=budget)

    try:
        result = await device_automation.run(
            device_id,
            f"session.settle:{uuid4().hex}",
            job,
            timeout_s=settings.settle_timeout_s,
            origin=CommandOrigin.API,
        )
    except device_automation.QueueFullError as exc:
        raise ApiProblemError(problems.SERVER_OVERLOADED, "设备自动化队列已满，请稍后重试") from exc
    except device_automation.JobTimeoutError:
        return _queue_timeout_outcome()
    return cast(CommandOutcome, result)


@router.post(
    "/devices/{device_id}/release",
    dependencies=[Security(require_device(Permission.SESSION_RELEASE))],
    responses=_ACTION_RESPONSES,
)
async def release(device_id: str, req: ReleaseRequest) -> CommandOutcome:
    """释放喷头。要求 session:release 且设备在设备范围内。"""

    async def job(context: device_automation.JobContext) -> CommandOutcome:
        budget = settings.settle_timeout_s if context.remaining_s is None else context.remaining_s
        return await service.perform_release(device_id, req, timeout_s=budget)

    try:
        result = await device_automation.run(
            device_id,
            f"session.release:{uuid4().hex}",
            job,
            timeout_s=settings.settle_timeout_s,
            origin=CommandOrigin.API,
        )
    except device_automation.QueueFullError as exc:
        raise ApiProblemError(problems.SERVER_OVERLOADED, "设备自动化队列已满，请稍后重试") from exc
    except device_automation.JobTimeoutError:
        return _release_timeout_outcome(req.door_no)
    return cast(CommandOutcome, result)
