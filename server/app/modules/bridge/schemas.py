"""ADB 桥接领域的 API 契约。

`BridgeStatus` 用 `total=False`：桥关闭时只有 `device_id` 与 `open`，打开时才
带端口与两个连接标志。把可选字段显式声明出来，客户端才知道要先判断 `open`。
"""

from typing_extensions import TypedDict


class BridgeOpenResult(TypedDict):
    """桥打开结果。

    `already_open` 为真时 `generation` 是既有的那次，不是新建的：客户端据此区分
    "刚给你开的"与"之前就开着"。
    """

    device_id: str
    port: int
    already_open: bool
    generation: int


class BridgeCloseResult(TypedDict):
    """桥关闭结果。"""

    device_id: str
    closed: bool


class BridgeStatus(TypedDict, total=False):
    """桥的当前状态（管理面可观测性）。

    `device_id`、`open`、`ssh_target` 恒存在；`open` 为真时其余字段才有意义。
    `device_connected` 指设备侧连入，`adb_client_connected` 指本机 adb 客户端连入。
    `expires_in_s` 是距绝对寿命到点的秒数，桥有硬上限，不会一直开着。

    `ssh_target` 放在这里而不是让客户端自己拼：网页挂在 `ntu-shower` 子域上，而 ssh
    连的是主域，前者推不出后者。本机连接命令另外还需要端口，那取自 `port`。
    """

    device_id: str
    open: bool
    ssh_target: str
    port: int
    generation: int
    device_connected: bool
    adb_client_connected: bool
    expires_in_s: int
