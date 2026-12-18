"""设备档案、链路事件与设备日志的持久化。

- `register` 只覆盖版本、能力、时刻与开机时间，不动 name / trusted / sort_order
- 展示顺序以 `sort_order` 为准，同序回落到名字的自然排序
- 设备日志每个（设备，种类）只留最近 `LOG_KEEP` 份

时间一律接收带时区的 `datetime`，返回的记录把时刻序列化成 RFC 3339 字符串。
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.contracts import DeviceLogKind, DeviceRecord, HoldSource, LinkEvent
from app.core.clock import format_rfc3339
from app.core.tokens import generate_token, hash_token
from app.db.base import utcnow
from app.modules.device.models import Device, DeviceCredential, DeviceLinkEvent, DeviceLog
from app.modules.device.schemas import DeviceFacts

LOG_KEEP = 5

_NATURAL_SPLIT = re.compile(r"(\d+)")


def _natural_name_key(name: str) -> list[tuple[int, object]]:
    """名字的自然排序键：数字段按数值比（1F < 2F < 10F），其余按字面。"""
    return [(0, int(part)) if part.isdigit() else (1, part) for part in _NATURAL_SPLIT.split(name)]


def _find(session: Session, device_id: str) -> Device | None:
    return session.scalars(select(Device).where(Device.id == device_id)).one_or_none()


def get(session: Session, device_id: str) -> DeviceRecord | None:
    row = _find(session, device_id)
    return as_record(row) if row is not None else None


def list_all(session: Session) -> list[DeviceRecord]:
    """全部设备，按手动顺序，同序按名字自然排序。

    自然序 SQLite 表达不了，所以在 Python 侧补——数据库只负责 `sort_order`。
    """
    rows = session.scalars(select(Device).order_by(Device.sort_order)).all()
    records = [as_record(row) for row in rows]
    records.sort(key=lambda record: (int(record["sort_order"]), _natural_name_key(record["name"])))
    return records


def register(
    session: Session,
    device_id: str,
    app_version: str,
    version_code: int,
    os_version: str,
    capabilities: list[str],
    ip: str,
    booted_at: datetime,
    seen_at: datetime,
) -> None:
    """上线登记。新设备排到末尾，已登记的设备不动位置。"""
    row = _find(session, device_id)
    if row is None:
        highest = session.scalar(select(func.max(Device.sort_order)))
        row = Device(
            id=device_id,
            app_version=app_version,
            version_code=version_code,
            os_version=os_version,
            capabilities=list(capabilities),
            last_seen_at=seen_at,
            last_ip=ip,
            booted_at=booted_at,
            sort_order=int(highest) + 1 if highest is not None else 0,
        )
        session.add(row)
    else:
        row.app_version = app_version
        row.version_code = version_code
        row.os_version = os_version
        row.capabilities = list(capabilities)
        row.last_seen_at = seen_at
        row.last_ip = ip
        row.booted_at = booted_at
    session.commit()


def touch_seen(session: Session, device_id: str, seen_at: datetime) -> None:
    row = _find(session, device_id)
    if row is not None:
        row.last_seen_at = seen_at
        session.commit()


def set_name(session: Session, device_id: str, name: str) -> bool:
    row = _find(session, device_id)
    if row is None:
        return False
    row.name = name
    session.commit()
    return True


def set_trusted(session: Session, device_id: str, trusted: bool) -> bool:
    row = _find(session, device_id)
    if row is None:
        return False
    row.trusted = trusted
    session.commit()
    return True


def set_retired(session: Session, device_id: str, retired: bool) -> bool:
    """停用/恢复。停用即拒绝握手与自注册，历史数据全部保留。"""
    row = _find(session, device_id)
    if row is None:
        return False
    row.retired_at = utcnow() if retired else None
    session.commit()
    return True


def set_device_facts(
    session: Session,
    device_id: str,
    auto_close_time: str,
    auto_open_time: str,
    zone_offset_minutes: int,
    max_batch_time_min: int | None,
    max_in_space_time_min: int | None,
    max_batch_space_time_min: int | None,
) -> bool:
    """落一份 device.status 上报事实（影子行的 reported 部分）。设备不在册返回 False。"""
    row = _find(session, device_id)
    if row is None:
        return False
    row.auto_close_time = auto_close_time
    row.auto_open_time = auto_open_time
    row.zone_offset_minutes = zone_offset_minutes
    row.max_batch_time_min = max_batch_time_min
    row.max_in_space_time_min = max_in_space_time_min
    row.max_batch_space_time_min = max_batch_space_time_min
    row.facts_at = utcnow()
    session.commit()
    return True


def device_facts(session: Session, device_id: str) -> DeviceFacts | None:
    """上报事实（开关机计划 + 出水/占用阈值）；电源计划未上报过时 None。

    唯一消费入口：hold 对账（触发与恢复都按它换算）、段长与续期阈值的按设备取值、
    设备页展示。电源计划缺哪一项都按整体缺失处理
    ——半个计划没法对账；阈值三项可空，消费方按 contracts 的默认回退。
    """
    row = _find(session, device_id)
    if row is None or not row.auto_close_time or not row.auto_open_time:
        return None
    if row.zone_offset_minutes is None:
        return None
    return DeviceFacts(
        auto_close_time=str(row.auto_close_time),
        auto_open_time=str(row.auto_open_time),
        zone_offset_minutes=int(row.zone_offset_minutes),
        max_batch_time_min=row.max_batch_time_min,
        max_in_space_time_min=row.max_in_space_time_min,
        max_batch_space_time_min=row.max_batch_space_time_min,
    )


def get_hold(session: Session, device_id: str) -> dict[str, Any] | None:
    """hold 状态：意图建立即非 None（`hold_offset_s` NULL 表示尚未施加）。无行给 None。"""
    row = _find(session, device_id)
    if row is None or row.hold_started_at is None:
        return None
    return {
        "started_at": row.hold_started_at,
        "source": HoldSource(row.hold_source) if row.hold_source is not None else None,
        "offset_s": row.hold_offset_s,
        "assignments": list(row.hold_assignments or []),
        "arming_deadline": row.arming_deadline,
    }


def start_hold(session: Session, device_id: str, source: HoldSource) -> None:
    """建立 hold 意图（状态先行）：对账器随后施加偏置。已在 hold 中时是空操作。"""
    row = _find(session, device_id)
    if row is None or row.hold_started_at is not None:
        return
    row.hold_started_at = utcnow()
    row.hold_source = source
    row.hold_offset_s = None
    row.hold_assignments = None
    row.arming_deadline = None
    session.commit()


def mark_hold_armed(session: Session, device_id: str, arming_deadline: datetime) -> None:
    """记录布防已写入、拨钟未完成的状态，先保存 MCU 截止时间。

    该步骤用于区分"意图尚未发送任何命令"与"整夜覆盖布防已生效、仅偏置未写入"
    （见 power.service 的恢复分支）：前者取消意图不操作设备，后者清除状态会使整夜
    覆盖布防保留在 MCU 上。

    hold 已被清除时为空操作，避免迟到的布防结果恢复已清除的状态。
    """
    row = _find(session, device_id)
    if row is None or row.hold_started_at is None:
        return
    row.arming_deadline = arming_deadline
    session.commit()


def mark_hold_applied(
    session: Session,
    device_id: str,
    offset_s: int,
    assignments: list[dict[str, Any]],
    arming_deadline: datetime,
) -> None:
    """记录偏置已施加：墙钟等于真实时间加偏移，MCU 截止时间写入数据库（崩溃后对账可见）。

    started_at 记录施加时刻（覆盖意图建立时刻）：恢复时刻等于施加时刻加偏移，
    恢复判定与看板均依据该时间轴计算，两者必须保持一致。
    """
    row = _find(session, device_id)
    if row is None or row.hold_started_at is None:
        return
    row.hold_started_at = utcnow()
    row.hold_offset_s = offset_s
    row.hold_assignments = assignments
    row.arming_deadline = arming_deadline
    session.commit()


def clear_hold(session: Session, device_id: str) -> None:
    """恢复 following_schedule 状态：清空全部 hold 列（幂等）。"""
    row = _find(session, device_id)
    if row is None or row.hold_started_at is None:
        return
    row.hold_started_at = None
    row.hold_source = None
    row.hold_offset_s = None
    row.hold_assignments = None
    row.arming_deadline = None
    session.commit()


def mark_assignment(session: Session, device_id: str, index: int, *, done: bool) -> None:
    """重分配的一次性标记：写入 hold_assignments 对应项，进程重启不丢失。"""
    row = _find(session, device_id)
    if row is None or row.hold_assignments is None:
        return
    assignments = list(row.hold_assignments)
    if 0 <= index < len(assignments):
        assignments[index] = {**assignments[index], "done": done, "failed": not done}
        row.hold_assignments = assignments
        session.commit()


def mark_assignment_attempted(session: Session, device_id: str, index: int, attempted_at: str) -> None:
    """命令已下发、会话尚未观察：记录尝试时刻，等待下一帧/下一轮对账确认。"""
    row = _find(session, device_id)
    if row is None or row.hold_assignments is None:
        return
    assignments = list(row.hold_assignments)
    if 0 <= index < len(assignments):
        assignments[index] = {**assignments[index], "attempted_at": attempted_at}
        row.hold_assignments = assignments
        session.commit()


def cancel_assignment(session: Session, device_id: str, index: int) -> None:
    """取消一条尚未完成的重分配（用户已显式结算）：不再尝试，也不计为已重分配。"""
    row = _find(session, device_id)
    if row is None or row.hold_assignments is None:
        return
    assignments = list(row.hold_assignments)
    if 0 <= index < len(assignments):
        assignments[index] = {**assignments[index], "cancelled": True}
        row.hold_assignments = assignments
        session.commit()


def set_order(session: Session, device_ids: list[str]) -> None:
    for position, device_id in enumerate(device_ids):
        row = _find(session, device_id)
        if row is not None:
            row.sort_order = position
    session.commit()


def get_clock_skew(session: Session, device_id: str) -> float:
    row = _find(session, device_id)
    return float(row.clock_skew_s) if row is not None else 0.0


def set_clock_skew(session: Session, device_id: str, skew_s: float) -> None:
    row = _find(session, device_id)
    if row is not None:
        row.clock_skew_s = skew_s
        session.commit()


def insert_link_event(
    session: Session,
    device_id: str,
    event: LinkEvent,
    occurred_at: datetime,
    reason: str = "",
) -> None:
    row = _find(session, device_id)
    if row is None:
        return
    session.add(DeviceLinkEvent(device_id=row.id, occurred_at=occurred_at, event=event, reason=reason))
    session.commit()


def link_events(session: Session, device_id: str, before: datetime) -> list[dict[str, str]]:
    """`before` 之前的全部上下线事件，按时间升序。

    必须给到窗口之前的事件：设备在窗口开始前已掉线、窗口内才上线的那段同样是离线。
    """
    row = _find(session, device_id)
    if row is None:
        return []
    events = session.scalars(
        select(DeviceLinkEvent)
        .where(DeviceLinkEvent.device_id == row.id, DeviceLinkEvent.occurred_at < before)
        .order_by(DeviceLinkEvent.occurred_at)
    ).all()
    return [{"occurred_at": format_rfc3339(item.occurred_at), "event": str(item.event)} for item in events]


def list_link_events(session: Session, device_id: str | None = None, limit: int = 100) -> list[dict[str, str]]:
    """上下线事件，按时间倒序（链路历史的只读出口）；device_id 给定时只看该设备。"""
    statement = select(DeviceLinkEvent).order_by(DeviceLinkEvent.id.desc()).limit(limit)
    if device_id is not None:
        row = _find(session, device_id)
        if row is None:
            return []
        statement = statement.where(DeviceLinkEvent.device_id == row.id)
    events = session.scalars(statement).all()
    return [
        {
            "device_id": str(item.device_id),
            "occurred_at": format_rfc3339(item.occurred_at),
            "event": str(item.event),
            "reason": item.reason or "",
        }
        for item in events
    ]


def list_device_logs(session: Session, device_id: str, kind: DeviceLogKind, limit: int = 20) -> list[dict[str, str]]:
    """该设备某类日志的上送历史，按时间倒序（每次上送一行，保留 LOG_KEEP 份）。"""
    row = _find(session, device_id)
    if row is None:
        return []
    logs = session.scalars(
        select(DeviceLog)
        .where(DeviceLog.device_id == row.id, DeviceLog.kind == kind)
        .order_by(DeviceLog.id.desc())
        .limit(limit)
    ).all()
    return [{"uploaded_at": format_rfc3339(log.uploaded_at), "content": log.content} for log in logs]


def append_device_log(
    session: Session,
    device_id: str,
    kind: DeviceLogKind,
    content: str,
    uploaded_at: datetime,
) -> None:
    """落一份日志，并把该（设备，种类）超量的旧份裁掉。"""
    row = _find(session, device_id)
    if row is None:
        return
    session.add(DeviceLog(device_id=row.id, kind=kind, content=content, uploaded_at=uploaded_at))
    session.flush()
    keep_ids = session.scalars(
        select(DeviceLog.id)
        .where(DeviceLog.device_id == row.id, DeviceLog.kind == kind)
        .order_by(DeviceLog.id.desc())
        .limit(LOG_KEEP)
    ).all()
    session.execute(
        delete(DeviceLog).where(
            DeviceLog.device_id == row.id,
            DeviceLog.kind == kind,
            DeviceLog.id.not_in(keep_ids),
        )
    )
    session.commit()


def latest_device_log(session: Session, device_id: str, kind: DeviceLogKind) -> dict[str, str] | None:
    row = _find(session, device_id)
    if row is None:
        return None
    log = session.scalars(
        select(DeviceLog)
        .where(DeviceLog.device_id == row.id, DeviceLog.kind == kind)
        .order_by(DeviceLog.id.desc())
        .limit(1)
    ).one_or_none()
    if log is None:
        return None
    return {"content": log.content, "uploaded_at": format_rfc3339(log.uploaded_at)}


def as_record(row: Device) -> DeviceRecord:
    # capabilities 若被外部写成非数组（手改库、旧数据形状），按「未声明」处理而不是让
    # 单条查询失败——档案读取位于守卫链上，无法读取将导致设备完全不可用。
    caps = row.capabilities if isinstance(row.capabilities, list) else []
    record: DeviceRecord = {
        "device_id": row.id,
        "name": row.name,
        "trusted": bool(row.trusted),
        "retired": row.retired_at is not None,
        "app_version": row.app_version,
        "version_code": int(row.version_code),
        "os_version": row.os_version,
        "capabilities": list(caps),
        "online": False,
        "last_seen_at": format_rfc3339(row.last_seen_at) if row.last_seen_at else "",
        "last_ip": row.last_ip or "",
        "booted_at": format_rfc3339(row.booted_at) if row.booted_at else "",
        "clock_skew_s": float(row.clock_skew_s),
        "auto_close_time": str(row.auto_close_time or ""),
        "auto_open_time": str(row.auto_open_time or ""),
        "zone_offset_minutes": int(row.zone_offset_minutes) if row.zone_offset_minutes is not None else None,
        "facts_at": format_rfc3339(row.facts_at) if row.facts_at else "",
        "sort_order": int(row.sort_order),
    }
    return record


# ── 设备凭据 ──


def issue(
    session: Session,
    device_id: str,
    label: str = "",
) -> str | None:
    """签发一枚令牌，返回明文（只返回这一次）。设备不存在时返回 None。"""
    if session.get(Device, device_id) is None:
        return None
    token = generate_token()
    session.add(
        DeviceCredential(
            device_id=device_id,
            token_hash=hash_token(token),
            label=label,
        )
    )
    session.commit()
    return token


def list_for_device(session: Session, device_id: str) -> list[dict[str, object]]:
    """列出某设备的凭据元数据；明文不存库，所以这里没有 token 字段。

    生产路径暂无消费者：凭据事实的读者是派生测试——它是本域的读原语。
    """
    rows = session.scalars(
        select(DeviceCredential)
        .where(DeviceCredential.device_id == device_id, DeviceCredential.revoked_at.is_(None))
        .order_by(DeviceCredential.id)
    ).all()
    return [
        {
            "id": int(row.id),
            "label": row.label,
            "created_at": row.created_at,
        }
        for row in rows
    ]


def revoke_all(session: Session, device_id: str, now: datetime | None = None) -> int:
    """吊销该设备全部有效凭据，返回吊销条数。轮换前先调用它。"""
    stamp = now or utcnow()
    active_ids = session.scalars(
        select(DeviceCredential.id).where(
            DeviceCredential.device_id == device_id,
            DeviceCredential.revoked_at.is_(None),
        )
    ).all()
    if active_ids:
        session.execute(update(DeviceCredential).where(DeviceCredential.id.in_(active_ids)).values(revoked_at=stamp))
        session.commit()
    return len(active_ids)


def revoke(session: Session, token: str, now: datetime | None = None) -> bool:
    """按令牌吊销（运维手里只有明文，没有行 id）。"""
    row = session.scalars(
        select(DeviceCredential).where(DeviceCredential.token_hash == hash_token(token))
    ).one_or_none()
    if row is None or row.revoked_at is not None:
        return False
    row.revoked_at = now or utcnow()
    session.commit()
    return True


def authenticate_device(session: Session, token: str) -> str | None:
    """令牌有效则返回设备业务标识，否则 None。

    校验两件事：摘要存在、未吊销。凭据没有过期语义——生命周期就是
    签发→吊销（enroll 轮换即吊销重发），不存在"到点失效"的第三态。
    """
    row = session.execute(
        select(DeviceCredential, Device.id)
        .join(Device, DeviceCredential.device_id == Device.id)
        .where(DeviceCredential.token_hash == hash_token(token))
    ).first()
    if row is None:
        return None
    credential, business_id = row
    if credential.revoked_at is not None:
        return None
    return str(business_id)


__all__: list[str] = [
    "LOG_KEEP",
    "append_device_log",
    "as_record",
    "authenticate_device",
    "cancel_assignment",
    "clear_hold",
    "device_facts",
    "get",
    "get_clock_skew",
    "get_hold",
    "insert_link_event",
    "issue",
    "latest_device_log",
    "link_events",
    "list_all",
    "list_device_logs",
    "list_for_device",
    "list_link_events",
    "mark_assignment",
    "mark_assignment_attempted",
    "mark_hold_applied",
    "mark_hold_armed",
    "register",
    "revoke",
    "revoke_all",
    "set_clock_skew",
    "set_device_facts",
    "set_name",
    "set_order",
    "set_retired",
    "set_trusted",
    "start_hold",
    "touch_seen",
]
