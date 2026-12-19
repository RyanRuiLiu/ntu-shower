"""ADB 桥：唯一的建立点与回收点。

每条桥持有本机回环监听套接字、到设备的 WebSocket 与本机 TCP 流三类资源，生命周期
完全一致，因此建立与销毁各有唯一入口：`AdbBridge.open` 负责建立（成功后才进入注册表），
`AdbBridge.recycle` 负责销毁并从注册表移除。显式关桥、设备 WebSocket 断开与寿命到期等全部
结束路径均只调用 `recycle`，不执行各自清理；分散收尾会遗漏监听套接字，端口被占用后
每次开桥均返回 Errno 98。

监听端口按设备固定分配，运维的 adb connect 脚本可使用固定端口；重新打开时上一轮监听
可能尚未完全释放，open 为此执行退避重试。
"""

import asyncio
import contextlib
import uuid
from collections.abc import Awaitable, Callable

from fastapi import WebSocket

from app.core.config import settings
from app.core.logging import log_event
from app.core.problems import PORT_UNAVAILABLE, ApiProblemError

BRIDGE_BUFFER_SIZE = 65536
PENDING_MAX = 1024 * 1024  # 对端未就绪时的有界缓冲

#: 监听套接字接收到 adb 客户端时的处理函数。使用字符串注解是因为类定义时注解
#: 会求值，该别名必须位于类定义之前才可被方法签名引用。
ClientHandler = Callable[["AdbBridge", asyncio.StreamReader, asyncio.StreamWriter], Awaitable[None]]

#: 监听端口被上一轮占用时的退避重试上限，合计约 4.5 秒，控制在本项目单例超时
#: 约定（5 秒）内；超过该时长应排查端口未释放的原因。
BIND_ATTEMPTS = 5
BIND_BACKOFF_S = 0.3

#: 可分配的回环端口数，与 compose 发布到主机的端口段一致（15555–15564）。
#: 超出后开桥直接返回端口不可用，不分配主机上未映射的端口。
MAX_PORTS = 10


class AdbBridge:
    """单条 ADB 桥；仅 open 可创建，仅 recycle 可销毁。

    不使用 dataclass：字段之间存在一致性要求（存在 tcp_writer 才有 tcp_reader，server
    仅在建立成功后非空），构造过程由 open 统一完成，不会产生不完整实例。
    """

    def __init__(self, device_id: str, port: int, generation: int, trace_id: str) -> None:
        self.device_id = device_id
        self.port = port
        self.generation = generation
        #: 建立桥的请求 trace-id，桥设备连接断开时的 session_end 审计沿用同一链路。
        self.trace_id = trace_id
        self.opened_at = 0.0
        self.server: asyncio.AbstractServer | None = None
        self.device_ws: WebSocket | None = None
        self.tcp_writer: asyncio.StreamWriter | None = None
        self.tcp_reader: asyncio.StreamReader | None = None
        self.pump_task: asyncio.Task[None] | None = None
        self.pending_to_device = bytearray()
        self.pending_to_tcp = bytearray()
        self.recycled = False

    @classmethod
    async def open(
        cls, device_id: str, generation: int, port: int, on_client: ClientHandler, trace_id: str
    ) -> AdbBridge:
        """建立桥：绑定本机回环监听，成功后登记至注册表。

        失败一律抛出且不保留不完整桥：未进入注册表的对象无人回收，因此此处保证要么
        完整（监听已绑定且已登记），要么不存在任何残留。登记在此完成，调用方
        无需另行调用 attach。
        """
        bridge = cls(device_id, port, generation, trace_id)
        bridge.opened_at = asyncio.get_running_loop().time()

        async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            await on_client(bridge, reader, writer)

        server = None
        last_error: OSError | None = None
        for attempt in range(BIND_ATTEMPTS):
            try:
                server = await asyncio.start_server(handle, "127.0.0.1", port)
                break
            except OSError as exc:
                last_error = exc
                await asyncio.sleep(BIND_BACKOFF_S * (attempt + 1))
        if server is None:
            raise ApiProblemError(PORT_UNAVAILABLE, f"端口 {port} 被占用：{last_error}")

        bridge.server = server
        registry.attach(bridge)
        return bridge

    @property
    def connected(self) -> bool:
        """设备 WS（隧道半边）就绪。"""
        return self.device_ws is not None

    @property
    def has_adb_client(self) -> bool:
        """adb 客户端（TCP 半边）已接入。"""
        return self.tcp_writer is not None

    def bind_device(self, ws: WebSocket) -> None:
        """把已通过配对校验的设备 WS 接到这条桥上（nonce 消费在路由侧完成）。"""
        self.device_ws = ws

    def attach_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> bool:
        """接入一个 adb 客户端；已有客户端时拒绝。

        一个世代只服务一个客户端：并发的 adb 各自发 service 请求，隧道只有一条，
        交错后无法对应请求与响应。
        """
        if self.tcp_writer is not None:
            return False
        self.tcp_reader = reader
        self.tcp_writer = writer
        return True

    async def detach_client(self) -> None:
        """断开当前 adb 客户端，保留桥并恢复等待下一个客户端的状态。

        取消泵任务后不 await：TCP socket 关闭会使 read 立即抛出异常退出；等待
        会在 WS 断开与 drain 并发时形成相互等待。
        """
        if self.pump_task is not None and not self.pump_task.done():
            self.pump_task.cancel()
        self.pump_task = None
        if self.tcp_writer is not None:
            # 对端可能已消失，关闭动作可能抛出异常；清理流程必须继续执行。
            with contextlib.suppress(Exception):
                self.tcp_writer.close()
        self.tcp_writer = None
        self.tcp_reader = None
        self.pending_to_tcp.clear()

    async def recycle(self, reason: str) -> None:
        """销毁该桥并从注册表移除，幂等。

        reason 仅用于日志但为必需参数：多条结束路径可能同时关闭同一条桥，日志须
        能说明该桥何时、因何关闭。幂等同样为必需项：重复调用 asyncio.Server.close()
        会访问内部已清空的成员。
        """
        if self.recycled:
            return
        self.recycled = True
        log_event(
            "INFO",
            "bridge.recycled",
            "ADB 桥已回收",
            device_id=self.device_id,
            port=self.port,
            generation=self.generation,
            reason=reason,
        )

        await self.detach_client()
        if self.device_ws is not None:
            # 连接可能已断开，关闭失败不影响回收。
            with contextlib.suppress(Exception):
                await self.device_ws.close()
            self.device_ws = None
        if self.server is not None:
            self.server.close()
            with contextlib.suppress(Exception):
                await self.server.wait_closed()
            self.server = None
        self.pending_to_device.clear()
        registry.detach(self)


