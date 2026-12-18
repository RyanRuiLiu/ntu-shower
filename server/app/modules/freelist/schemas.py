"""免费名单领域的 API 契约。

名单在 HTTP 边界以行为单位：读取与提交均使用行列表。文件行尾格式仅在 service 中
拼接（[service.render]），HTTP 边界与网页端不处理该细节。
"""

from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints
from typing_extensions import TypedDict

#: 单个学号：占满一整行，因此非空且不含空白。
#:
#: 长度上限设为 32 而不限制具体格式：设备原始文件中同时包含 7 位学号与 11 位手机号，浴室 App
#: 均接受，因此依据实际取值设计，不按假设的学号格式限制。
#:
#: **仅接受可打印 ASCII**。该文件由浴室 App 按字节读取，写入中文或全角字符后无法
#: 识别，且识别失败时不报错，仅表现为该用户未获得免费资格。从 Word 或网页粘贴名单时容易带入
#: 全角字符，因此在入口拒绝，避免其静默生效。
Student = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[\x21-\x7e]+$", max_length=32)]


class FreelistRequest(BaseModel):
    """完整替换免费名单。

    空列表为合法输入：名单为空表示无免费人员，与设备原始文件的既有语义一致（并非"未填写"）。
    """

    students: list[Student] = Field(description="名单，每行一个学号；空列表表示无免费人员")


class FreelistView(TypedDict):
    """读免费名单的结果：命令结果三项 + 拆好的行。

    status 非 ok 时 students 为空，而**空列表不等于「读不到」**：空名单是一个合法且
    有意义的状态（无免费人员），两者混在一起会使调用方误以为名单已被清空。
    """

    status: str
    reason_code: str
    terminal_message: str
    students: list[str]
