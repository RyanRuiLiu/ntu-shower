"""OTA 领域服务：发布闸门链、APK 存储与安装确认的语义。

发布是一条**有序闸门链**（`publish_release`，任何一道不过即整体失败，不存在
部分发布）：

1. 体积上限（`settings.max_ota_bytes`）；
2. APK 内容版本可读且与发布声明一致——2026-10-24 无限循环的根因闸门：
   登记 0.4.40、字节 0.4.39，六台设备 `pm install` Success 而版本不动，manifest
   永远"有新版"。APK 的真实版本从二进制 manifest 解析（apk_manifest），
   它是发布内容的唯一可信来源；发布端以 `-SkipBuild` 复用陈旧构建产物在此被拒；
3. 非 force 发布的 `version_code` 必须大于当前最大——`latest_for` 只认 `>`，
   更小的版本号永远不会被任何设备拉取，登记该版本等同于将无效发布写入注册表；
4. target 设备必须存在且未停用——否则发布静默永不生效；
5. 落盘 + 注册（同版本 upsert）+ 按保留个数裁剪。

闸门全过之后才由路由在事件循环上向在线目标设备推送 `ota.update_available`；
离线设备不补推——其下次轮询 `GET /ota/manifest` 时自然获取。

同步重活（APK 解析、哈希、落盘、注册、裁剪）整体在线程池执行（路由
`run_in_threadpool`），会话在线程函数内部开、内部关（铁律见 gateway._call
的注释）；推送要 await 连接表，留在事件循环上。

安装确认的两种行见 crud.mark_installed_upto：INSTALLED 是安装事实，SUPPRESSED
是抑制标记——同表不同义，靠 kind 列区分（schemas.InstallKind）。
"""

import hashlib
import re
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core import protocol
from app.core.config import settings
from app.core.connections import manager
from app.core.logging import log_event
from app.core.message_types import OTA_UPDATE_AVAILABLE
from app.core.problems import (
    OTA_APK_MISMATCH,
    RELEASE_NOT_FORCE,
    RELEASE_NOT_FOUND,
    RELEASE_NOT_INCREASING,
    RELEASE_TARGET_INVALID,
    RELEASE_TOO_LARGE,
    ApiProblemError,
)
from app.db.session import session_scope
from app.modules.device.models import Device
from app.modules.ota import apk_manifest, crud
from app.modules.ota.models import OtaRelease

# 发布版本号格式：SemVer 三段数字的严格子集。
# 该约束同时承担安全职责——版本号最终拼入文件路径，字符集必须排除
# 路径分隔符与 "." 连续序列，否则构成目录穿越（CWE-22）。
VERSION_PATTERN = r"^\d+\.\d+\.\d+$"

_VERSION_RE = re.compile(VERSION_PATTERN)


class InvalidVersionError(ValueError):
    """版本号不符合发布格式。"""

    def __init__(self, version: str) -> None:
        super().__init__(f"invalid release version: {version!r} (expected {VERSION_PATTERN})")
        self.version = version


def release_path(version: str) -> Path:
    """发布文件的唯一路径构造点：先校验版本号，再拼路径。

    所有读写发布文件的代码必须经由此函数，禁止各自拼接路径。
    """
    if not _VERSION_RE.fullmatch(version):
        raise InvalidVersionError(version)
    return Path(settings.ota_dir) / f"{version}.apk"


def store_release(version: str, data: bytes) -> str:
    """APK 落盘并返回 sha256；存储目录不存在时创建。"""
    path = release_path(version)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def remove_release_file(version: str) -> bool:
    """删发布文件；返回文件此前是否存在。注册行的删除在 repository，两者成对调用。"""
    path = release_path(version)
    if not path.exists():
        return False
    path.unlink()
    return True


def _reject_oversize(version: str, data: bytes) -> None:
    """闸门 1：单文件体积上限。"""
    if len(data) <= settings.max_ota_bytes:
        return
    log_event("WARNING", "ota.release-too-large", "发布被拒：超出单文件上限", version=version, size=len(data))
    raise ApiProblemError(RELEASE_TOO_LARGE, f"上限 {settings.max_ota_bytes} 字节")


def _reject_version_mismatch(version: str, version_code: int, data: bytes) -> None:
    """闸门 2：APK 内容声明的版本必须与发布声明一致（根因闸门，见模块注释）。"""
    try:
        declared = apk_manifest.extract_versions(data)
    except apk_manifest.ApkManifestError as exc:
        log_event("WARNING", "ota.release-invalid-apk", "发布被拒：APK 版本读取失败", version=version, error=str(exc))
        raise ApiProblemError(OTA_APK_MISMATCH, str(exc)) from exc
    if declared.version_code == version_code and declared.version_name == version:
        return
    detail = f"APK 内容声明 {declared.version_name}({declared.version_code})，与发布的 {version}({version_code}) 不一致"
    log_event(
        "WARNING",
        "ota.release-version-mismatch",
        "发布被拒：APK 内容版本与声明不一致",
        version=version,
        version_code=version_code,
        apk_version=declared.version_name,
        apk_version_code=declared.version_code,
    )
    raise ApiProblemError(OTA_APK_MISMATCH, detail)


