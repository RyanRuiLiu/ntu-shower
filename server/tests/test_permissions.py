"""权限目录、资源范围与端点映射的唯一对应：漂移在这里当场暴露。

判据来自 app.openapi()（外部调用方拿到的契约就是它）：每个受保护操作的
`x-required-permission` 必须出自权限目录；目录里每个权限必须至少有一个端点
在用。OAuth scope 只保留标准 OIDC 客户端范围，不承载业务权限。
"""

from __future__ import annotations

from collections.abc import Iterator

from app.modules.auth.permissions import (
    ALL_PERMISSIONS,
    PERMISSION_DEFINITIONS,
    PERMISSIONS_BY_KEY,
    allowed_actions,
    get_definition,
    parse_permission,
)

#: 已登记的无需项目权限操作：公开访问、仅要求已认证身份或协议辅助端点。
#: 其他操作必须声明权限；未声明且不在本表的操作会被契约测试拒绝。
UNGUARDED_OPERATIONS: tuple[tuple[str, str], ...] = (
    ("/api/v1/devices", "get"),
    ("/api/v1/doors", "get"),
    ("/ota/manifest", "get"),
    ("/api/v1/ota/releases/{version}/download", "get"),
    ("/api/v1/devices/enroll", "post"),
    ("/api/v1/auth/login", "get"),
    ("/api/v1/auth/callback", "get"),
    ("/api/v1/auth/logout", "get"),
    ("/api/v1/auth/backchannel-logout", "post"),
    ("/api/v1/auth/me", "get"),
    ("/healthz", "get"),
    ("/problems/{problem_code}", "get"),
)


def _operation(spec: dict, path: str, method: str) -> dict:
    op = spec["paths"].get(path, {}).get(method)
    assert op is not None, f"{method} {path} 不在契约里"
    return op


def _operation_required(spec: dict, path: str, method: str) -> list[str]:
    required = _operation(spec, path, method).get("x-required-permission")
    if required is None:
        return []
    return [required] if isinstance(required, str) else list(required)


def _iter_operations(spec: dict) -> Iterator[tuple[str, str]]:
    for path, operations in spec["paths"].items():
        for method in operations:
            if method in {"get", "post", "put", "patch", "delete"}:
                yield path, method


def test_every_required_permission_comes_from_the_catalog(openapi_spec: dict) -> None:
    for path, method in _iter_operations(openapi_spec):
        unknown = set(_operation_required(openapi_spec, path, method)) - set(PERMISSIONS_BY_KEY)
        assert not unknown, f"{method} {path} 要求了目录里没有的权限：{unknown}"


def test_every_permission_is_used_by_at_least_one_endpoint(openapi_spec: dict) -> None:
    used: set[str] = set()
    for path, method in _iter_operations(openapi_spec):
        used.update(_operation_required(openapi_spec, path, method))
    unused = set(PERMISSIONS_BY_KEY) - used
    assert not unused, f"目录里这些权限没有任何端点在用（死权限=漂移）：{sorted(unused)}"


def test_unguarded_operations_match_the_allowlist(openapi_spec: dict) -> None:
    for path, method in UNGUARDED_OPERATIONS:
        assert _operation_required(openapi_spec, path, method) == [], f"{method} {path} 不应要求项目权限"
    unguarded = {
        (path, method)
        for path, method in _iter_operations(openapi_spec)
        if not _operation_required(openapi_spec, path, method)
    }
    assert unguarded == set(UNGUARDED_OPERATIONS), (
        f"未声明项目权限的操作与登记表不一致：{sorted(unguarded ^ set(UNGUARDED_OPERATIONS))}"
    )


def test_spot_mappings_are_pinned(openapi_spec: dict) -> None:
    """关键映射抽查：会话、设备管理、配置、审计、OTA、后台任务与访问控制。"""
    assert _operation_required(openapi_spec, "/api/v1/devices/{device_id}/assign", "post") == ["session:write"]
    assert _operation_required(openapi_spec, "/api/v1/devices/{device_id}/settle", "post") == ["session:write"]
    assert _operation_required(openapi_spec, "/api/v1/devices/{device_id}/release", "post") == ["session:release"]
    assert _operation_required(openapi_spec, "/api/v1/devices/{device_id}/exec", "post") == ["device:write"]
    assert _operation_required(openapi_spec, "/api/v1/config", "put") == ["config:write"]
    assert _operation_required(openapi_spec, "/api/v1/audit/calls", "get") == ["audit:read"]
    assert _operation_required(openapi_spec, "/api/v1/devices/{device_id}/photo", "post") == ["device:photo"]
    assert _operation_required(openapi_spec, "/api/v1/ota/releases", "post") == ["ota:write"]
    assert _operation_required(openapi_spec, "/api/v1/jobs/status", "get") == ["job:read"]
    assert _operation_required(openapi_spec, "/api/v1/auth/roles", "get") == ["access:read"]
    assert _operation_required(openapi_spec, "/api/v1/auth/members", "post") == ["access:write"]


