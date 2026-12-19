"""配置域 API：全局配置、配置登记表与单台设备覆盖（管理员）。

读取与写入均返回合并后的有效配置（config），而非数据库中的差异项：调用方
关注该设备当前实际使用的值，差异项属于存储细节。

入参先经 store.validate 校验：未知键、类型不符与超出范围均在此拒绝（422）。配置
错误若下发至设备，会导致设备侧行为异常（例如心跳间隔为 0 会引发心跳风暴）。
"""

from fastapi import APIRouter, Depends, Security
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.connections import manager
from app.core.errors import problem_responses
from app.core.logging import log_event
from app.core.problems import INVALID_CONFIG, ApiProblemError
from app.db.deps import get_db
from app.db.session import run_with_session
from app.modules.auth.dependencies import (
    require_device,
    require_fleet,
    require_global,
    require_trusted_online_device,
)
from app.modules.auth.permissions import Permission
from app.modules.config import notifier, store
from app.modules.config.schemas import (
    ConfigPushNotice,
    ConfigSpecCatalog,
    ConfigValues,
    DeviceConfigUpdateResult,
    DeviceConfigView,
    GlobalConfigUpdateResult,
    GlobalConfigView,
)
from app.modules.config.spec import GROUPS, SECTIONS, SERVER, SPECS_BY_KEY

admin_router = APIRouter(prefix="/api/v1", tags=["config"], responses=problem_responses(401, 403, 422))


class ConfigUpdateRequest(BaseModel):
    """配置改动；允许仅提交变更的键，与默认值相同的项会被忽略，不固化为覆盖项。"""

    config: ConfigValues = Field(default_factory=dict)


def _device_scope(overrides: ConfigValues) -> ConfigValues:
    """仅选取设备域配置，用于判断本次改动是否需要通知设备。"""
    return {key: value for key, value in overrides.items() if SPECS_BY_KEY[key].scope is not SERVER}


def _validated(values: ConfigValues) -> ConfigValues:
    """校验入参并将领域异常转换为 problem+json。"""
    try:
        return store.validate(values)
    except store.InvalidConfigError as exc:
        raise ApiProblemError(INVALID_CONFIG, exc.reason) from exc


def _validated_device_overrides(values: ConfigValues) -> ConfigValues:
    """校验单台设备覆盖入参，并拒绝仅用于服务端的配置键。

    服务端键在服务器上运行（后台任务、链路维护、调试通道等），不按设备区分：
    若允许写入，`device_effective` 会将其过滤且永不下发，而 `effective` 会将其视为有效值，
    从而产生"阈值按设备各不相同、既无法下发又对外报告"的矛盾状态。
    该路径不应存在，因此在此拒绝。
    """
    checked = _validated(values)
    server_only = sorted(key for key in checked if SPECS_BY_KEY[key].scope is SERVER)
    if server_only:
        raise ApiProblemError(INVALID_CONFIG, f"这些键在服务端运行、不按设备区分：{server_only}")
    return checked


@admin_router.get(
    "/config/spec",
    dependencies=[Security(require_global(Permission.CONFIG_READ))],
    summary="配置登记表",
)
def get_config_spec() -> ConfigSpecCatalog:
    """返回配置登记表，包括各配置键的类型、范围、默认值、归属、分组与说明。

    客户端据此渲染控件（布尔值使用开关，整数使用带上下限的输入框），不硬编码配置键清单。
    """
    return {
        "sections": [{"key": key, "title": title} for key, title in SECTIONS],
        "groups": [{"key": g.key, "title": g.title, "section": g.section} for g in GROUPS],
        "specs": store.describe(),
    }


@admin_router.get(
    "/config",
    dependencies=[Security(require_fleet(Permission.CONFIG_READ))],
    summary="全局配置现值",
)
def get_global_config(session: Session = Depends(get_db)) -> GlobalConfigView:
    """全局配置的当前有效值（默认值叠加全局覆盖）。"""
    revision, _overrides = store.get_global_overrides(session)
    return {"revision": revision, "config": store.global_effective(session)}


@admin_router.put(
    "/config",
    dependencies=[Security(require_fleet(Permission.CONFIG_WRITE))],
    summary="更新全局配置并推送",
)
async def put_global_config(req: ConfigUpdateRequest) -> GlobalConfigUpdateResult:
    """更新全局覆盖，并把新的有效配置推送给所有在线设备。"""
    before, revision, overrides = await run_with_session(store.save_global_overrides, _validated(req.config))
    # 服务端键不下发，因此仅当设备域配置实际变更时才需通知设备：在服务器上运行的
    # 配置修改保存后立即生效，重复推送与上次相同的 config.update 只会产生无效传输。
    # 定时器重算与设备推送由订阅者处理（写侧不导入 sessions，见 notifier.py 的模块文档）；
    # 推送目标为全部在线设备，订阅者逐台并发等待，单台慢设备不会阻塞整批。
    push_targets = (
        [device_id for device_id, _ws in manager.online_connections()]
        if _device_scope(before) != _device_scope(overrides)
        else []
    )
    notified = await notifier.notify(revision, push_targets)
    log_event(
        "INFO",
        "config.global-updated",
        "全局配置已更新并推送",
        revision=revision,
        changed=len(overrides),
        notified=len(notified),
    )
    config = await run_with_session(store.global_effective)
    return {"revision": revision, "config": config, "notified": notified}


@admin_router.get(
    "/devices/{device_id}/config",
    summary="单台设备配置",
    dependencies=[Security(require_device(Permission.CONFIG_READ))],
)
def get_device_config(device_id: str, session: Session = Depends(get_db)) -> DeviceConfigView:
    """返回该设备的有效配置及其覆盖项，用于区分"已单独覆盖"与"跟随全局"。

    `revision` 为该设备自身覆盖项的修订号，无覆盖时为 0；与全局修订号各自独立计数，
    不可相互比较。全局有效值见 `GET /api/v1/config`。
    """
    override = store.get_device_overrides(session, device_id)
    return {
        "revision": override[0] if override else 0,
        "config": store.effective(session, device_id),
        "overrides": override[1] if override else None,
    }


def _save_device_config(session: Session, device_id: str, values: ConfigValues) -> tuple[int, ConfigValues]:
    """在同一线程的数据库会话中完成设备校验与设备覆盖写入。"""
    require_trusted_online_device(device_id, session)
    return store.put_device_overrides(session, device_id, values)


@admin_router.put(
    "/devices/{device_id}/config",
    dependencies=[Security(require_device(Permission.CONFIG_WRITE))],
    summary="设置单台覆盖并推送",
    responses=problem_responses(404, 409),
)
async def put_device_config(device_id: str, req: ConfigUpdateRequest) -> DeviceConfigUpdateResult:
    """设置设备级覆盖并推送给该设备。"""
    revision, overrides = await run_with_session(
        _save_device_config, device_id, _validated_device_overrides(req.config)
    )
    notified = await notifier.notify(revision, [device_id])
    result = notified[0] if notified else ConfigPushNotice(device_id=device_id)
    log_event(
        "INFO",
        "config.device-updated",
        "设备配置已更新并推送",
        device_id=device_id,
        revision=revision,
        changed=len(overrides),
    )
    config = await run_with_session(store.effective, device_id)
    return {
        "device_id": device_id,
        "revision": revision,
        "config": config,
        "notified": result.get("notified", False),
        "applied": result.get("applied", False),
        "reason": result.get("reason", ""),
    }
