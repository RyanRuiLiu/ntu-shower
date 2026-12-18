"""后台任务登记表：任务清单、名称及配置键映射。

四个后台任务的配置规格定义在 `config/spec.py`（`*_enabled` 开关与 `*_students` 名单），
判据位于前三个任务的 `session/policies.py` 与 `power`。本表仅描述后台任务清单、
看板名称与配置键，不参与判据，是看板之外唯一的任务清单来源。

## 配置键仅在此处定义一次

`key`、`enabled_key` 与 `students_key` 中，前三个任务直接从 `session/policies.py` 的
`JOBS` 派生：判据登记表已包含这些键，重复定义会形成第二份来源，修改时容易遗漏。
`power` 不在 `JOBS` 中，且属于有意设计：其判据为设备级（判断该设备上是否仍有名单内用户），
纳入该表会引入不成立的数据结构（见 power/service.py 的模块文档）。四个任务中仅该任务在此定义配置键。

中文名称同样不重复定义：与 `config/spec.py` 的 `GROUPS` 同名同义，直接使用其标题。
`tests/test_jobs.py` 校验上述对应关系。
"""

from app.modules.config.spec import GROUPS, HOLD_ENABLED_KEY, HOLD_STUDENTS_KEY
from app.modules.session import policies

_TITLES: dict[str, str] = {group.key: group.title for group in GROUPS}

#: [power] 不在 `JOBS`（判据表）中，因此其开关键仅在此处定义。
_POWER_KEY = "power"

#: 看板行格式为 (任务键, 开关键, 名单键)；登记顺序即接口返回顺序，与配置页
#: 「后台任务」页签顺序一致。名单键取自 spec 常量（跨模块引用不使用字面量）。
JOBS: tuple[tuple[str, str, str], ...] = (
    *((spec.key, spec.enabled_key, spec.students_key) for spec in policies.JOBS),
    (_POWER_KEY, HOLD_ENABLED_KEY, HOLD_STUDENTS_KEY),
)
