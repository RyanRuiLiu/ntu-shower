"""应用日志装配：stdout JSON 事件流，字段名遵循 OpenTelemetry Log Data Model。

显式配置为必需项：uvicorn 仅配置其自身的 logger，应用 logger 缺少 handler 时
INFO 级日志会被静默丢弃。遵循 Twelve-Factor 约定将日志写入 stdout 而非文件，收集与归档由
运行环境（生产环境为 Docker 的 json-file 日志驱动）负责。

每行一个 JSON 对象，键名使用 OpenTelemetry Logs Data Model 的官方字段名
（opentelemetry.io/docs/specs/otel/logs/data-model）：timestamp（RFC 3339，
OWASP 要求的国际化时刻格式）、severity_text、body、event_name、trace_id、
attributes（全部标量属性，含 request_id 关联标识）、resource（service.name，
OTel 语义约定的官方键）、exception（exception.stacktrace 官方键）。

stdout 日志不记录口令、令牌、完整学号与身份标识；审计表的凭据脱敏与访问控制见
docs/architecture.md 的安全章节与 ADR-0014。
"""

import contextlib
import contextvars
import json
import logging
import sys
import traceback
from collections.abc import Iterator
from typing import Any

from app.core.clock import now_rfc3339

#: 应用 logger 的根名称。各模块用 `ntu-shower.<域>[.<模块>]` 作为子 logger。
ROOT_LOGGER_NAME = "ntu-shower"

#: Resource 的 service.name（OTel 语义约定官方键）：stdout 每行携带，多服务
#: 共享一套日志收集时不歧义。
SERVICE_NAME = "ntu-shower"

#: 当前请求的关联标识：审计中间件置位，JSON 日志与审计行读它做事件关联。
request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="")
trace_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("trace_id", default="")

#: 当前命令的发起来源：命令层写入 command_audits.origin 的唯一事实来源。
#: 由 HTTP 动作入口、设备自动化 worker 与桥接事件入口显式置位，不在命令层推断。
command_origin_var: contextvars.ContextVar[str] = contextvars.ContextVar("command_origin", default="")


@contextlib.contextmanager
def command_origin_scope(origin: str) -> Iterator[None]:
    """在代码块内声明当前命令来源，退出时恢复外层上下文。"""
    token = command_origin_var.set(str(origin))
    try:
        yield
    finally:
        command_origin_var.reset(token)


def current_command_origin() -> str:
    """读取当前命令来源；未声明的执行路径直接失败，不退回默认来源。"""
    origin = command_origin_var.get()
    if not origin:
        msg = "命令下发缺少执行上下文来源"
        raise RuntimeError(msg)
    return origin


#: 允许作为属性的标量类型；容器类型拒收，嵌套结构无法检索。
_SCALARS = (str, int, float, bool)


class JsonFormatter(logging.Formatter):
    """单条日志输出为一行 JSON；键名采用 OTel Logs Data Model 官方字段名。"""

    def format(self, record: logging.LogRecord) -> str:
        attributes: dict[str, Any] = {}
        request_id = request_id_var.get()
        if request_id:
            attributes["request_id"] = request_id
        attrs = getattr(record, "attrs", None)
        if isinstance(attrs, dict):
            attributes.update(attrs)
        if record.exc_info:
            # 异常写入 attributes 的官方键（OTel 语义约定 exception.stacktrace），
            # 将多行堆栈压缩为一行以便检索。
            attributes["exception.stacktrace"] = self.formatException(record.exc_info).replace("\n", " | ")
        entry: dict[str, Any] = {
            "timestamp": now_rfc3339(),
            "severity_text": record.levelname,
            "body": record.getMessage(),
            "resource": {"service.name": SERVICE_NAME},
        }
        event = getattr(record, "event", "")
        if event:
            entry["event_name"] = event
        trace_id = trace_id_var.get()
        if trace_id:
            entry["trace_id"] = trace_id
        if attributes:
            entry["attributes"] = attributes
        return json.dumps(entry, ensure_ascii=False)


def configure_logging(level: str = "INFO") -> None:
    """为应用 logger 装配 stdout handler；幂等，应用工厂可能被多次执行。"""
    root = logging.getLogger(ROOT_LOGGER_NAME)
    root.setLevel(level.upper())
    # 配置自有 handler 后不再向根 logger 冒泡，避免与 uvicorn 的 handler 重复输出。
    root.propagate = False
    if root.handlers:
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root.addHandler(handler)


def log_event(level: str, event: str, message: str, /, **attrs: Any) -> None:  # noqa: ANN401
    """按稳定事件名写入结构化日志。

    `event` 为供机器检索的稳定标识（kebab-case，对应 OTel EventName 概念），`message`
    为面向人工阅读的中文文本（对应 OTel Body 概念）；两者分离，修改文案不影响检索。属性必须全部为
    标量：嵌套结构无法检索，需展开为扁平键值。签名接收 Any 属于设计选择，
    约束在运行时执行。
    """
    for key, value in attrs.items():
        if not isinstance(value, _SCALARS):
            detail = f"log attribute {key!r} must be a scalar, got {type(value).__name__}"
            raise TypeError(detail)
    logger = logging.getLogger(ROOT_LOGGER_NAME)
    logger.log(logging.getLevelName(level.upper()), message, extra={"event": event, "attrs": attrs})


def exc_info_text() -> str:
    """返回当前异常的单行摘要。

    该摘要供结构化日志的 `exception.stacktrace` 属性使用，将多行堆栈压缩为一行以便检索。

    该函数属于日志设施，不归属于单个调用方；所有记录异常日志的位置均需使用。
    此前位于 `core/audit`，该位置仅是首个使用处而非合适归属；出现第二处调用方时
    会导致重复实现。
    """
    return traceback.format_exc(limit=8).replace("\n", " | ")