class BridgeRegistry:
    """全局索引：仅查询该设备是否存在桥，不管理桥的生命周期。

    四份映射对应四类信息（待配对、已建立、端口分配、世代），修改仅发生在
    attach 与 detach 两处。
    """

    def __init__(self) -> None:
        # device_id → (generation, nonce, 下发时刻)。记录时刻使"设备一直未连接"的
        # 待配对状态可以过期，不会永久挂起。
        self.pending: dict[str, tuple[int, str, float]] = {}
        self._active: dict[str, AdbBridge] = {}
        self._ports: dict[str, int] = {}
        self._generation: dict[str, int] = {}

        # 开桥与关桥共用同一把全局锁：两者中间均含 await，会让出事件循环，并发请求会
        # 交错读取不完整状态。开关桥属于低频操作，串行化代价可忽略。
        self.op_lock = asyncio.Lock()

    def get(self, device_id: str) -> AdbBridge | None:
        return self._active.get(device_id)

    def attach(self, bridge: AdbBridge) -> None:
        self._active[bridge.device_id] = bridge

    def detach(self, bridge: AdbBridge) -> None:
        """仅移除当前实例对应的记录。

        按对象身份比较而非 device_id：同一设备可能已创建新桥（旧桥回收较晚），
        按 id 移除会误删新桥，导致其监听套接字无人回收。
        """
        if self._active.get(bridge.device_id) is bridge:
            del self._active[bridge.device_id]

    def open_session(self, device_id: str, now: float) -> tuple[int, int, str]:
        """创建新会话世代：世代严格递增、端口保持稳定、nonce 仅使用一次。"""
        port = self._ports.get(device_id)
        if port is None:
            if len(self._ports) >= MAX_PORTS:
                raise ApiProblemError(PORT_UNAVAILABLE, f"调试通道端口段已用尽（上限 {MAX_PORTS} 台设备）")
            port = settings.bridge_base_port + len(self._ports)
            self._ports[device_id] = port
        generation = self._generation.get(device_id, 0) + 1
        self._generation[device_id] = generation
        nonce = uuid.uuid4().hex
        self.pending[device_id] = (generation, nonce, now)
        return generation, port, nonce

    def consume_nonce(self, device_id: str, nonce: str, now: float, timeout_s: float) -> int | None:
        """校验并消费 nonce，返回其世代；无效或已过期返回 None。"""
        entry = self.pending.get(device_id)
        if entry is None or entry[1] != nonce:
            return None
        del self.pending[device_id]
        if now - entry[2] > timeout_s:
            return None
        return entry[0]

    def reset(self) -> None:
        """清空全部会话状态（测试隔离用）。

        监听套接字一并关闭：端口按设备固定分配，仅清空字典会使下一个用例创建桥时
        与残留监听端口冲突。整段使用 suppress 且不 await：该操作常在事件循环已关闭之后执行
        （pytest 反向销毁夹具），关闭已无效果，但不应使 teardown 报错。
        """
        with contextlib.suppress(Exception):
            for bridge in self._active.values():
                bridge.recycled = True
                if bridge.server is not None and bridge.server.is_serving():
                    bridge.server.close()
                bridge.server = None
        # 重建锁：用例中途失败可能留下一个被持有的锁，下一个用例会永久等它
        self.op_lock = asyncio.Lock()
        self.pending.clear()
        self._active.clear()
        self._ports.clear()
        self._generation.clear()


registry = BridgeRegistry()
