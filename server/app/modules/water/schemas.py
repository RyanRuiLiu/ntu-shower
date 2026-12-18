"""水控板直控的请求模型。

目标设备在路径里，请求体只放逻辑喷头编号。板 IP、端口、起始喷头编号与喷头数不在请求里——
它们来自设备上的 `data.xml` waterList，由设备端解析；服务端和网页都不接触板子坐标。
"""

from pydantic import BaseModel, Field


class WaterDoorRequest(BaseModel):
    """授权出水/断水：一个逻辑喷头号。"""

    door_no: int = Field(ge=1)
