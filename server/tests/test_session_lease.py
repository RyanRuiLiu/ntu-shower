"""分配在途租约：覆盖「命令已结束、会话行尚未从帧派生」的重复分配窗口。

2026-12-10 23:48 二楼 4 号的重复分配里，第二条命令在第一条结束 3 毫秒后下发，
而第一次分配产生的会话行在 253 毫秒后才落库。租约让第二个调用方在这段时间里
看到「分配正在执行」，而不是「喷头空闲、学号无会话」的旧现态。
"""

import asyncio
import time

import pytest
from fastapi.testclient import TestClient
from tests import device_link
from tests.test_sessions import TRUSTED, _seed_door

from app.core.problems import ApiProblemError
from app.db.session import session_scope
from app.modules.device import commands as device_actions
from app.modules.session import service
from app.modules.session.schemas import AssignRequest, SessionSettled, SettleRequest


def test_assign_lease_blocks_a_second_assign_until_the_observation_window_ends(
    client: TestClient,
    admin_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """命令成功但帧还没派生时，第二次分配必须被租约挡住。"""
    calls: list[str] = []

    async def fake_send(_session: object, _device_id: str, action: str, _params: object, **_kw: object) -> object:
        calls.append(action)
        return {"status": "ok", "reason_code": "", "terminal_message": "", "data": None}

    monkeypatch.setattr(device_actions, "send_command_and_wait", fake_send)
    with device_link.trusted_online(client, TRUSTED, admin_headers):
        _seed_door(TRUSTED, 1)

        async def body() -> None:
            req = AssignRequest(door_no=1, cert_no="C", password="P")
            with session_scope() as session:
                await service.perform_assign(session, TRUSTED, req)
                with pytest.raises(ApiProblemError) as raised:
                    await service.perform_assign(session, TRUSTED, req)
                assert raised.value.problem.code in {"door-not-free", "duplicate-session"}

        asyncio.run(body())

    assert calls == ["session.assign"]
    service._pending_assigns.clear()


def test_a_successful_settle_notifies_the_cross_domain_subscriber(
    client: TestClient,
    admin_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """结算成功要通知 power：它会取消该学号尚未完成的 hold 重分配。"""
    events: list[SessionSettled] = []
    service.subscribe_settled(events.append)

    async def fake_send(_session: object, _device_id: str, _action: str, _params: object, **_kw: object) -> object:
        return {"status": "ok", "reason_code": "", "terminal_message": "", "data": None}

    monkeypatch.setattr(device_actions, "send_command_and_wait", fake_send)
    with device_link.trusted_online(client, TRUSTED, admin_headers):
        _seed_door(TRUSTED, 1, card_no=777, cert_no="C")

        async def body() -> None:
            with session_scope() as session:
                await service.perform_settle(session, TRUSTED, SettleRequest(cert_no="C", password="P"))

        asyncio.run(body())

    assert events == [SessionSettled(device_id=TRUSTED, cert_no="C")]


def test_has_inflight_assign_is_scoped_to_the_device_and_expires() -> None:
    service._pending_assigns.clear()
    service._pending_assigns[("dev-a", "cert", "C")] = time.monotonic() + 60
    assert service.has_inflight_assign("dev-a")
    assert not service.has_inflight_assign("dev-b")

    service._pending_assigns[("dev-a", "cert", "C")] = time.monotonic() - 1
    assert not service.has_inflight_assign("dev-a")
    service._pending_assigns.clear()
