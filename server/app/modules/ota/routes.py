"""发布域 API：清单、下载与发布管理，统一在 /api/v1/ota 下。

权限分层：下载公开（设备按 manifest 的 url 下载，服务器控制路径）；清单、
安装记录按 ota:read；发布、下架、重推要求 ota:write。manifest 是设备的
硬编码契约，保留无版本前缀的冻结路径。

版本号在 HTTP 边界即按 VERSION_PATTERN 校验（`ReleaseVersion`），service.
release_path 按同一规则构造文件名——两处各自成立，不依赖对方先拦。

路由只做编排：表单/路径解析 → service 的闸门链与策略 → 视图。发布语义
（五道闸、推送、裁剪）与重推策略（仅 force）见 service 模块注释。
"""

from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Path, Query, Security, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.contracts import Caller
from app.core.errors import problem_responses
from app.core.logging import log_event
from app.core.problems import RELEASE_NOT_FOUND, VALIDATION_FAILED, ApiProblemError
from app.db.deps import get_db
from app.modules.auth.dependencies import (
    authorize_device,
    caller,
    device_query_filter,
    require_permission,
)
from app.modules.auth.permissions import Permission
from app.modules.ota import crud, service
from app.modules.ota.schemas import (
    OtaInstallRow,
    OtaManifest,
    ReleasePublishResult,
    ReleaseRearmRequest,
    ReleaseRearmResult,
    ReleaseRecord,
    ReleaseRemovalResult,
)
from app.modules.ota.service import VERSION_PATTERN

router = APIRouter(prefix="/api/v1/ota", tags=["ota"])

# 发布清单、安装记录的管理面；发布、下架、重推另行 ota:write
admin_router = APIRouter(
    prefix="/api/v1/ota",
    tags=["ota-admin"],
    responses=problem_responses(401, 403, 422),
)

# 设备硬编码契约：manifest 的路径不随版本前缀走（冻结，见 docs/architecture.md）
device_router = APIRouter(tags=["ota"])

# 路径/表单中的发布版本号：格式不合规由 FastAPI 返回 422
ReleaseVersion = Annotated[str, Path(pattern=VERSION_PATTERN)]
ReleaseVersionForm = Annotated[str, Form(pattern=VERSION_PATTERN)]


def _parse_targets(raw: str) -> list[str]:
    """发布表单的 target 文本 → 目标设备列表：'all' → ['*']，逗号分隔 → 数组。

    存储与通知共用这一种形状（ota_releases.target），`*` 表示全部设备。
    """
    value = raw.strip()
    if value == "all":
        return ["*"]
    targets = [item.strip() for item in value.split(",") if item.strip()]
    if not targets:
        raise ApiProblemError(VALIDATION_FAILED, "target 不能解析出任何目标设备")
    return targets


@admin_router.get(
    "/releases",
    dependencies=[Security(require_permission(Permission.OTA_READ))],
    summary="发布清单",
)
def list_releases(session: Session = Depends(get_db)) -> list[ReleaseRecord]:
    return crud.list_releases(session)


@device_router.get("/ota/manifest", summary="设备升级清单（硬编码契约）", responses=problem_responses(422))
def manifest(device_id: str, version_code: int, session: Session = Depends(get_db)) -> OtaManifest:
    """设备定期轮询：返回是否有可用更新及其元数据。路径为设备硬编码契约，冻结。"""
    rel = crud.latest_for(session, device_id, version_code)
    if rel is None:
        return {"up_to_date": True}
    path = service.release_path(rel["version"])
    if not path.is_file():
        # 数据库存在记录但文件缺失（例如目录被手工清理）：视为无更新，不向设备提供
        # 无法完成下载的地址。
        log_event("WARNING", "ota.release-file-missing", "发布文件缺失", version=str(rel["version"]))
        return {"up_to_date": True}
    return {
        "up_to_date": False,
        "version": rel["version"],
        "version_code": rel["version_code"],
        "url": f"/api/v1/ota/releases/{rel['version']}/download",
        # sha256 为设备发起下载前读取的校验基准，缺失时升级将在下载前中止；
        # manifest 字段集属于设备硬编码契约，tests/test_ota.py 逐字段断言固定。
        "sha256": rel["sha256"],
        # 大小实时读取文件属性；保存副本会在手工替换文件后不一致。
        "size": path.stat().st_size,
        "force": bool(rel["force"]),
        "rearm_epoch": int(rel["rearm_epoch"]),
    }


