"""免费名单域：读取设备上的名单（`freelist:read`）与完整替换（`freelist:write`）。

## 端点

`GET` 与 `PUT /api/v1/devices/{device_id}/freelist` 对同一资源执行读写，写入采用完整替换语义
（PUT 语义）。

端点位于 `/devices/*` 下，因为名单属于该设备上的数据：服务端不保存副本，
不同设备对应不同名单。

## 单次往返转换

设备端仅传输文件原文（见 `core/actions.py` 中 `freelist.read` 的注释），拆行与拼接仅在
本域完成（[service.parse] / [service.render]）。读取结果直接交由用户编辑，提交后拼接为原文再
下发，中间不进行第二次转换。
"""

from fastapi import APIRouter, Security

from app.contracts import CommandOutcome
from app.core import actions, outcomes
from app.core.errors import problem_responses
from app.modules.auth.dependencies import require_permission
from app.modules.auth.permissions import Permission
from app.modules.device.dependencies import DEVICE_ACTION_TIMEOUT_S, device_action
from app.modules.freelist.schemas import FreelistRequest, FreelistView
from app.modules.freelist.service import parse, render

router = APIRouter(
    prefix="/api/v1/devices",
    tags=["freelist"],
    # 命令失败在响应体中如实返回（status 与 reason_code），HTTP 错误仅用于权限与
    # 设备离线；读取失败不属于 4xx 或 5xx（见 GET 的 docstring）。
    responses=problem_responses(401, 403, 404, 409, 422),
)


@router.get(
    "/{device_id}/freelist",
    dependencies=[Security(require_permission(Permission.FREELIST_READ))],
    summary="读免费名单",
)
async def read_freelist(device_id: str) -> FreelistView:
    """读取设备上的免费名单。

    读取失败（文件不存在或无法读取）时如实返回 status 与原因码，students 为空，
    **不以 HTTP 错误代替**："设备在线但名单文件缺失"与请求本身故障属于两类问题，
    排查方向完全不同。
    """
    outcome = await device_action(device_id, actions.FREELIST_READ, {}, DEVICE_ACTION_TIMEOUT_S)
    # 读取失败时 data 为 None，字段为空；**不得将其视为"空名单"**，两类情况必须区分（见 FreelistView）。
    data = outcome["data"]
    students = parse(str(data.get("content", ""))) if outcome["status"] == outcomes.OK.value and data else []
    return {
        "status": outcome["status"],
        "reason_code": outcome["reason_code"],
        "terminal_message": outcome["terminal_message"],
        "students": students,
    }


@router.put(
    "/{device_id}/freelist",
    dependencies=[Security(require_permission(Permission.FREELIST_WRITE))],
    summary="完整替换免费名单",
)
async def write_freelist(device_id: str, req: FreelistRequest) -> CommandOutcome:
    """完整替换免费名单。

    名单在浴室 App **下次启动**时生效（启动时读取一次），因此本接口不附带重启操作：
    重启会中断进行中的会话，而名单变更无需在数十秒内生效。
    """
    return await device_action(
        device_id, actions.FREELIST_WRITE, {"content": render(req.students)}, DEVICE_ACTION_TIMEOUT_S
    )
