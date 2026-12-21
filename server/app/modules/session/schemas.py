"""会话领域的 API 请求契约。

请求用 Pydantic 模型：它承担实际校验（字段范围、必填），错误经 FastAPI 转成
problem+json 的 422。响应形状是命令结果（CommandOutcome，见 app.contracts），
不需要本文件另立一份。
"""

from dataclasses import dataclass

from pydantic import BaseModel, Field


@dataclass(frozen=True)
class SessionSettled:
    """一次成功的结算（命令层）通知：设备与会话学号。

    只用于跨域联动（power 取消该学号的 hold 重分配）；不是对外契约。
    """

    device_id: str
    cert_no: str


class AssignRequest(BaseModel):
    """分配：把学号凭证分配到某个喷头。目标设备由路径给出，请求体只带业务参数。"""

    door_no: int = Field(ge=1)
    cert_no: str = Field(min_length=1)
    password: str = Field(min_length=1)


class SettleRequest(BaseModel):
    """结算：结束该学号在该设备上的进行中会话。目标设备由路径给出。"""

    cert_no: str = Field(min_length=1)
    password: str = Field(min_length=1)


class ReleaseRequest(BaseModel):
    """释放：提前写入指定喷头的 closeTime，由浴室 App 完成结算或清库。"""

    door_no: int = Field(ge=1)
