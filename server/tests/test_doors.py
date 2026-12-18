"""喷头域：七态派生、帧 diff 与事件、会话开合里程碑、上次使用、GET /doors 与 WS /stream。"""

import json
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from tests import device_link, door_link, frames

from app.contracts import DeviceCaps, DoorState
from app.core import device_clock
from app.core.clock import rfc3339_after
from app.modules.door import service


def _door(door_no: int, **overrides: object) -> dict[str, Any]:
    door: dict[str, Any] = {
        "door_no": door_no,
        "card_no": 0,
        "cert_no": "",
        "acc_no": "",
        "open_time": None,
        "in_time": None,
        "close_time": None,
        "bath_time_s": 0,
        "status_raw": 0,
    }
    door.update(overrides)
    return door


def _snapshot(
    doors: list[dict[str, Any]],
    captured_at: str | None = None,
    source: str = service.SOURCE_DB_WATCH,
) -> dict[str, Any]:
    """构造单帧数据。

    `captured_at` 为帧采集时刻，也是派生过程中唯一的时刻来源。缺省时服务端使用本机
    接收时刻；该值无法反映"间隔时长"，因为测试中两帧仅相差数毫秒，因此所有验证时长的用例
    均须显式传入。

    `source` 区分事件帧与全貌帧，后者仅刷新当前状态而不执行派生（见 service 的常量说明）。
    """
    payload: dict[str, Any] = {"snapshot_id": str(uuid.uuid4()), "source": source, "doors": doors}
    if captured_at is not None:
        payload["captured_at"] = captured_at
    return payload


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ({}, DoorState.FREE),
        ({"card_no": 1001, "open_time": "2026-09-30T12:00:00.000Z"}, DoorState.WAITING),
        (
            {"card_no": 1001, "open_time": "2026-09-30T12:00:00.000Z", "in_time": "2026-09-30T12:01:00.000Z"},
            DoorState.BATHING,
        ),
        (
            {
                "card_no": 1001,
                "open_time": "2026-09-30T12:00:00.000Z",
                "close_time": "2026-09-30T12:10:00.000Z",
                "bath_time_s": 300,
            },
            DoorState.PAUSED,
        ),
        ({"status_raw": 2}, DoorState.SELECTED),
        ({"status_raw": 1, "card_no": 123, "in_time": "2026-09-30T12:00:00.000Z"}, DoorState.REPAIR),
        ({"status_raw": 3}, DoorState.DISABLED),
        ({"acc_no": "A001"}, DoorState.WAITING),
    ],
)
def test_derive_state_covers_all_states(raw: dict[str, Any], expected: DoorState) -> None:
    """派生优先级 repair > disabled > 占用三分支 > selected > free；acc_no 单独也算占用。"""
    assert service.derive_state(_door(1, **raw)) == expected


def test_boolean_is_not_a_valid_door_number() -> None:
    assert service._as_door_no(True) is None


def test_unknown_persisted_state_is_not_assignable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service.crud, "get_door_live", lambda *_args: {"state": "future_state"})

    assert service.can_assign(Session(), "dev-unknown-state", 1) == (False, "future_state")


def test_derived_segment_never_marks_device_flow_complete() -> None:
    assert service._segments_complete([{"source": "derived", "flow_s": 10}], 10) is False
    assert service._segments_complete([{"source": "measured", "flow_s": 10}], 10) is True


