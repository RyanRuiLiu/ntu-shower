"""应用日志装配：stdout JSON 事件流，字段名照 OpenTelemetry Log Data Model。

显式配置是必须的：uvicorn 只配置它自己的 logger，应用 logger 没有 handler 时
INFO 级日志被静默丢弃。按 Twelve-Factor 写 stdout 不写文件，收集与归档由
运行环境（生产为 Docker 的 json-file 日志驱动）负责。

每行一个 JSON 对象，键名取 OpenTelemetry Logs Data Model 的官方字段名
（opentelemetry.io/docs/specs/otel/logs/data-model）：timestamp（RFC 3339，
OWASP 要求的国际化时刻格式）、severity_text、body、event_name、trace_id、
attributes（全部标量属性，含 request_id 关联标识）、resource（service.name，
OTel 语义约定的官方键）、exception（exception.stacktrace 官方键）。

stdout 日志不写口令、令牌、完整学号与身份标识；审计表的凭据脱敏与访问控制见
docs/architecture.md 的安全章节与 ADR-0014。
"""

import contextvars
import json
import logging
import sys
import traceback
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

#: 允许作为属性的标量类型；容器类型拒收，嵌套结构无法检索。
_SCALARS = (str, int, float, bool)


class JsonFormatter(logging.Formatter):
    """一条日志一行 JSON；键名取 OTel Logs Data Model 官方字段名。"""

    def format(self, record: logging.LogRecord) -> str:
        attributes: dict[str, Any] = {}
        request_id = request_id_var.get()
        if request_id:
            attributes["request_id"] = request_id
        attrs = getattr(record, "attrs", None)
        if isinstance(attrs, dict):
            attributes.update(attrs)
        if record.exc_info:
            # 异常进 attributes 的官方键（OTel 语义约定 exception.stacktrace），
            # 多行堆栈压成一行可检索。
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
    """给应用 logger 装配 stdout handler。幂等：应用工厂可能被多次执行。"""
    root = logging.getLogger(ROOT_LOGGER_NAME)
    root.setLevel(level.upper())
    # 自带 handler 后不再向根 logger 冒泡，避免与 uvicorn 的 handler 重复输出
    root.propagate = False
    if root.handlers:
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root.addHandler(handler)


def log_event(level: str, event: str, message: str, /, **attrs: Any) -> None:  # noqa: ANN401
    """按稳定事件名写一条结构化日志。

    `event` 是给机器检索的稳定代号（kebab-case，OTel EventName 概念），`message`
    是给人读的中文（OTel Body 概念），两者分开，改文案不破坏检索。属性必须全是
    标量：嵌套结构无法检索，展开成平铺的键值才查得动。签名收 Any 是设计本身，
    约束在运行时执行。
    """
    for key, value in attrs.items():
        if not isinstance(value, _SCALARS):
            detail = f"log attribute {key!r} must be a scalar, got {type(value).__name__}"
            raise TypeError(detail)
    logger = logging.getLogger(ROOT_LOGGER_NAME)
    logger.log(logging.getLevelName(level.upper()), message, extra={"event": event, "attrs": attrs})


def exc_info_text() -> str:
    """当前异常的单行摘要：给结构化日志的 `exception.stacktrace` 属性，多行堆栈
    压成一行可检索。

    它是日志设施的一部分而不是某个调用方的：凡是把异常写进日志的地方都需要它。
    此前它住在 `core/audit`，那是它第一个用处的所在，而不是它该在的地方——第二个
    调用方出现时就会变成两处实现。
    """
    return traceback.format_exc(limit=8).replace("\n", " | ")
