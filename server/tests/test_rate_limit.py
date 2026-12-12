"""入口限流：分桶口径、登录桶、豁免路径与 429 响应。"""

import asyncio
import time
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.types import Receive, Scope, Send

from app.core import problems
from app.core.rate_limit import API_LIMITS, LOGIN_LIMITS, RateLimitMiddleware

#: 各桶的突发额度（每秒窗口）；持续额度由每分钟窗口约束。
API_BURST = API_LIMITS[0].amount
LOGIN_BURST = LOGIN_LIMITS[0].amount


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """受控墙钟：limits 的窗口按 time.time() 计时。"""
    now = [1_000_000.0]
    monkeypatch.setattr(time, "time", lambda: now[0])
    return now


def _app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(RateLimitMiddleware)

    @app.get("/api/v1/ping")
    def ping() -> dict[str, bool]:
        return {"ok": True}

    @app.post("/api/v1/auth/login")
    def login() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/ota/manifest")
    def manifest() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/healthz")
    def health() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/voice/assets/a.mp3")
    def asset() -> dict[str, bool]:
        return {"ok": True}

    return app


def _client(app: FastAPI, ip: str = "1.2.3.4", headers: dict[str, str] | None = None) -> TestClient:
    return TestClient(app, client=(ip, 50000), headers=headers)


def test_the_api_budget_allows_the_burst_then_returns_a_problem(clock: list[float]) -> None:
    client = _client(_app())

    for _ in range(API_BURST):
        assert client.get("/api/v1/ping").status_code == 200
    response = client.get("/api/v1/ping")

    assert response.status_code == 429
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body["type"].endswith(f"/problems/{problems.TOO_MANY_REQUESTS.code}")
    assert body["title"] == problems.TOO_MANY_REQUESTS.title
    assert int(response.headers["retry-after"]) >= 1


def test_the_window_recovers_after_its_span(clock: list[float]) -> None:
    client = _client(_app())
    for _ in range(API_BURST + 1):
        client.get("/api/v1/ping")

    clock[0] += 2.0

    assert client.get("/api/v1/ping").status_code == 200


def test_credentials_get_independent_buckets(clock: list[float]) -> None:
    app = _app()
    noisy = _client(app, headers={"Authorization": "Bearer a"})
    quiet = _client(app, headers={"Authorization": "Bearer b"})

    for _ in range(API_BURST + 1):
        noisy.get("/api/v1/ping")

    assert quiet.get("/api/v1/ping").status_code == 200


def test_anonymous_requests_are_bucketed_by_address(clock: list[float]) -> None:
    app = _app()
    noisy = _client(app, ip="10.0.0.1")
    quiet = _client(app, ip="10.0.0.2")

    for _ in range(API_BURST + 1):
        noisy.get("/api/v1/ping")

    assert quiet.get("/api/v1/ping").status_code == 200


def test_login_has_its_own_stricter_bucket(clock: list[float]) -> None:
    client = _client(_app())

    for _ in range(LOGIN_BURST):
        assert client.post("/api/v1/auth/login").status_code == 200
    assert client.post("/api/v1/auth/login").status_code == 429
    # 登录桶与常规 API 桶互不占用。
    assert client.get("/api/v1/ping").status_code == 200


def test_login_is_bucketed_by_address_even_with_a_credential(clock: list[float]) -> None:
    app = _app()
    first = _client(app, headers={"Authorization": "Bearer a"})
    second = _client(app, headers={"Authorization": "Bearer b"})

    for _ in range(LOGIN_BURST + 1):
        first.post("/api/v1/auth/login")

    assert second.post("/api/v1/auth/login").status_code == 429


def test_only_api_and_ota_paths_are_limited(clock: list[float]) -> None:
    client = _client(_app())

    for _ in range(API_BURST + 10):
        assert client.get("/healthz").status_code == 200
        assert client.get("/voice/assets/a.mp3").status_code == 200
    # OTA 与 API 共用同一只桶：API 先耗尽后 OTA 一起被限。
    for _ in range(API_BURST + 1):
        client.get("/api/v1/ping")
    assert client.get("/ota/manifest").status_code == 429


class _Inner:
    """被包装的最小 ASGI 应用：只记录是否被调用。"""

    def __init__(self) -> None:
        self.calls = 0

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        self.calls += 1
        if scope["type"] == "http":
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b""})


def _drive(middleware: RateLimitMiddleware, scope: Scope) -> list[dict[str, Any]]:
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    asyncio.run(middleware(scope, receive, send))
    return sent


def test_a_non_http_scope_passes_through(clock: list[float]) -> None:
    inner = _Inner()
    middleware = RateLimitMiddleware(inner)

    sent = _drive(middleware, {"type": "websocket", "path": "/api/v1/stream"})

    assert inner.calls == 1
    assert sent == []


def test_requests_without_a_client_address_share_one_bucket(clock: list[float]) -> None:
    middleware = RateLimitMiddleware(_Inner())

    sent = _drive(middleware, {"type": "http", "path": "/api/v1/ping", "headers": []})

    assert sent[0]["status"] == 200