def test_openapi_oauth_scheme_only_declares_standard_scopes(openapi_spec: dict) -> None:
    """OAuth scope 只表达 OIDC 标准客户端范围，业务授权不在 scope 中。"""
    schemes = openapi_spec["components"]["securitySchemes"]
    assert len(schemes) == 1
    scheme = next(iter(schemes.values()))
    assert scheme["type"] == "oauth2"
    for flow in ("clientCredentials", "authorizationCode"):
        assert set(scheme["flows"][flow]["scopes"]) == {"openid", "profile"}
    assert scheme["flows"]["authorizationCode"]["authorizationUrl"].endswith("/login/oauth/authorize")
    assert scheme["flows"]["authorizationCode"]["tokenUrl"].endswith("/api/login/oauth/access_token")
    assert scheme["flows"]["authorizationCode"]["refreshUrl"].endswith("/api/login/oauth/refresh_token")
    assert scheme["flows"]["clientCredentials"]["tokenUrl"].endswith("/api/login/oauth/access_token")


def test_catalog_definitions_are_well_formed() -> None:
    assert len(PERMISSION_DEFINITIONS) == len(ALL_PERMISSIONS)
    for permission in ALL_PERMISSIONS:
        definition = get_definition(permission)
        assert definition.key == permission.value
        assert definition.resource_type
        assert definition.action
        assert definition.label
        assert parse_permission(definition.key) == (definition.resource_type, definition.action)
        assert (permission.value.startswith(f"{definition.resource_type}:")) is True
    assert parse_permission("unknown:permission") is None


def test_user_actions_follow_permission_catalog() -> None:
    """actions 展示字段的唯一来源：会话写→assign/settle，释放→release，拍照→photo。"""
    assert allowed_actions(["session:write"]) == ["assign", "settle"]
    assert allowed_actions(["session:release"]) == ["release"]
    assert allowed_actions(["device:photo"]) == ["photo"]
    assert allowed_actions(["device:write"]) == []
    assert allowed_actions(["session:write", "session:release", "device:photo"]) == [
        "assign",
        "settle",
        "release",
        "photo",
    ]
    assert allowed_actions([]) == []


def test_protected_operations_declare_permission_and_resource_scope(openapi_spec: dict) -> None:
    valid_scopes = {"global", "fleet", "device", "device-filter"}
    for path, method in _iter_operations(openapi_spec):
        operation = _operation(openapi_spec, path, method)
        required = _operation_required(openapi_spec, path, method)
        scope = operation.get("x-resource-scope")
        if not required:
            assert scope is None
            continue
        assert scope in valid_scopes, f"{method} {path} 的资源范围非法：{scope}"
        if scope == "device":
            assert "{device_id}" in path, f"{method} {path} 声明 device 范围但路径不含 device_id"


def test_resource_scope_mapping_is_pinned(openapi_spec: dict) -> None:
    def scope_of(path: str, method: str) -> object:
        return _operation(openapi_spec, path, method).get("x-resource-scope")

    assert scope_of("/api/v1/devices/{device_id}/assign", "post") == "device"
    assert scope_of("/api/v1/devices/{device_id}/photo", "post") == "device"
    assert scope_of("/api/v1/devices/{device_id}/config", "get") == "device"
    assert scope_of("/api/v1/config/spec", "get") == "global"
    assert scope_of("/api/v1/config", "get") == "fleet"
    assert scope_of("/api/v1/config", "put") == "fleet"
    assert scope_of("/api/v1/devices", "patch") == "fleet"
    assert scope_of("/api/v1/audit/calls", "get") == "fleet"
    assert scope_of("/api/v1/audit/commands", "get") == "device-filter"
    assert scope_of("/api/v1/ota/releases", "post") == "global"
    assert scope_of("/api/v1/auth/roles", "get") == "global"
