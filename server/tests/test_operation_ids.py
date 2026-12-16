"""OpenAPI operationId 的稳定性：外部客户端按它生成方法名。"""

import re

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute

from app.core.operation_ids import OPERATION_IDS, operation_id_for

_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")


def _operations(spec: dict) -> set[tuple[str, str]]:
    return {
        (path, method.upper())
        for path, methods in spec["paths"].items()
        for method, operation in methods.items()
        if isinstance(operation, dict) and "operationId" in operation
    }


def test_every_operation_has_a_unique_snake_case_id(openapi_spec: dict) -> None:
    ids = [
        operation["operationId"]
        for methods in openapi_spec["paths"].values()
        for operation in methods.values()
        if isinstance(operation, dict) and "operationId" in operation
    ]
    assert len(ids) == len(set(ids)), "operationId 重复"
    assert all(_PATTERN.fullmatch(operation_id) for operation_id in ids), "operationId 不是 snake_case"


def test_operation_id_table_matches_the_contract(openapi_spec: dict) -> None:
    assert set(OPERATION_IDS) == _operations(openapi_spec), "operationId 登记表与实际路由不一致"


def test_head_requests_share_the_registered_get_operation_id() -> None:
    app = FastAPI()

    @app.api_route("/healthz", methods=["GET", "HEAD"])
    def health() -> dict[str, bool]:
        return {"ok": True}

    route = next(route for route in app.routes if isinstance(route, APIRoute))
    assert "HEAD" in route.methods
    assert operation_id_for(route) == OPERATION_IDS[("/healthz", "GET")]


def test_head_method_is_skipped_even_when_registered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(OPERATION_IDS, ("/healthz", "HEAD"), "health_head")
    app = FastAPI()

    @app.api_route("/healthz", methods=["HEAD"])
    def health() -> None:
        return None

    route = next(route for route in app.routes if isinstance(route, APIRoute))
    with pytest.raises(RuntimeError, match="operationId 未登记"):
        operation_id_for(route)


def test_unregistered_route_fails_at_assembly() -> None:
    app = FastAPI()

    @app.get("/not-registered")
    def endpoint() -> None:
        return None

    route = next(route for route in app.routes if isinstance(route, APIRoute))
    with pytest.raises(RuntimeError, match="operationId 未登记"):
        operation_id_for(route)
