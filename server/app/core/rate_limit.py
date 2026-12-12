"""按调用方分桶的请求限流：带上限的入口保护。

## 为什么在应用层

平台入口 Caddy 的官方发行版不含限流；限流口径（有凭据按凭据、匿名按 IP、登录
单独一桶）依赖应用的认证语义。窗口算法、计数与过期回收由 `limits`（Flask-Limiter
与 slowapi 共用的限流基础库）承担，本模块只决定路径与分桶键。存储是进程内
MemoryStorage：与单进程部署一致（见 Dockerfile 的部署注释），不跨实例共享。

## 口径

- 只覆盖 `/api/v1/*` 与 `/ota/*`；网页静态资源、`/healthz`、语音素材下载与
  WebSocket 通道不限流（长连接不计请求）。
- 带 `Authorization` 的请求按凭据的 SHA-256 分桶（不保存凭据原文），不同调用方
  互不挤占；匿名请求按客户端地址分桶。
- 登录端点 `/api/v1/auth/login` 单独按 IP 一桶：口令校验是 Argon2id，试错成本最高。
- 超限返回 RFC 9457 `too-many-requests`（429），并带 `Retry-After`。

客户端地址取自 ASGI `client`，uvicorn 在 `FORWARDED_ALLOW_IPS` 内的代理来源上会
用 `X-Forwarded-For` 重写它——入口代理的地址必须列入该环境值，否则所有人共用
代理那一只桶。
"""

from __future__ import annotations

import hashlib
import math
import time
from dataclasses import dataclass

from limits import RateLimitItem, RateLimitItemPerMinute, RateLimitItemPerSecond
from limits.storage import MemoryStorage
from limits.strategies import MovingWindowRateLimiter
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.errors import problem_response
from app.core.problems import TOO_MANY_REQUESTS

#: 常规 API：任意 1 秒至多 60 次（突发），任意 1 分钟至多 1800 次（持续 30 次/秒）。
API_LIMITS: tuple[RateLimitItem, ...] = (RateLimitItemPerSecond(60), RateLimitItemPerMinute(1800))

#: 登录：任意 1 秒至多 5 次（突发），任意 1 分钟至多 60 次（持续 1 次/秒）。
LOGIN_LIMITS: tuple[RateLimitItem, ...] = (RateLimitItemPerSecond(5), RateLimitItemPerMinute(60))

LOGIN_PATH = "/api/v1/auth/login"


@dataclass(frozen=True)
class _Zone:
    """一个限流区：名称作为 limits 的命名空间，与其余区互不干扰。"""

    name: str
    limits: tuple[RateLimitItem, ...]


_API = _Zone("api", API_LIMITS)
_LOGIN = _Zone("login", LOGIN_LIMITS)


def _limited_path(path: str) -> bool:
    return path == "/ota" or path.startswith("/ota/") or path.startswith("/api/v1/")


class RateLimitMiddleware:
    """ASGI 中间件：在会话解析与业务逻辑之前拒绝超限请求。"""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self._limiter = MovingWindowRateLimiter(MemoryStorage())

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        if not _limited_path(path):
            await self.app(scope, receive, send)
            return
        zone = _LOGIN if path.rstrip("/") == LOGIN_PATH else _API
        key = self._key(scope, Headers(scope=scope), anonymous_by_ip=zone is _LOGIN)
        retry_after = self._consume(zone, key)
        if retry_after is None:
            await self.app(scope, receive, send)
            return
        response = problem_response(
            TOO_MANY_REQUESTS,
            "请求过于频繁，请稍后重试",
            headers={"Retry-After": str(retry_after)},
        )
        await response(scope, receive, send)

    @staticmethod
    def _key(scope: Scope, headers: Headers, *, anonymous_by_ip: bool) -> str:
        credential = headers.get("authorization")
        if credential and not anonymous_by_ip:
            return "credential:" + hashlib.sha256(credential.encode("utf-8")).hexdigest()
        client = scope.get("client")
        return "address:" + (client[0] if client else "unknown")

    def _consume(self, zone: _Zone, key: str) -> int | None:
        """消耗一次额度；超限时返回建议的重试秒数。"""
        exceeded: RateLimitItem | None = None
        for item in zone.limits:
            if not self._limiter.hit(item, zone.name, key) and exceeded is None:
                exceeded = item
        if exceeded is None:
            return None
        stats = self._limiter.get_window_stats(exceeded, zone.name, key)
        return max(1, math.ceil(stats.reset_time - time.time()))


__all__ = ["API_LIMITS", "LOGIN_LIMITS", "RateLimitMiddleware"]