def test_snapshot_updates_live_state_and_records_events(fresh_db: str) -> None:
    """帧处理链路：状态写入数据库、状态迁移记录事件、会话随占用状态开启与结束。"""
    device_id = "test-device-0002"
    door_link.feed(device_id, _snapshot([_door(1), _door(2)]))
    live = door_link.get_all_live(device_id)
    assert len(live) == 2
    assert live[1]["state"] == DoorState.FREE.value

    # 三帧的采集时刻由测试显式给出。设备上报的 open_time 与 in_time 仅表示"是否存在"，
    # 其值不参与计算：该值为设备本地墙上时钟，实测偏差可达 24 小时。
    t0 = "2026-09-30T12:00:00.000Z"
    t1 = "2026-09-30T12:01:00.000Z"
    t2 = "2026-09-30T12:02:00.000Z"
    opened = "2026-09-30T12:00:30.000Z"

    door_link.feed(device_id, _snapshot([_door(1, card_no=2001, cert_no="C1"), _door(2)], t0))
    live = door_link.get_all_live(device_id)
    assert live[1]["state"] == DoorState.WAITING.value
    assert live[1]["card_no"] == 2001
    assert live[1]["reported_at"] == t0

    door_link.feed(device_id, _snapshot([_door(1, card_no=2001, cert_no="C1", in_time=opened)], t1))
    assert door_link.get_all_live(device_id)[1]["state"] == DoorState.BATHING.value
    assert door_link.get_open_session(device_id, 1) is not None

    door_link.feed(device_id, _snapshot([_door(1), _door(2)], t2))
    assert door_link.get_open_session(device_id, 1) is None

    events = door_link.list_events(device_id, door_no=1)
    assert [(e["from_state"], e["to_state"]) for e in events] == [
        (DoorState.FREE.value, DoorState.WAITING.value),
        (DoorState.WAITING.value, DoorState.BATHING.value),
        (DoorState.BATHING.value, DoorState.FREE.value),
    ]
    sessions = door_link.list_sessions(device_id)
    assert len(sessions) == 1
    session = sessions[0]
    assert session["card_no"] == 2001
    assert session["ended_at"] != ""
    assert session["total_flow_s"] == 60  # t1 至 t2 区间：上一帧仍处于出水状态，计入时长。
    assert session["assigned_at"] == t0  # 该设备未返回 pong、无偏差可平移，起点取本帧时刻。
    # 设备从未上报 bath_time_s，但观测到 60 秒出水，两者不一致，完整性为假。
    # 该字段表示：本端分段时长之和与设备累计值不一致。
    assert session["segments_complete"] is False

    segments = door_link.list_segments_of(session["id"])
    assert len(segments) == 1
    assert segments[0]["opened_at"] == t1  # 无偏差可平移，开阀时刻回退为首次观测到出水的帧。
    assert segments[0]["flow_s"] == session["total_flow_s"]  # 会话总时长为各分段时长之和。


def test_clock_jump_mid_segment_falls_back_to_the_observed_span(fresh_db: str) -> None:
    """分段内时钟跳变（OTA 重启使无 RTC 设备恢复出厂时钟）：设备轴与观测轴分歧时回退观测值。

    2026-11-22 生产验证：OTA 重启后设备时钟短暂偏移 +2 小时，分段关闭时设备轴差值 7331 秒
    原样写入数据库，而观测差值仅为 257 秒。分歧时取观测值，跳变量不得计入分段时长。
    """
    device_id = "dev-clock-jump-01"
    device_clock.load(device_id, 0.0)  # 设备时钟与服务端对齐。

    t0 = "2026-09-30T12:00:00.000Z"
    opened = "2026-09-30T12:00:30.000Z"
    t1 = "2026-09-30T12:01:00.000Z"
    t2 = "2026-09-30T12:02:00.000Z"
    jumped_close = "2026-09-30T14:01:40.000Z"  # 跳变后的设备时钟：实际关阀 12:01:40 + 2 小时。

    door_link.feed(device_id, _snapshot([_door(1, card_no=1, cert_no="C1")], t0))
    door_link.feed(device_id, _snapshot([_door(1, card_no=1, cert_no="C1", in_time=opened)], t1))
    # OTA 重启：设备时钟跳变至实际时间 +2 小时，偏差更新直接采用该值。
    device_clock.load(device_id, -7200.0)
    door_link.feed(device_id, _snapshot([_door(1, close_time=jumped_close)], t2))

    segments = door_link.list_segments_of(door_link.list_sessions(device_id)[0]["id"])
    assert len(segments) == 1
    assert segments[0]["source"] == "observed"
    assert segments[0]["flow_s"] == 90  # 观测差值：opened_at 12:00:30 → t2 12:02:00。
    assert segments[0]["closed_raw"] == jumped_close  # 设备原始值按原样保存，时刻跳变可追溯。


def _capture_closed_segment(monkeypatch: pytest.MonkeyPatch) -> list[tuple[object, ...]]:
    calls: list[tuple[object, ...]] = []

    def record(*args: object) -> None:
        calls.append(args)

    monkeypatch.setattr(service.crud, "close_segment", record)
    return calls


