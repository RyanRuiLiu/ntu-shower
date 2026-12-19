"""OPA Data API 授权决策客户端测试。"""

from __future__ import annotations

import httpx2
import pytest
from tests.fake_idp import FAKE_OPA, OPA_URL

from app.modules.auth.authorizer import (
    OPA_DECISION_PATH,
    AuthorizationUnavailableError,
    OPAClient,
)


def _client(*, base_url: str = OPA_URL) -> OPAClient:
    return OPAClient(base_url=base_url, transport=httpx2.MockTransport(FAKE_OPA.handle))


def _input_doc(
    *,
    action: str = "read",
    scope: str = "device",
    device_id: str | None = "dev-1",
) -> dict:
    resource: dict[str, object] = {"type": "device", "scope": scope}
    if device_id is not None:
        resource["device_id"] = device_id
    return {
        "subject": {
            "id": "subject-1",
            "type": "user",
            "roles": ["operator"],
            "permissions": [{"resource_type": "device", "action": action}],
            "device_scope": {"all_devices": True, "device_ids": []},
        },
        "resource": resource,
        "action": action,
    }


def test_allow_posts_input_to_data_api_and_reads_boolean_result() -> None:
    result = _client().allow(_input_doc())

    assert result is True
    assert len(FAKE_OPA.requests) == 1
    assert FAKE_OPA.requests[0]["input"] == _input_doc()
    assert OPA_DECISION_PATH == "/v1/data/ntu_shower/authz/allow"


def test_allow_returns_false_when_policy_denies() -> None:
    input_doc = _input_doc()
    input_doc["action"] = "write"

    assert _client().allow(input_doc) is False


def test_scoped_device_limits_decision() -> None:
    input_doc = _input_doc()
    input_doc["subject"]["device_scope"] = {"all_devices": False, "device_ids": ["dev-allowed"]}

    assert _client().allow(input_doc) is False
    input_doc["resource"] = {"type": "device", "scope": "device", "device_id": "dev-allowed"}
    assert _client().allow(input_doc) is True


def test_fleet_requires_all_devices_scope() -> None:
    input_doc = _input_doc(scope="fleet", device_id=None)
    input_doc["subject"]["device_scope"] = {"all_devices": False, "device_ids": ["dev-1"]}

    assert _client().allow(input_doc) is False
    input_doc["subject"]["device_scope"] = {"all_devices": True, "device_ids": []}
    assert _client().allow(input_doc) is True


def test_missing_resource_scope_is_denied() -> None:
    input_doc = _input_doc()
    del input_doc["resource"]["scope"]

    assert _client().allow(input_doc) is False


def test_unconfigured_base_url_fails_closed() -> None:
    with pytest.raises(AuthorizationUnavailableError):
        _client(base_url="").allow(_input_doc())


def test_http_failure_raises_unavailable() -> None:
    FAKE_OPA.status = 503
    with pytest.raises(AuthorizationUnavailableError):
        _client().allow(_input_doc())


def test_non_boolean_result_raises_unavailable() -> None:
    FAKE_OPA.malformed = True
    with pytest.raises(AuthorizationUnavailableError):
        _client().allow(_input_doc())