@router.get("/releases/{version}/download", summary="下载发布 APK", responses=problem_responses(404, 422))
def download(version: ReleaseVersion) -> FileResponse:
    path = service.release_path(version)
    if not path.is_file():
        raise ApiProblemError(RELEASE_NOT_FOUND, f"版本 {version}")
    return FileResponse(
        path,
        media_type="application/vnd.android.package-archive",
        filename=f"ntu-shower-{version}.apk",
    )


@router.post(
    "/releases/{version}/rearm",
    dependencies=[Security(require_permission(Permission.OTA_WRITE))],
    summary="递增重推世代（重新生效）",
    responses=problem_responses(401, 403, 404, 422),
)
def rearm_release(
    version: ReleaseVersion,
    req: ReleaseRearmRequest,
    caller_info: Caller = Depends(caller),
    session: Session = Depends(get_db),
) -> ReleaseRearmResult:
    """递增重推世代：force 发布重新生效，并通知设备清除该版本的本地安装尝试记录。"""
    device_id = req.device_id
    authorize_device(caller_info, Permission.OTA_WRITE, device_id)
    rearmed, epoch = service.rearm_release(session, version, device_id)
    return {"version": version, "device_id": device_id, "rearmed": rearmed, "rearm_epoch": epoch}


@router.delete(
    "/releases/{version}",
    dependencies=[Security(require_permission(Permission.OTA_WRITE))],
    summary="下架发布",
    responses=problem_responses(401, 403, 422),
)
def delete_release(version: ReleaseVersion, session: Session = Depends(get_db)) -> ReleaseRemovalResult:
    """下架发布（紧急止损，如终止 OTA 循环）。注册行与 APK 文件一并删除。"""
    deleted = crud.delete_release(session, version)
    file_removed = service.remove_release_file(version)
    if deleted or file_removed:
        log_event("INFO", "ota.release-deleted", "发布已下架", version=version, file_removed=file_removed)
    return {"version": version, "deleted": deleted}


@router.post(
    "/releases",
    dependencies=[Security(require_permission(Permission.OTA_WRITE))],
    summary="发布新版本",
    responses=problem_responses(401, 403, 413, 422),
)
async def upload_release(
    version: ReleaseVersionForm,
    version_code: Annotated[int, Form()],
    file: Annotated[UploadFile, File()],
    force: Annotated[bool, Form()] = False,
    target: Annotated[str, Form()] = "all",
) -> ReleasePublishResult:
    """上传新版本 APK 并登记发布（target='all' 表示全部设备，或逗号分隔的 device_id 列表）。

    流程分三步：校验链与登记在线程池中执行（同步阻塞操作，会话在 service.publish_release
    内部创建与关闭）；推送到在线目标设备在事件循环中执行（需要 await 连接表）；最后写入
    终态日志，日志包含送达设备数量，必须在推送完成后记录。
    """
    targets = _parse_targets(target)
    data = await file.read()
    sha256 = await run_in_threadpool(service.publish_release, version, version_code, data, force, targets)
    notified = await service.notify_target_devices(version, version_code, targets)
    log_event(
        "INFO",
        "ota.release-published",
        "发布已登记并推送目标设备",
        version=version,
        version_code=version_code,
        size=len(data),
        force=force,
        target=target,
        notified=len(notified),
    )
    return {
        "version": version,
        "version_code": version_code,
        "sha256": sha256,
        "size": len(data),
        "notified_devices": notified,
    }


@admin_router.get("/installs", summary="安装记录")
def list_installs(
    device_id: str | None = Depends(device_query_filter(Permission.OTA_READ)),
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    session: Session = Depends(get_db),
) -> list[OtaInstallRow]:
    """逐设备的安装确认，按时间倒序：哪台设备在何时装上/抑制了哪个版本。"""
    return crud.list_installs(session, device_id=device_id, limit=limit)