def test_zero_device_span_falls_back_to_observed_time(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _capture_closed_segment(monkeypatch)
    segment = {
        "id": 1,
        "opened_raw": "2026-09-30T12:00:30.000Z",
        "opened_at": "2026-09-30T12:00:30.000Z",
    }
    door = {"close_time": "2026-09-30T12:00:30Z"}

    service._close_segment(Session(), segment, door, "2026-09-30T12:01:00.000Z", DeviceCaps())

    assert calls[0][3] == 30
    assert calls[0][4] == "observed"


def test_observed_span_over_the_cap_is_truncated(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _capture_closed_segment(monkeypatch)
    segment = {"id": 1, "opened_raw": "", "opened_at": "2026-09-30T12:00:00.000Z"}

    service._close_segment(Session(), segment, {}, "2026-09-30T12:30:00.000Z", DeviceCaps())

    assert calls[0][3] == 1200
    assert calls[0][4] == "capped"


def test_live_time_fields_are_on_the_server_axis(fresh_db: str) -> None:
    """当前状态的三个时间字段为**服务端轴**取值，并非设备上报原始值。

    该设备尚无偏差记录（帧先于首次 pong 到达），无法换算，字段为空：
    空值较设备轴原始值更安全。
    """
    device_id = "dev-rawtime-01"
    opened = "2026-09-30T12:00:00.000Z"

    door_link.feed(device_id, _snapshot([_door(1, card_no=1, cert_no="C", in_time=opened)]))

    live = door_link.get_all_live(device_id)
    assert live[1]["in_time"] == ""


def test_session_owner_change_closes_old_and_opens_new(fresh_db: str) -> None:
    """占用者中途变化：先结旧账再开新账，两个人的时长不并入同一条记录。"""
    device_id = "dev-swap-00001"
    device_link.register_trusted_device(device_id)
    doors = [_door(1, card_no=100, cert_no="A", open_time=rfc3339_after(-30), in_time=rfc3339_after(-25))]
    door_link.feed(device_id, _snapshot(doors))
    first = door_link.get_open_session(device_id, 1)

    doors[0]["card_no"] = 200
    doors[0]["cert_no"] = "B"
    door_link.feed(device_id, _snapshot(doors))

    assert first is not None
    current = door_link.get_open_session(device_id, 1)
    assert current is not None
    assert current["id"] != first["id"]
    assert current["cert_no"] == "B"


def test_missing_doors_are_accepted_and_nonpositive_door_no_skipped(fresh_db: str) -> None:
    """doors 缺失照收（派生跳过）；door_no 非正的条目跳过。

    缺失的 doors 不是协议错误，而是"设备这一帧没有可用的门数据"这条事实。回错误
    会让设备端不删发件箱那一行，把队列堵死。
    """
    device_id = "dev-bad-snap-1"
    empty = door_link.feed(device_id, {"snapshot_id": "s", "source": "db_watch"})
    assert empty == 0

    device_link.register_trusted_device(device_id)
    result = door_link.feed(device_id, _snapshot([_door(0), _door(1)]))
    assert result == 1


def test_last_used_ignores_sessions_that_never_opened(fresh_db: str) -> None:
    """「上次使用」只认开过阀的会话：分配后直接结算那种不算。"""
    device_id = "dev-last-used-1"
    door_link.feed(device_id, _snapshot([_door(1, card_no=1, cert_no="A", open_time=rfc3339_after(-600))]))
    door_link.feed(device_id, _snapshot([_door(1)]))

    assert (device_id, 1) not in door_link.latest_usage_by_door()


def test_last_used_keeps_zero_length_bath(fresh_db: str) -> None:
    """开了阀立刻关（淋浴时长为 0）也要算一次使用：「上次使用」的判据是开阀时刻落过值，
    不是时长。统计层的"算不算用过"另有判据（`flow_s > 0`），两者不要混。"""
    device_id = "dev-last-used-2"
    t0 = "2026-09-30T12:00:00.000Z"
    door_link.feed(device_id, _snapshot([_door(1, card_no=2, cert_no="B", in_time="2026-09-30T12:00:00.000Z")], t0))
    door_link.feed(device_id, _snapshot([_door(1)], "2026-09-30T12:00:00.500Z"))

    row = door_link.latest_usage_by_door()[(device_id, 1)]
    assert row["cert_no"] == "B"
    assert row["opened_at"] == t0  # 无偏差可平移，开阀时刻退回本帧
    assert row["flow_s"] == 0  # 不足一秒，没有可计入的出水


def test_last_used_returns_the_most_recent(fresh_db: str) -> None:
    """同一喷头用过多次时返回开阀时刻最晚的那次。"""
    device_id = "dev-last-used-3"
    for minutes, cert in ((-60, "OLD"), (-10, "NEW")):
        door_link.feed(
            device_id,
            _snapshot(
                [
                    _door(
                        1, card_no=1, cert_no=cert, open_time=rfc3339_after(minutes - 5), in_time=rfc3339_after(minutes)
                    )
                ]
            ),
        )
        door_link.feed(device_id, _snapshot([_door(1)]))

    row = door_link.latest_usage_by_door()[(device_id, 1)]
    assert row["cert_no"] == "NEW"


def test_last_usage_read_model_matches_closed_segments(fresh_db: str) -> None:
    """读模型与段表逐喷头一致：最近关闭段的学号、开阀时刻与时长（ADR-0029）。"""
    from sqlalchemy import select

    from app.core.clock import format_rfc3339
    from app.db.session import session_scope
    from app.modules.door.models import DoorSegment, DoorSession

    device_id = "dev-last-used-read-model"
    t0 = "2026-09-30T12:00:00.000Z"
    t1 = "2026-09-30T12:01:00.000Z"
    t2 = "2026-09-30T12:05:00.000Z"
    t3 = "2026-09-30T12:06:00.000Z"
    door_link.feed(
        device_id,
        _snapshot(
            [
                _door(1, card_no=1, cert_no="A", open_time=t0, in_time=t0),
                _door(2, card_no=2, cert_no="B", open_time=t0, in_time=t0),
            ],
            t0,
        ),
    )
    door_link.feed(device_id, _snapshot([_door(1), _door(2)], t1))
    door_link.feed(device_id, _snapshot([_door(1, card_no=3, cert_no="C", open_time=t2, in_time=t2)], t2))
    door_link.feed(device_id, _snapshot([_door(1)], t3))

    with session_scope() as session:
        rows = session.execute(
            select(DoorSegment, DoorSession.cert_no)
            .join(DoorSession, DoorSession.id == DoorSegment.session_id)
            .where(DoorSegment.closed_at.is_not(None))
        ).all()
    latest: dict[tuple[str, int], tuple[int, str, str, int]] = {}
    for segment, cert_no in rows:
        key = (str(segment.device_id), int(segment.door_no))
        if key not in latest or int(segment.id) > latest[key][0]:
            latest[key] = (
                int(segment.id),
                str(cert_no),
                format_rfc3339(segment.opened_at),
                int(segment.flow_s),
            )
    expected = {key: {"cert_no": value[1], "opened_at": value[2], "flow_s": value[3]} for key, value in latest.items()}
    usage = door_link.latest_usage_by_door()
    actual = {
        key: {"cert_no": row["cert_no"], "opened_at": row["opened_at"], "flow_s": row["flow_s"]}
        for key, row in usage.items()
    }
    assert actual == expected
    doors = {d["door_no"]: d for d in door_link.list_doors(device_id)}
    for door_no in (1, 2):
        row = usage[(device_id, door_no)]
        assert doors[door_no]["last_used_at"] == row["opened_at"]
        assert doors[door_no]["last_used_s"] == row["flow_s"]
        assert doors[door_no]["last_used_cert"] == row["cert_no"]


def test_doors_api_exposes_last_used(fresh_db: str) -> None:
    """喷头列表带"上次使用"三个字段；从没用过的喷头给空值与 0。"""
    device_id = "dev-last-used-4"
    device_link.register_trusted_device(device_id)

    t0 = "2026-09-30T12:00:00.000Z"
    t1 = "2026-09-30T12:01:00.000Z"
    door_link.feed(
        device_id,
        _snapshot(
            [
                _door(1, card_no=7, cert_no="C", in_time="2026-09-30T12:00:30.000Z"),
                _door(2, card_no=8, cert_no="D"),
            ],
            t0,
        ),
    )
    door_link.feed(device_id, _snapshot([_door(1), _door(2)], t1))  # 两门先后释放

    doors = {d["door_no"]: d for d in door_link.list_doors(device_id)}
    # last_used_at 是开阀时刻，无偏差可平移时退回首次观测到出水的那一帧
    assert doors[1]["last_used_at"] == t0
    assert doors[1]["last_used_cert"] == "C"
    assert doors[1]["last_used_s"] == 60  # t0 到 t1：上一帧还在出水，计入
    assert doors[2]["last_used_at"] == ""
    assert doors[2]["last_used_s"] == 0


def test_paused_keeps_this_segments_open_time(fresh_db: str) -> None:
    """已暂停时 `in_time` 仍返回**本分段**开阀时刻，既非空串，也非其他分段时刻。

    设备在关阀时清空 `inTime`（与 `bathTime` 的累加位于同一 SQL 语句），因此帧中无开阀
    时刻。但本分段开阀时刻是服务端已记录的事实（分段表的 `opened_at`）：`in_time`
    语义为"当前分段的开阀时刻"，与阀门当前开闭状态无关；"当前是否出水"由 `state` 表示。
    若该字段为空，管理台与小程序对应单元格也会为空。

    **分为两段是有意设计**：若仅验证单段，"以 `close_time − bath_time_s` 反推"与"取第一段"
    两种错误实现均无法识别。`bath_time_s` 为多段之和，反推结果会落在两段之间。
    """
    device_id = "dev-paused-open-time"
    t0 = "2026-09-30T12:00:00.000Z"  # 分配并开阀。
    t1 = "2026-09-30T12:01:30.000Z"  # 第一段关阀（90 秒）。
    t1b = "2026-09-30T12:03:00.000Z"  # 同一暂停段：关阀后再次到达一帧上报。
    t2 = "2026-09-30T12:05:00.000Z"  # 第二段开阀。
    t3 = "2026-09-30T12:07:30.000Z"  # 第二段关阀；bath_time_s 累计至 240。
    device_clock.load(device_id, 0.0)

    door_link.feed(device_id, _snapshot([_door(1, acc_no="A001", open_time=t0, in_time=t0)], t0))
    door_link.feed(device_id, _snapshot([_door(1, acc_no="A001", open_time=t0, close_time=t1, bath_time_s=90)], t1))
    live = door_link.get_door_live(device_id, 1)
    assert live["state"] == "paused"
    assert live["in_time"] == t0, "第一段：该分段开阀时刻。"

    # 暂停持续至结算，关阀后的每一帧均须返回该值（真实设备上该阶段持续数分钟至数十分钟）。
    # 仅验证关阀帧无法识别"结果仅存活一帧"的错误实现，而该帧正是运维实际观察到的帧。
    door_link.feed(device_id, _snapshot([_door(1, acc_no="A001", open_time=t0, close_time=t1, bath_time_s=90)], t1b))
    assert door_link.get_door_live(device_id, 1)["in_time"] == t0, "同一暂停段的后续帧结果不变。"

    door_link.feed(device_id, _snapshot([_door(1, acc_no="A001", open_time=t0, in_time=t2, bath_time_s=90)], t2))
    door_link.feed(device_id, _snapshot([_door(1, acc_no="A001", open_time=t0, close_time=t3, bath_time_s=240)], t3))
    live = door_link.get_door_live(device_id, 1)
    assert live["state"] == "paused"
    assert live["in_time"] == t2, "第二段：本段开阀时刻，非第一段时刻，也非反推值。"
    assert door_link.list_doors(device_id)[0]["in_time"] == t2, "接口返回同一取值。"


def test_waiting_still_has_no_open_time(fresh_db: str) -> None:
    """等待开阀时 `in_time` 仍为空：本会话还没有过任何一段，这个时刻不存在。

    与上一条成对。它挡住的是把"当前这一段"实现成"这扇门最近的一段"——上一场用过、
    本场还没开阀时，那种写法会把**上一场**的开阀时刻填进来。
    """
    device_id = "dev-waiting-open-time"
    t0 = "2026-09-30T12:00:00.000Z"
    t1 = "2026-09-30T12:02:00.000Z"
    device_clock.load(device_id, 0.0)

    # 先完整用一场：开阀 → 释放
    door_link.feed(device_id, _snapshot([_door(1, acc_no="A001", open_time=t0, in_time=t0)], t0))
    door_link.feed(device_id, _snapshot([_door(1, acc_no="A001", open_time=t0, in_time=t0)], t1))
    door_link.feed(device_id, _snapshot([_door(1)], "2026-09-30T12:03:00.000Z"))
    assert door_link.list_doors(device_id)[0]["state"] == "free"

    # 再分配：新的一场，还没开阀
    door_link.feed(
        device_id,
        _snapshot([_door(1, acc_no="B002", open_time="2026-09-30T12:10:00.000Z")], "2026-09-30T12:10:00.000Z"),
    )
    view = door_link.list_doors(device_id)[0]
    assert view["state"] == "waiting"
    assert view["in_time"] == "", "上一场开过阀，与本场无关"


def test_doors_api_is_public_empty_and_filtered(client: TestClient, fresh_db: str) -> None:
    """GET /doors 公开可查，支持按设备过滤；行只含门域字段（设备事实在设备资源）。"""
    assert client.get("/api/v1/doors").json() == []

    device_id = "dev-doors-1"
    device_link.register_trusted_device(device_id)
    door_link.feed(device_id, _snapshot([_door(2)]))

    doors = client.get("/api/v1/doors", params={"device_id": device_id}).json()
    assert len(doors) == 1
    view = doors[0]
    assert view["door_no"] == 2
    assert view["state"] == "free"
    assert {"device_id", "door_no", "state", "card_no", "cert_no", "reported_at"} <= set(view)
    assert {"last_used_at", "last_used_s", "last_used_cert"} <= set(view)
    # 设备域事实不进喷头行：设备在不在线、叫什么由 /devices 与 device.update 回答
    assert "device_online" not in view
    assert "device_name" not in view

    assert client.get("/api/v1/doors").json()[0]["device_id"] == device_id  # 不带参数列全部设备


def test_stream_door_update_carries_full_state_matching_rest(client: TestClient, fresh_db: str) -> None:
    """door.update 载荷是该设备完整现态行，与 GET /doors 逐字节同构（单一来源证明）。"""
    device_id = "dev-stream-door"
    with client.websocket_connect("/api/v1/stream") as ws:
        door_link.feed(device_id, _snapshot([_door(1, card_no=1001, cert_no="9999000001")]))
        message = json.loads(ws.receive_text())

    assert message["type"] == "door.update"
    payload = message["payload"]
    assert set(payload) == {"device_id", "at", "doors"}
    assert payload["device_id"] == device_id
    rest_rows = client.get("/api/v1/doors", params={"device_id": device_id}).json()
    assert payload["doors"] == rest_rows


def test_stream_pushes_device_update(client: TestClient, fresh_db: str) -> None:
    """设备经网关接入即向订阅者推 device.update（精简载荷）。"""
    device_id = "dev-stream-device"
    with client.websocket_connect("/api/v1/stream") as ws, client.websocket_connect("/gateway/device") as device_ws:
        device_ws.send_text(frames.hello_frame(device_id))
        frames.recv_until(device_ws, "link.hello_ack")
        message = json.loads(ws.receive_text())

    assert message["type"] == "device.update"
    payload = message["payload"]
    assert set(payload) == {"device_id", "name", "online", "retired", "at"}
    assert payload["device_id"] == device_id
    assert payload["online"] is True


def test_stream_with_device_filter_only_pushes_that_device(client: TestClient, fresh_db: str) -> None:
    """带 device_id 参数时服务端只推该设备的事件（握手期过滤）。"""
    target = "dev-stream-target"
    other = "dev-stream-other"
    with client.websocket_connect(f"/api/v1/stream?device_id={target}") as ws:
        door_link.feed(target, _snapshot([_door(1)]))  # 先推一条同步订阅状态
        first = json.loads(ws.receive_text())
        assert first["payload"]["device_id"] == target

        door_link.feed(other, _snapshot([_door(1)]))
        door_link.feed(target, _snapshot([_door(2)]))
        second = json.loads(ws.receive_text())

    assert second["type"] == "door.update"
    assert second["payload"]["device_id"] == target
    assert [door["door_no"] for door in second["payload"]["doors"]] == [1, 2]  # 完整现态，不因 other 事件混入


def test_stream_client_close_ends_session_cleanly(client: TestClient, fresh_db: str) -> None:
    """客户端主动关闭：服务端检测到帧后退出推送循环，收尾无残留。"""
    with client.websocket_connect("/api/v1/stream") as ws:
        door_link.feed("dev-stream-close", _snapshot([_door(1)]))
        json.loads(ws.receive_text())  # 确认推送通道正常。
        ws.close()


def test_startup_snapshot_keeps_events_out_but_still_runs_the_session(fresh_db: str) -> None:
    """全貌帧（`source=startup`）不记录状态迁移，但会话仍正常派生。

    该行为与"状态是否变化"无关：重连与开机均会推送全貌帧，而设备侧状态可能未变化，
    若据此写入 `door_state_event` 会记录并未在该时刻发生的迁移。**会话处理属于另一回事**：
    全貌帧包含设备当时的完整读数，占用中的门可由 `open_time` 平移得出真实起点。此前
    曾同时跳过会话处理，导致"重连时正在使用"的会话整体丢失。
    """
    device_id = "dev-startup-1"
    device_clock.load(device_id, 0.0)
    # 起始状态为空闲：该帧来源为 db_watch，且不涉及占用。
    door_link.feed(device_id, _snapshot([_door(1)], "2026-09-30T12:00:00.000Z"))

    # 全貌帧中喷头显示为被占用且正在出水。该帧表示当前状态，不表示刚完成用户分配。
    door_link.feed(
        device_id,
        _snapshot(
            [
                _door(
                    1,
                    card_no=1,
                    cert_no="A",
                    open_time="2026-09-30T12:01:00.000Z",
                    in_time="2026-09-30T12:04:00.000Z",
                )
            ],
            "2026-09-30T12:05:00.000Z",
            service.SOURCE_STARTUP,
        ),
    )

    assert door_link.get_all_live(device_id)[1]["state"] == DoorState.BATHING.value  # 当前状态已刷新。
    assert door_link.list_events(device_id) == []  # 但无状态迁移记录。
    session = door_link.get_open_session(device_id, 1)
    assert session is not None, "会话照常开出来"
    assert session["assigned_at"] == "2026-09-30T12:01:00.000Z"  # 起点由 open_time 平移
    segment = door_link.list_segments_of(session["id"])
    assert segment, "全貌帧同样要开段——它挡住的只是事件流水"
    assert segment[0]["opened_at"] == "2026-09-30T12:04:00.000Z"  # 开阀时刻由 in_time 平移


def test_startup_snapshot_closes_the_session_it_finds_abandoned(fresh_db: str) -> None:
    """全貌帧发现门已经空了，就把开着的那场结掉。

    设备离线期间人走了，重连时看到的是收尾后的样子。不结的话那场会话永远挂在"进行中"，
    每一个"当前占用"的统计都多算一条。

    **结束时刻落在我们最后看见它的那一帧**，不是重连这一刻：两帧隔了 30 分钟，超过一次
    占用的物理上限，中间必然发生过一次我们没看见的释放。按重连时刻结尾会晚整整半小时，
    而且那种偏晚是系统性的——离线越久偏得越多。
    """
    device_id = "dev-startup-2"
    door_link.feed(device_id, _snapshot([_door(1, card_no=1, cert_no="A")], "2026-09-30T12:00:00.000Z"))

    door_link.feed(
        device_id,
        _snapshot([_door(1)], "2026-09-30T12:30:00.000Z", service.SOURCE_STARTUP),
    )

    assert door_link.get_open_session(device_id, 1) is None
    row = door_link.list_sessions(device_id)[0]
    assert row["ended_at"] == "2026-09-30T12:00:00.000Z"
    assert row["observed_span"] == "gap"  # 中间那半小时我们没看见


def test_last_seen_stops_at_the_last_occupied_frame(fresh_db: str) -> None:
    """`last_seen_at` 停在最后一次确认占着的那一帧，结束帧不动它。

    它把"结束时刻可不可信"变成一个判据：`ended_at` 与它的差就是观测盲区。
    """
    device_id = "dev-lastseen-1"
    t0 = "2026-09-30T12:00:00.000Z"
    t1 = "2026-09-30T12:01:00.000Z"
    t2 = "2026-09-30T12:02:00.000Z"

    door_link.feed(device_id, _snapshot([_door(1, card_no=1, cert_no="A")], t0))
    door_link.feed(device_id, _snapshot([_door(1, card_no=1, cert_no="A", in_time=t0)], t1))
    door_link.feed(device_id, _snapshot([_door(1)], t2))

    row = door_link.list_sessions(device_id)[0]
    assert row["assigned_at"] == t0
    assert row["ended_at"] == t2
    assert row["last_seen_at"] == t1  # 不是 t2——结束那一帧恰恰证明它已经不占了


def test_gap_beyond_session_limit_is_not_counted(fresh_db: str) -> None:
    """两帧间隔超过会话上限：中间必然发生过一次没看见的释放，那段出水不计。

    设备满 SESSION_MAX_S 会强制释放，所以横跨这个间隔的"同一段水"不可能存在——宁可
    少算，也不能把两段接成一段。
    """
    device_id = "dev-gap-1"
    t0 = "2026-09-30T12:00:00.000Z"
    far = "2026-09-30T12:30:00.000Z"  # 与 t0 相隔 1800 秒 > SESSION_MAX_S

    door_link.feed(device_id, _snapshot([_door(1, card_no=1, cert_no="A", in_time=t0)], t0))
    door_link.feed(device_id, _snapshot([_door(1, card_no=1, cert_no="A", in_time=t0)], far))

    row = door_link.list_sessions(device_id)[0]
    assert row["total_flow_s"] == 0


def test_session_survives_process_restart(fresh_db: str) -> None:
    """进程重启后状态不丢失：会话延续仅依赖数据库中的两处持久状态。

    处理帧所需数据均存于表中：`door_live` 提供上一帧的状态与时刻，`usage_session`
    提供进行中的会话与已累计出水时长。处理过程本身无内存状态（仅保留按设备划分的锁，
    且锁不承载语义），因此"重启"无需恢复流程，下一帧按常规处理即可。

    本用例同时验证"重启后不会将同一次占用拆分为两条会话"。
    """
    device_id = "dev-restart-1"
    t0 = "2026-09-30T12:00:00.000Z"
    t1 = "2026-09-30T12:01:00.000Z"

    door_link.feed(device_id, _snapshot([_door(1, card_no=1, cert_no="A", in_time=t0)], t0))

    # 模拟重启：清除进程内全部状态，数据库保持不变，状态保存在数据库中。
    service._device_locks.clear()

    door_link.feed(device_id, _snapshot([_door(1, card_no=1, cert_no="A", in_time=t0)], t1))

    rows = door_link.list_sessions(device_id)
    assert len(rows) == 1, "重启不应将同一次占用拆分为两条会话。"
    assert rows[0]["assigned_at"] == t0, "起点仍为该帧时刻。"
    assert rows[0]["total_flow_s"] == 60, "上一帧处于出水状态的证据跨重启仍然有效。"


def test_door_no_must_be_a_strict_in_range_integer(fresh_db: str) -> None:
    """门号必须为 1..48 范围内的严格整数，不得截断或宽容处理。

    门号决定"对应哪个喷头"。`3.7` 截断为 `3` 会将无效数据伪装为 3 号喷头的真实读数，
    导致错误记录归属至其他用户；其余数值字段可宽容处理，此字段不可。
    """
    device_id = "dev-door-no"
    result = door_link.feed(
        device_id,
        _snapshot([_door(1), _door("2"), _door(3.0), _door(3.7), _door(0), _door(49), _door("abc")]),
    )
    assert result == 3  # 仅 1、"2"、3.0 合法。
    assert sorted(door_link.get_all_live(device_id)) == [1, 2, 3]


def test_duplicate_door_no_in_one_frame_keeps_the_last(fresh_db: str) -> None:
    """同一帧内重复门号取最后一条记录。

    设备按门号整行读取，重复记录仅可能来自拼装错误，取后者符合"后出现数据覆盖前者"的语义。
    每帧仅处理一次，否则同一帧中会先以甲创建会话、再以乙触发换人，产生额外用户与会话记录。
    """
    device_id = "dev-dup-door"
    door_link.feed(device_id, _snapshot([_door(1)]))
    door_link.feed(device_id, _snapshot([_door(1, card_no=1, cert_no="甲"), _door(1, card_no=2, cert_no="乙")]))

    live = door_link.get_all_live(device_id)
    assert live[1]["cert_no"] == "乙"

    # 去重后仅创建一条会话。若不去重，将先以甲创建会话、再以乙触发结束旧会话并创建新会话，同一帧产生额外用户与记录。
    sessions = door_link.list_sessions(device_id)
    assert [row["cert_no"] for row in sessions] == ["乙"]


def test_numeric_fields_are_clamped_not_trusted(fresh_db: str) -> None:
    """负卡号归零，出水秒数限制在 [0, 一天]。

    负卡号会生成无效占用者（占用判据为"卡号非 0"）；出水秒数的负值与超大值均属于无效数据。
    上限取一天而不是设备上限，因为设备上限由配置下发，可能随时调整。
    """
    device_id = "dev-clamp"
    door_link.feed(device_id, _snapshot([_door(1, card_no=-5, cert_no="A", bath_time_s=-1)]))
    assert door_link.get_all_live(device_id)[1]["state"] == DoorState.FREE.value

    door_link.feed(device_id, _snapshot([_door(1, card_no=1, cert_no="A", bath_time_s=99_999_999)]))
    assert door_link.get_all_live(device_id)[1]["bath_time_s"] == 86400


def test_occupant_falls_back_to_acc_no_when_cert_no_is_blank(fresh_db: str) -> None:
    """证件号为空时占用者回退为账户号。

    回退仅覆盖极端输入（实测两者始终同时有值）；若缺失该逻辑，仅含 `acc_no` 的帧会被
    视为"无人认领"，按用户统计时生成空身份。
    """
    device_id = "dev-occupant"
    door_link.feed(device_id, _snapshot([_door(1, card_no=0, cert_no="", acc_no="7000000001")]))

    session = door_link.get_open_session(device_id, 1)
    assert session is not None
    assert session["cert_no"] == "7000000001"


def test_derivation_failure_returns_ok(fresh_db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """派生失败在 service 内部处理：返回 ok 并正常发送回执。

    不返回回执会导致设备重发同一条数据并阻塞队列；遗漏的状态边沿由下一帧的 diff 补齐。
    """

    failure = RuntimeError("boom")

    def boom(_door: object) -> object:
        raise failure

    monkeypatch.setattr(service, "derive_state", boom)

    result = door_link.feed("dev-derive-fail", _snapshot([_door(1)]))

    assert result == 0


def test_every_door_state_has_a_label() -> None:
    """每个状态都必须有界面文案。

    枚举与文案现在分居 models 与 doors.schemas 两处，这条测试守住原来的
    "加状态不忘文案"：漏一个，state_label 会 KeyError。
    """
    from app.modules.door.schemas import state_label

    for state in DoorState:
        assert state_label(state)
