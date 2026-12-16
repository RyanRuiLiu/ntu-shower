"""OTA 域：发布版本与安装记录。

发布表用 `version` 作为业务唯一键，主键仍是自增整数；安装记录用复合主键，
因为它的身份就是「哪个版本装在哪台设备上」。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, Boolean, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UtcDateTime


class OtaRelease(TimestampMixin, Base):
    """一次 APK 发布。"""

    __tablename__ = "ota_releases"

    id: Mapped[int] = mapped_column(primary_key=True)
    version: Mapped[str] = mapped_column(String(32), unique=True)
    version_code: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    #: 调试发布：无视版本号推送，**但已安装确认过即不再推**。
    force: Mapped[bool] = mapped_column(Boolean, default=False)
    #: 目标设备列表（JSON）：`["*"]` 表示全部设备。
    target: Mapped[list[str]] = mapped_column(JSON, default=list)


class OtaReleaseInstall(Base):
    """某台设备对某个版本的安装确认与重推世代。

    `kind` 为 `installed` 时是安装事实——设备以该版本上线自报；`suppressed` 是
    force 发布的抑制标记，不是"装过"；`rearmed` 仅承载尚无确认行的重推世代，
    不属于安装历史。`rearm_epoch` 每次重推严格递增，供设备清除本地尝试计数。

    时间豁免：`applied_at` 即确认或重推状态的更新时刻，无 created_at。
    """

    __tablename__ = "ota_release_installs"

    release_id: Mapped[int] = mapped_column(ForeignKey("ota_releases.id", ondelete="CASCADE"), primary_key=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("devices.id", ondelete="RESTRICT"), primary_key=True, index=True)
    applied_at: Mapped[datetime] = mapped_column(UtcDateTime)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    rearm_epoch: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")


__all__: list[str] = ["OtaRelease", "OtaReleaseInstall"]
