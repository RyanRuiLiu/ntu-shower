"""名单的两种表示之间的转换：设备上的文件原文与行列表。

**行尾仅在此处拼接**，并遵循设备原始文件的格式：CRLF，最后一行同样包含行尾。不改为 LF 的原因在于
浴室 App 的读取实现未经过源码确认，保持原格式无需依赖其实现细节。
"""

#: 每行一个学号，行尾统一为 CRLF 且最后一行同样包含行尾；原始文件为 188 字节、17 行、17 个 CR
#: 与 17 个 LF，已逐字节核对。
LINE_ENDING = "\r\n"


def render(students: list[str]) -> str:
    """将名单转换为文件原文。"""
    return "".join(f"{student}{LINE_ENDING}" for student in students)


def parse(content: str) -> list[str]:
    """将文件原文解析为名单。

    空行被移除：原始文件末尾本身包含行尾，按行拆分必然产生一个空项；文件中其他空行同样不是
    学号，保留后会在页面显示为空行，并在再次提交时被拒绝。
    """
    return [line for line in content.splitlines() if line.strip()]
