"""设备远程配置：全局默认值与设备级覆盖。

数据库仅保存与默认值不同的差异项，`effective` 每次实时计算"默认值 ← 全局覆盖 ← 设备覆盖"，
使默认值修改立即对全部设备生效；调用方提交完整表单也不会将未修改项固化为覆盖项。
保存完整配置会固化当时的默认值，导致新增配置键无法下发。

入参按 spec.CONFIG_SPECS 校验类型与范围；越界值会导致设备进入异常状态（例如字号
低于下限会使文字不可见），因此在此拒绝，不下发至设备。
"""

import threading
from collections.abc import Callable
from typing import NoReturn

from sqlalchemy.orm import Session

from app.modules.config import crud
from app.modules.config.schemas import ConfigSpecView, ConfigValues
from app.modules.config.spec import (
    CONFIG_SPECS,
    SPECS_BY_KEY,
    ConfigKind,
    ConfigScope,
    defaults,
)

#: 全局覆盖的写锁。`put_global_overrides` 为覆盖式写入：接收完整配置、剔除等于默认值的项、
#: 整体写回，因此"读取当前值 → 修改一项 → 写回"三步之间必须串行；否则两个改动分别读取旧值，
#: 后写入者会覆盖先写入的改动（A、B 同时登记时，名单中仅保留 B）。
#:
#: 可重入：`update_global` 在锁内还需调用 `put_global_overrides`。写侧通过线程池执行
#: （ADR-0029），锁用于保护线程间并发；锁内仅执行同步读写。
_global_lock = threading.RLock()

#: 单台设备覆盖的写锁：与全局锁同型（覆盖式写入的读改写必须串行）。写侧同样通过线程池
#: 执行，不再由事件循环线程串行处理。
_device_lock = threading.Lock()


