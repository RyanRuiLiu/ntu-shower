"""OTA 领域的 API 契约。

`OtaManifest` 用 `total=False` 而非"有更新时才带字段"的松散对象：设备轮询时
两种结果（有更新 / 已最新）由 `up_to_date` 区分，其余字段仅在有更新时出现。
把这些字段声明为可选，客户端才知道必须先判断 `up_to_date` 再取它们。
"""

from enum import StrEnum

from pydantic import BaseModel, Field
from typing_extensions import TypedDict

from app.contracts import ReleaseRecord as ReleaseRecord


class InstallKind(StrEnum):
    """一行安装确认的种类：安装事实与抑制标记同表不同义，靠它区分。

    `INSTALLED` 是安装事实——设备以该版本上线自报（全链路终点，无时机问题）；
    `SUPPRESSED` 是 force 发布的抑制标记——它不是"装过"，是"别再推"：force
    发布 ≤ 设备已装版本时若不标记会永远重推（防无限重装循环，2026-10-24）。
    """

    INSTALLED = "installed"
    SUPPRESSED = "suppressed"
    REARMED = "rearmed"
    """仅保存重推世代；不是安装或抑制事实，不出现在安装历史中。"""


class OtaManifest(TypedDict, total=False):
    """设备轮询更新的应答。

    `up_to_date` 恒存在；为假时其余字段才有意义。

    `size` 供设备限制下载字节数——它按这个值收，多一个字节就中止，不让来路不明的
    东西继续往盘上写。
    """

    up_to_date: bool
    version: str
    version_code: int
    url: str
    sha256: str
    size: int
    force: bool
    rearm_epoch: int


class ReleasePublishResult(TypedDict):
    """发布注册结果（管理面）。"""

    version: str
    version_code: int
    sha256: str
    size: int
    notified_devices: list[str]


class ReleaseRearmRequest(BaseModel):
    """重推目标设备：force 发布对该设备重新生效。"""

    device_id: str = Field(min_length=1)


class ReleaseRearmResult(TypedDict):
    """重推结果：`rearm_epoch` 是该设备与发布版本当前的持久化世代。"""

    version: str
    device_id: str
    rearmed: bool
    rearm_epoch: int


class ReleaseRemovalResult(TypedDict):
    """下架结果（紧急止损，如终止 OTA 循环）。

    与身份撤销的 204 不同——下架需报告注册行与 APK 文件是否实际删除，
    `deleted` 是那次调用实际发生的事实。
    """

    version: str
    deleted: bool


class OtaInstallRow(TypedDict):
    """一行安装确认：哪台设备在何时装上/抑制了哪个版本（applied_at RFC 3339）。

    `kind` 见 [InstallKind]：`installed` 是安装事实，`suppressed` 只是抑制标记，
    展示方不得把后者当"装过"呈现。
    """

    device_id: str
    version: str
    applied_at: str
    kind: str
