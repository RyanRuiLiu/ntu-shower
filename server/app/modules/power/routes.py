"""电源计划域 API：今晚延长服务（hold）与恢复（resume）。

端点位于 `/api/v1/devices/{device_id}` 下，hold 表示对单台设备电源计划的临时例外。
权限校验与管理接口一致：`device:read` / `device:write` 加对象级设备范围检查（router 级依赖）。

hold 不要求设备在线：意图持久保存于影子行，离线错过触发窗时由对账器按
"close 已过"校验作废；resume 将墙钟写回真实时刻（hold 自身的第二步）后清除状态。
尚未施加的意图没有拨钟需要写回，恢复仅清除状态、不发送命令（离线亦可取消）；已施加的
状态若无法完成写回（离线或事实缺失），则保持 hold，以 problem+json 报告失败，等待下一轮重试。
"""

from fastapi import APIRouter, Depends, Security
from sqlalchemy.orm import Session

from app.contracts import HoldSource
from app.core.errors import problem_responses
from app.db.deps import get_db
from app.modules.auth.dependencies import require_permission
from app.modules.auth.permissions import Permission
from app.modules.power import service
from app.modules.power.schemas import HoldStatus, ResumeResult

router = APIRouter(
    prefix="/api/v1/devices",
    tags=["power"],
    responses=problem_responses(401, 403, 404, 409, 422, 502, 504),
)


@router.post(
    "/{device_id}/hold",
    dependencies=[Security(require_permission(Permission.DEVICE_WRITE))],
    summary="今晚延长服务（hold）",
)
def hold_device(device_id: str, session: Session = Depends(get_db)) -> HoldStatus:
    """建立今晚的 hold 意图，由对账器在触发窗内施加偏置。

    已处于 hold 中时幂等返回当前状态。触发与恢复均依据设备上报的平台计划换算，
    本端点不设置固定时刻。
    """
    return service.request_hold(session, device_id)


@router.get(
    "/{device_id}/hold",
    dependencies=[Security(require_permission(Permission.DEVICE_READ))],
    summary="今晚延长服务状态",
)
def hold_status(device_id: str, session: Session = Depends(get_db)) -> HoldStatus:
    """返回今晚延长服务的只读状态；不在 hold 中时返回 404。该接口为纯读取操作，意图登记使用 POST /hold。"""
    return service.hold_status(session, device_id)


@router.post(
    "/{device_id}/resume",
    dependencies=[Security(require_permission(Permission.DEVICE_WRITE))],
    summary="恢复常规电源计划",
)
async def resume_device(device_id: str) -> ResumeResult:
    """将墙钟写回真实时刻、清除 hold 列，恢复 following_schedule 状态。

    成功类结果通过 `ResumeResult` 返回：applied 表示写回时钟并清除状态，pending 表示不发送命令直接取消，
    原本不在延长中三种幂等结果。失败情形（正在写入设备、已写入布防但拨钟未完成、事实缺失、
    设备离线、超时或失败）一律返回 problem+json；`hold-applying` 与 `hold-arming-pending`
    响应携带 Retry-After。
    """
    return await service.resume_serialized(device_id, origin=HoldSource.MANUAL)


__all__ = ["router"]