class InvalidConfigError(ValueError):
    """配置入参无效：未知键、类型不符或超出范围。

    领域层不依赖 HTTP 语义，由路由层转换为 problem+json。
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _reject(reason: str) -> NoReturn:
    """统一以 InvalidConfigError 拒绝配置，校验分支仅表达拒绝原因。"""
    raise InvalidConfigError(reason)


def validate(values: ConfigValues) -> ConfigValues:
    """校验配置改动并返回规范化结果；无效时抛出 InvalidConfigError。

    未知键在此拒绝而非静默丢弃，避免调用方误认为提交已生效。
    """
    unknown = sorted(set(values) - set(SPECS_BY_KEY))
    if unknown:
        _reject(f"未知配置键：{unknown}")

    checked: ConfigValues = {}
    for key, value in values.items():
        spec = SPECS_BY_KEY[key]
        checked[key] = _check_value(spec.key, spec.kind, spec.minimum, spec.maximum, value)
    return checked


def _check_value(
    key: str,
    kind: ConfigKind,
    minimum: int | None,
    maximum: int | None,
    value: object,
) -> int | bool | str | dict[str, str]:
    if kind is ConfigKind.INT:
        # bool 是 int 的子类，须优先排除，否则整数键传入 true 也会通过校验。
        if isinstance(value, bool) or not isinstance(value, int):
            _reject(f"{key} 需要整数，收到 {type(value).__name__}")
        if minimum is not None and value < minimum:
            _reject(f"{key} 不得小于 {minimum}（收到 {value}）")
        if maximum is not None and value > maximum:
            _reject(f"{key} 不得大于 {maximum}（收到 {value}）")
        return value

    if kind is ConfigKind.BOOL:
        if not isinstance(value, bool):
            _reject(f"{key} 需要布尔值，收到 {type(value).__name__}")
        return value

    if not isinstance(value, dict):
        _reject(f"{key} 需要映射，收到 {type(value).__name__}")
    result: dict[str, str] = {}
    for map_key, map_value in value.items():
        if not isinstance(map_key, str) or not isinstance(map_value, str):
            _reject(f"{key} 的键与值都必须是文本")
        result[map_key] = map_value
    return result


def _as_overrides(values: ConfigValues) -> ConfigValues:
    """剔除与默认值相同的项：仅保存差异，使默认值保持可演进。"""
    current = defaults()
    return {key: value for key, value in values.items() if current[key] != value}


def _known(values: ConfigValues) -> ConfigValues:
    """移除登记表中已不存在的配置项。

    登记表是唯一事实来源：**表中不存在的键即为不存在的键**。数据库中的覆盖项可能早于登记表变更：
    删除某个键后生产环境仍保留对应覆盖项，下游按键查表（`device_effective`、`_device_scope`）
    将抛出 KeyError；两处均位于设备上线路径，表现为设备连接后立即断开。
    """
    return {key: value for key, value in values.items() if key in SPECS_BY_KEY}


def get_global_overrides(session: Session) -> tuple[int, ConfigValues]:
    """全局覆盖项（不含默认值）与修订号。"""
    revision, config = crud.get_global(session)
    return (revision, _known(config))


def save_global_overrides(session: Session, values: ConfigValues) -> tuple[ConfigValues, int, ConfigValues]:
    """覆盖式写入全局覆盖项，返回（写入前覆盖项，新修订号，写入内容）。

    写入前快照与写入在同一锁内获取，调用方据此判断设备域配置是否实际变更。
    """
    with _global_lock:
        revision, before = get_global_overrides(session)
        overrides = _as_overrides(values)
        new_revision = revision + 1
        crud.put_global(session, new_revision, overrides)
        return before, new_revision, overrides


def put_global_overrides(session: Session, values: ConfigValues) -> tuple[int, ConfigValues]:
    """覆盖式写入全局覆盖项，返回新修订号与写入内容。"""
    _before, revision, overrides = save_global_overrides(session, values)
    return revision, overrides


def update_global(session: Session, augment: Callable[[ConfigValues], ConfigValues]) -> tuple[int, ConfigValues]:
    """在锁内执行单键读改写，返回新修订号与写入内容。

    `augment` 接收的是**全局有效配置**（默认值加全局覆盖，不含设备覆盖），须返回同样完整的配置。
    **不得仅返回待修改项**：`_as_overrides` 会将输入中缺失的键视为等于默认值并剔除，
    导致管理员设置过的开关被无关改动静默清除。

    读取侧不使用 `effective(device_id)`：该函数会合并设备覆盖，而设备覆盖属于另一张表，
    混入后写入全局时会错误地将单台设备覆盖固化为全局值。

    该函数是 `*_students` 名单增删的**原子入口**：名单为覆盖式完整写回，
    "先读后写"若不在同一锁内，两个并发登记会分别写入基于旧名单的结果，后写入者覆盖先写入的改动。
    名单写入侧必须通过此入口，不得绕过锁自行组织读改写。
    """
    with _global_lock:
        return put_global_overrides(session, augment(global_effective(session)))


def _device_scoped(values: ConfigValues) -> ConfigValues:
    """移除服务端配置键：设备覆盖不包含服务端键。

    服务端键在服务器上运行且不按设备区分，写入侧（`config/routes.py` 的
    `_validated_device_overrides`）已拒绝此类键。读取侧再次过滤，使 `effective(device)`
    与 `global_effective()` 对同一服务端键在构造上返回相同值：后台任务依据前者判定，
    接口依据后者报告状态；两者不一致时表现为"开关显示开启但未生效"，且数据库中无可见异常。
    """
    return {key: value for key, value in values.items() if SPECS_BY_KEY[key].scope is not ConfigScope.SERVER}


def get_device_overrides(session: Session, device_id: str) -> tuple[int, ConfigValues] | None:
    row = crud.get_device(session, device_id)
    return (row[0], _device_scoped(_known(row[1]))) if row else None


def put_device_overrides(session: Session, device_id: str, values: ConfigValues) -> tuple[int, ConfigValues]:
    """覆盖式写入设备覆盖项，返回新修订号与写入内容。"""
    with _device_lock:
        existing = get_device_overrides(session, device_id)
        overrides = _as_overrides(values)
        new_revision = (existing[0] if existing else 0) + 1
        crud.put_device(session, device_id, new_revision, overrides)
        return new_revision, overrides


def global_effective(session: Session) -> ConfigValues:
    """全局有效配置：默认值加全局覆盖，不含任何设备覆盖。"""
    merged = defaults()
    _, global_overrides = get_global_overrides(session)
    merged.update(global_overrides)
    return merged


def effective(session: Session, device_id: str) -> ConfigValues:
    """合并后的有效配置：默认值 ← 全局覆盖 ← 设备覆盖；每次实时计算，见模块文档。"""
    merged = global_effective(session)
    device_overrides = get_device_overrides(session, device_id)
    if device_overrides is not None:
        merged.update(device_overrides[1])
    return merged


def device_effective(session: Session, device_id: str) -> ConfigValues:
    """下发给设备的配置：仅包含设备侧消费的键，服务端键不进入设备解析路径。"""
    full = effective(session, device_id)
    return {key: value for key, value in full.items() if SPECS_BY_KEY[key].scope is ConfigScope.DEVICE}


def describe() -> list[ConfigSpecView]:
    """配置登记表的外部描述，供 GET /api/v1/config/spec（客户端据此渲染控件）。"""
    current = defaults()
    return [
        {
            "key": spec.key,
            "kind": spec.kind,
            "scope": spec.scope,
            # 取 defaults() 的副本而非 spec.default 本身：TEXT_MAP 的默认值为可变对象，
            # 同一对象外泄后被就地修改会污染登记表（defaults 的注释说明了同一约束）。
            "default": current[spec.key],
            "title": spec.title,
            "description": spec.description,
            "minimum": spec.minimum,
            "maximum": spec.maximum,
            "unit": spec.unit,
            "group": spec.group,
        }
        for spec in CONFIG_SPECS
    ]