def _reject_stale_targets(session: Session, targets: list[str]) -> None:
    """闸门 4：target 里每个 device_id 必须存在且未停用，无效 id 原样列进 detail。"""
    asked = [target for target in targets if target != "*"]
    if not asked:
        return
    rows = {device.id: device.retired_at for device in session.scalars(select(Device).where(Device.id.in_(asked)))}
    invalid = [target for target in asked if target not in rows or rows[target] is not None]
    if invalid:
        raise ApiProblemError(RELEASE_TARGET_INVALID, "，".join(invalid))


def _reject_stale_version_code(session: Session, version_code: int, force: bool) -> None:
    """闸门 3：非 force 发布的 version_code 必须大于当前最大（死发布闸门，见模块注释）。"""
    if force:
        return
    highest = session.scalar(select(func.max(OtaRelease.version_code)))
    if highest is None or version_code > int(highest):
        return
    raise ApiProblemError(
        RELEASE_NOT_INCREASING,
        f"当前最大 version_code 为 {int(highest)}，发布 {version_code} 不会被任何设备拉取；调试重发请勾选强制",
    )


def publish_release(version: str, version_code: int, data: bytes, force: bool, targets: list[str]) -> str:
    """执行闸门链 1–5，登记发布，返回 sha256。

    会话在本函数内部创建与关闭（整体在线程池中执行）；推送与终局日志由路由在
    事件循环上执行——推送要 await 连接表。
    """
    _reject_oversize(version, data)
    _reject_version_mismatch(version, version_code, data)
    with session_scope() as session:
        _reject_stale_targets(session, targets)
        _reject_stale_version_code(session, version_code, force)
        sha256 = store_release(version, data)
        crud.insert_release(session, version, version_code, sha256, force, targets)
        pruned = prune_releases(session, settings.ota_release_keep)
    if pruned:
        log_event(
            "INFO",
            "ota.release-pruned",
            "旧发布已按保留个数裁剪",
            pruned=",".join(pruned),
            keep=settings.ota_release_keep,
        )
    return sha256


def prune_releases(session: Session, keep: int) -> list[str]:
    """只留最近 keep 个发布（version_code 优先），其余连注册行带文件一起删。

    旧的 APK 留在磁盘上仅占用存储空间而无实际用途，但上一两个版本需保留作为回滚点，因此 keep
    应为配置项，而非硬编码为 1。注册行与磁盘文件可能因删除或数据库重建而脱节，孤儿文件
    （盘上有、注册表里没有）一并清理，不积累无效文件才算完整。
    """
    removed: list[str] = []
    for rel in crud.list_releases(session)[max(keep, 0) :]:
        version = rel["version"]
        remove_release_file(version)
        crud.delete_release(session, version)
        removed.append(version)

    known = {rel["version"] for rel in crud.list_releases(session)}
    for path in sorted(Path(settings.ota_dir).glob("*.apk")):
        if path.stem not in known:
            path.unlink()
            removed.append(path.stem)
    return removed


async def notify_target_devices(version: str, version_code: int, target: list[str]) -> list[str]:
    """向在线的目标设备推送升级通知，返回成功送达的 device_id 列表。

    `target` 与注册表同形：`["*"]` 表示全部在线设备，其余按 device_id 匹配。
    """
    envelope = protocol.envelope(
        OTA_UPDATE_AVAILABLE,
        {
            "version": version,
            "version_code": version_code,
            "url": f"/api/v1/ota/releases/{version}/download",
        },
    )
    notified: list[str] = []
    for device_id, _ws in manager.online_connections():
        if "*" not in target and device_id not in target:
            continue
        if await manager.send_to(device_id, envelope):
            notified.append(device_id)
    return notified


def rearm_release(session: Session, version: str, device_id: str) -> tuple[bool, int]:
    """递增重推世代：force 发布重新生效，设备据此清除本地安装尝试计数。

    仅对 force 发布有意义——普通发布靠 version_code 判定"要不要推"，重推不改变
    版本比较；给假期望不如显式拒绝。
    """
    release = session.scalars(select(OtaRelease).where(OtaRelease.version == version)).one_or_none()
    if release is None:
        raise ApiProblemError(RELEASE_NOT_FOUND, f"版本 {version}")
    if not release.force:
        raise ApiProblemError(RELEASE_NOT_FORCE, f"版本 {version} 不是强制发布")
    return crud.rearm(session, device_id, version)


__all__: list[str] = [
    "VERSION_PATTERN",
    "InvalidVersionError",
    "notify_target_devices",
    "prune_releases",
    "publish_release",
    "rearm_release",
    "release_path",
    "remove_release_file",
    "store_release",
]
