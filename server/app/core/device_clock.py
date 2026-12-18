"""设备时钟偏差维护：将设备上报的墙上时刻平移至服务端时间轴。

## 用途

帧中的 `open_time` 与 `in_time` 是判断会话起始时刻的唯一线索。设备时钟的绝对值不可信：
设备无 NTP，每日自然漂移约 8.5 秒，且可能被人工回拨一小时（导致自动释放延后）。

但**偏差本身稳定**。单次会话不超过 20 分钟（设备达到 `maxbatchtime` 即强制释放），
20 分钟内的漂移约为 0.03 秒；常规跳变仅发生在 23:5x（此时设备已释放全部喷头），
正常会话不会跨越该时刻。减去偏差后即可还原相对关系，因此设备时钟是否准确不影响结果：
推算使用"设备时钟读数加偏差"，两个量来自同一时钟，偏移量在加减中抵消。

**例外情况为 hold**：延长服务有意拨钟跨越 23:53/23:58（docs/adr/0025-single-arming-hold.md）。
偏差描述旧钟面，写钟会改变钟面本身，旧偏差从写入时刻起对应的钟面已不存在，因此引入
**偏差纪元**：每次写钟开启新纪元，写钟方必须调用 [forget] 作废旧偏差，下一帧到达时重新测得新值；
写钟后 30 秒内的对账动作若仍按旧轴换算，会将截止时间设置到错误的表盘时刻
（2026-11-21 事故：拨钟后 33 秒的续写将截止时间设置到次日）。跨跳会话由 doors 的自洽检验
回退至观测口径。

## 偏差来源

两条通路均采集"设备墙钟当前读数"与"服务端当前时刻"之差：

- **帧载荷中的 `device_clock`**（与 `captured_at` 取自同一瞬间）：主要来源。两个读数
  仅相隔一个调用栈，精度为毫秒级。
- **`link.pong` 的 `device_time`**：两个读数相隔一个网络往返，精度为秒级。用于在
  设备空闲（不上报业务帧）时维持已稳定的偏差。

偏差来源仅此一处；架构文档仅说明其在两条时间轴中的位置，不重复描述该部分。

## 持久化原因

从设备上线到首次 pong 之间存在短暂窗口。若仅在内存中保存，服务重启后偏差归零，等同于
该时间段不执行平移；而"刚接管且原会话仍占用"最常发生在该窗口内。

状态保存在进程内存中，按入口更新、按设备读取。时间字符串解析与格式化统一经 core.clock。
"""

from app.core.clock import parse_rfc3339, shift_rfc3339

#: EMA 平滑系数。偏差变化缓慢，取较小值以消除单次往返抖动。
EMA_ALPHA = 0.3

#: 设备到偏差（秒）的映射。**符号定义为"服务端时刻减设备时刻"**：设备时钟较慢时为正，
#: 平移只需一次加法（见 [to_server]）。使用相反符号会使每个调用点多一次减法，增加出错概率。
_skew: dict[str, float] = {}


def load(device_id: str, skew_s: float) -> None:
    """将持久化偏差载入内存，消除上线至首次 pong 之间的零偏差窗口。"""
    _skew[device_id] = skew_s


def update(device_id: str, device_time: object, received_at: object, jump_threshold_s: float) -> float:
    """使用设备上报的墙上时刻更新偏差并返回更新后的值。

    `received_at` 由调用方在收到该帧的入口获取后传入，**不在此处另行获取**，否则会
    延后一个函数调用的时间，而本函数的精度单位为秒。

    单次观测与当前值之差超过 `jump_threshold_s` 时**直接采用新值**：设备重启或手动
    修改时钟会产生数十分钟级跳变，继续平滑会使后续映射基于错误偏差计算。

    解析失败（字段缺失或格式无效）时保持原值：单次无效观测不得污染已稳定的偏差。
    """
    observed_moment = parse_rfc3339(device_time)
    arrived = parse_rfc3339(received_at)
    if observed_moment is None or arrived is None:
        return get(device_id)

    # 服务端时刻减设备时刻（符号约定见 _skew）
    observed = arrived.timestamp() - observed_moment.timestamp()
    previous = _skew.get(device_id)
    if previous is None or abs(observed - previous) > jump_threshold_s:
        _skew[device_id] = observed
    else:
        _skew[device_id] = previous + EMA_ALPHA * (observed - previous)
    return _skew[device_id]


def get(device_id: str) -> float:
    """当前偏差；没有记录时为 0。"""
    return _skew.get(device_id, 0.0)


def forget(device_id: str) -> None:
    """作废一台设备的偏差记录（写钟方在写准成功后调用），开启新的偏差纪元。

    偏差表示"服务端时刻减设备钟面"，写钟会改变设备钟面本身。若不清除，写钟后 30 秒内的
    对账动作会按旧轴换算出错误的表盘时刻（2026-11-21 事故：拨钟后 33 秒的续写将截止时间
    设置到次日）。下一帧到达时 [update] 会重新计算新偏差。
    """
    _skew.pop(device_id, None)


def has(device_id: str) -> bool:
    """该设备是否存在偏差记录。

    与 [get] 的差别仅在"是否存在记录"：`get` 返回 0.0 时，无法区分"从未测得"与
    "偏差恰好为零"。需依据偏差推算设备钟的调用方必须先调用该方法——将 0 作为偏差使用，
    等价于假定设备钟与本系统对齐，而该假定正是没有 NTP 的设备不可依赖之处。
    """
    return device_id in _skew


def to_server(device_time: object, device_id: str) -> str | None:
    """把设备钟上的一个时刻平移到服务端时间轴。

    该设备尚无偏差记录时返回 None——调用方据此退回观测时刻。**两种来源的可信度
    不同**：平移过来的是事实起点，退回的是观测下界，数据里要分得清（见 doors 的
    assigned_source）。
    """
    if device_id not in _skew:
        return None
    return shift_rfc3339(device_time, _skew[device_id])


def clear() -> None:
    """清空内存中的偏差（测试隔离用）。"""
    _skew.clear()
