"""设备连接注册表：每个 device_id 对应一条活动连接，重连替换旧连接。

位于 core 而非网关模块：devices、sessions、ota、bridge 与 config 等多个
领域将其作为"设备是否在线"的唯一事实来源，而网关路由又依赖这些领域的服务；
若保留在网关包内会形成 `gateway.routes → devices.service → gateway.*` 的模块循环。
该模块为无依赖基础设施，下沉至 core 后依赖方向严格向下。
"""

import asyncio

from fastapi import WebSocket
from starlette.websockets import WebSocketDisconnect

SEND_TIMEOUT_S = 5.0


class ConnectionManager:
    def __init__(self) -> None:
        self._connections: dict[str, WebSocket] = {}
        #: 每条连接的身份世代：同一设备重连时递增。推送方据此识别新连接，
        #: 无需等待内容变化或保活周期，刚握手的设备可立即获取当前状态。
        self._generations: dict[str, int] = {}
        #: 当前连接 `link.hello_ack` 里的服务端时刻（RFC 3339）：重连后重放的旧帧
        #: 按它判定（ADR-0029 的连接边界新鲜度）。
        self._connected_at: dict[str, str] = {}

    def register(self, device_id: str, ws: WebSocket, connected_at: str = "") -> WebSocket | None:
        """注册连接并返回被替换的旧连接（如存在）。

        调用方（网关握手）获取旧连接后必须关闭：校园网静默丢包时旧连接在 TCP
        层已断开但未发送 FIN/RST，旧处理协程阻塞在 receive_text() 上永不返回；关闭
        旧 WebSocket 会使 receive_text() 立即抛出 WebSocketDisconnect，finally 块得以执行。
        """
        old_ws = self._connections.get(device_id)
        self._connections[device_id] = ws
        self._generations[device_id] = self._generations.get(device_id, 0) + 1
        self._connected_at[device_id] = connected_at
        return old_ws

    def generation_of(self, device_id: str) -> int:
        """返回该设备连接的身份世代；无连接时为 0。

        世代仅用于判断连接是否更换，不代表业务状态。调用方直接 monkeypatch
        `_connections` 时（测试替身）同样返回 0，避免同一替身被误判为新连接。
        """
        return self._generations.get(device_id, 0)

    def connected_at(self, device_id: str) -> str:
        """当前连接 `link.hello_ack` 的服务端时刻；没有连接或未记录时为空串。"""
        return self._connected_at.get(device_id, "")

    def unregister(self, device_id: str, ws: WebSocket) -> bool:
        """注销连接，返回该连接是否为当前连接。

        返回值用于判断本次断开是否表示设备离线：重连时新连接替换旧连接，
        被替换的旧连接随后收尾，此时设备仍在线，返回 False。

        不得使用 `is_online` 代替：该函数仅表示当前是否存在连接。重连后旧连接收尾时，
        若新连接也已断开，`is_online` 同样为假，会导致同一次离线被记录两次。
        """
        if self._connections.get(device_id) is ws:
            del self._connections[device_id]
            self._generations.pop(device_id, None)
            self._connected_at.pop(device_id, None)
            return True
        return False

    def get(self, device_id: str) -> WebSocket | None:
        return self._connections.get(device_id)

    def is_online(self, device_id: str) -> bool:
        return device_id in self._connections

    def online_connections(self) -> list[tuple[str, WebSocket]]:
        return list(self._connections.items())

    async def send_to(self, device_id: str, data: str) -> bool:
        """向指定设备的活动连接发送文本帧；连接不存在或已断开返回 False。

        调用方据返回值决策（例如把命令标为 device.offline），因此这里不抛异常。
        """
        ws = self._connections.get(device_id)
        if ws is None:
            return False
        try:
            await asyncio.wait_for(ws.send_text(data), timeout=SEND_TIMEOUT_S)
        except TimeoutError, WebSocketDisconnect, RuntimeError:
            # 连接在发送瞬间断开，或对端停止读取：返回 False，让调用方按离线处理。
            return False
        return True

    async def disconnect(self, device_id: str) -> bool:
        """主动断开设备的活动连接（设备会按重连退避自动重连）。

        用于信任位等**只在握手时生效**的状态变更之后：让设备重新 hello，新状态才能
        被它带上。连接不存在返回 False，不抛异常。
        """
        ws = self._connections.get(device_id)
        if ws is None:
            return False
        try:
            await ws.close(code=1000)
        except WebSocketDisconnect, RuntimeError:
            return False
        return True


# 模块级单例。注意：消费方应使用 `from app.core.connections import manager`
# （取得实例），而非 `from app.core import connections`（那会拿到子模块对象）。
manager = ConnectionManager()
