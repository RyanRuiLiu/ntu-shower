# AGENTS.md

AI 协作者的唯一入口。人类协作者从 [README.md](README.md) 开始。

## 项目

寄生在浴室中控设备上的控制系统：设备端读浴室 App 的 `t_doorlist` 一张表、用无障碍服务操作它的界面，
服务端汇聚多台设备，提供 HTTP API、WebSocket 推送与网页管理台。版本号的唯一来源是
`server/app/core/version.py`。

## 开工

1. 读本文件。
2. 执行 `sh scripts/check.sh`，确认基线检查全部通过后再开始修改。
3. 按任务查下方「文档索引」，不要通读全部文档。

## 规则分两类

### 一、机器执行的（不依赖人工自觉）

| 约束 | 执行者 | 定义处 |
|---|---|---|
| 代码风格、命名、导入排序、异常与日志规范 | `ruff check` | `server/pyproject.toml` |
| 类型完整性 | `mypy --strict` | `server/pyproject.toml` |
| 模块边界：模型层不依赖业务模块；持久化层不依赖各模块的 API 契约 | `lint-imports` | `server/pyproject.toml` |
| 安全：注入、路径穿越、密钥泄漏、盲捕获 | `semgrep`（p/python、p/security-audit、p/javascript、p/typescript、p/kotlin） | `.semgrep.yml`、`scripts/check.sh`、`.github/workflows/ci.yml` |
| 代码与配置不得引用已删除的文档或文档章节号 | `semgrep` | `.semgrep.yml` |
| 行为、契约、时间轴、状态派生 | `pytest`，当前覆盖率 96%（重构后 80%） | `server/pyproject.toml` |
| 后台动作意图持久化、时钟驱动收敛、动作幂等、装配契约缺失拒绝启动（不变量 10–13） | `pytest`（对账轮、启动校验与竞态回归用例） | `server/tests/test_scheduler.py`、`docs/architecture.md` 不变量节 |
| 三端契约一致：动作名、状态、配置键、原因码、版本形状 | `test_contract_sync.py` 逐字节比对生成物 | `server/tools/sync_contracts.py` |
| 提交信息格式 | commitlint（`@commitlint/config-conventional`）；本地 commit-msg，Dependabot PR 由 CI 重新执行 | `commitlint.config.mjs` |
| 依赖锁定与版本一致性 | `uv lock --check` | `server/pyproject.toml`、`server/uv.lock` |
| 依赖漏洞 | `uv run pip-audit` | `.github/workflows/ci.yml` |
| 依赖变更审查（Dependabot PR） | `dependency-review` | `.github/workflows/ci.yml` |
| 网页端生产依赖漏洞 | `npm audit --omit=dev --audit-level=high` | `server/web/package.json`、`.github/workflows/ci.yml` |
| 已入库的秘密 | `gitleaks`（全历史） | `.github/workflows/ci.yml` |
| 文档格式与同文档锚点 | `markdownlint` | `.markdownlint-cli2.jsonc` |
| 文档相对链接 | `lychee`（`--offline`） | `.github/workflows/ci.yml` |
| CI 工作流语法与表达式 | `actionlint` | `.github/workflows/ci.yml` |
| 网页端类型完整性与构建 | `vue-tsc` + `vite build` | `server/web`（`npm run build`） |
| 网页端风格与漏导入 | `eslint` | `server/web/eslint.config.mjs` |
| 网页端格式 | `prettier`（`npm run format:check`） | `server/web/.prettierrc.json`、`server/web/package.json` |
| 本地提交快检 | `pre-commit`（ruff/mypy/prettier/eslint/detekt/gitleaks） | `.pre-commit-config.yaml` |
| 网页端 CSS 令牌纪律 | `stylelint` | `server/web/stylelint.config.ts` |
| 网页端测试与覆盖率 | `vitest`（`npm run test:coverage`） | `server/web/src/**/*.test.ts`、`server/web/vite.config.ts` |
| 设备端风格、单测与覆盖率 | detekt / lint / JaCoCo；当前 98%（重构后 70%） | `android/app/build.gradle.kts`、`android/detekt.yml` |

**新增约束须同时新增对应检查。** 仅写入文档的约束不会被自动执行。
同一事实仅定义一次，其余位置引用；可通过代码、`/openapi.json` 或 `protocol/schema/` 获取的事实，不重复写入文档。

### 二、靠审阅判断的（只有四条，工具测不出来）

1. **依据**：改动要能指向标准编号、RFC、官方文档或 ADR；指不出，就在提交信息里标为「项目约定」。
2. **不兜底**：不编写降级路径、兼容层与「以后再删除」的临时代码；确需过渡的，写明移除条件并在当期移除。
3. **单一职责**：每个提交只处理一类变更；附带发现的问题应单独提交，不混入当前变更。
4. **不确定就停**：见下方「停止条件」。

## 质量门规范

目标、默认配置与迁移顺序见 [ADR-0028](docs/adr/0028-quality-gates.md)。执行时必须遵守：

- 应用仓库只保留应用级检查；TLS、部署、回滚、备份、密钥、主机安全、日志归 infra。
- 人工变更直接推送至 `main`；Dependabot 通过 PR 提交；CI 监听 `push: main` 与 `pull_request`；部署仅在 `main` 推送时
  触发。CI 包含 4 个 job：server、web、android、security-docs。
- 迁移期间现有门禁继续按当前配置执行；尚未实现的检查不得写入「机器执行」表。
- Python 依赖由 uv 管理：`[project]` 是运行时，`[dependency-groups].dev` 是开发工具，`uv.lock` 是唯一
  锁文件；不再新增 `requirements*.txt`。Dependabot 每周为服务端、网页端、设备端、GitHub Actions
  与基镜像创建 PR；patch/minor 与 docker digest-only 自动合并，major 与预发布由人工审阅。
  需要立即升级时用 `uv lock --upgrade [--package <name>]` + `uv sync`。共用规则见
  [共享仓 README](https://github.com/RyanRuiLiu/.github/blob/main/README.md#依赖更新与发布策略)。
- 覆盖率在重构完成后切到服务端 80%、Web/Android 70%；重构期间保留当前门槛。
- 本地 pre-commit 按变更文件所属端执行：Python 执行 ruff/mypy，Web 执行 prettier/eslint，Kotlin 执行 detekt，
  任何变更均执行 gitleaks；不执行测试、SAST、构建。全量检查由 `scripts/check.sh` 与 CI 执行。
- 明确不引入变异测试、E2E、SBOM、SLSA、Scorecard、Trivy、DAST。

## 分支与提交

- `main` 始终保持可发布状态。人工变更直接推送至 `main`；Dependabot 通过 PR 提交，并在 required checks 全部通过后自动合并。
- 需要审阅或并行实验时可用短生命周期分支 `<类型>/<kebab-case-slug>`，但不作为必经路径。
- 提交信息采用 Conventional Commits 1.0.0：

| 项 | 规则 |
|---|---|
| 类型 | `feat`、`fix`、`docs`、`refactor`、`test`、`build`、`ci`、`chore`、`perf`、`style`、`revert` |
| 范围 | 可选的领域名，写在括号内，例如 `server`、`web`、`android`、`protocol`、`deploy`、`docs` |
| 摘要 | 中文，祈使式，说明“做了什么”；长度与标点由 commitlint 的 config-conventional 校验 |
| 正文 | 说明“为什么”和“影响”，不逐行复述代码 |
| 页脚 | `BREAKING CHANGE:`、`Refs:`、`Reviewed-by:` 等；破坏性变更按 Conventional Commits 使用 `!` 或 `BREAKING CHANGE:` 页脚 |
| 禁止 | 表情符号、无意义摘要、混合多个逻辑变更、提交生成物而不提交源 |

摘要说明做了什么，正文说明为什么与影响；提交信息由 `commitlint.config.mjs`（extends
`@commitlint/config-conventional`）校验。需要人工审阅的 PR 必须包含：变更与原因、验证方式与结果、
风险级别与影响面、回滚点或还原方案、文档与变更记录更新；Dependabot PR 按官方元数据，不套用本表。

## 审阅

- 审阅的目标是找出事实错误、规则冲突、遗漏、歧义、安全隐患与风格不一致；机器门禁通过不等于审阅通过。
- 只改文档或内部实现时，至少读变更文件与直接上下文；改接口、数据、安全控制、设备控制或部署流程时，
  必须完整阅读文件及所有相关部分，不得抽样。
- 推送前与发布前不得有 S1（数据丢失、安全事件、服务不可用、设备失控、契约破坏）与
  S2（关键功能错误、不可回滚部署、规范冲突、事实错误、失效链接、关键路径缺测试）；
  S3（歧义、风格不一致、缺少示例、文案不清）当前变更或下一迭代修复，S4（文字、样式、体验问题）排期。
- 每个发现必须有位置、规则、影响与修正方案；修复后重新阅读修改行与直接上下文，执行相关质量检查，
  并在全仓排查同类问题。
- 禁止仅搜索关键词、仅阅读差异、仅检查格式、以主观判断代替逐项检查或将作者自述作为证据。
- 需要 PR 的变更，审阅记录写入 PR；直接推送时记录在提交信息或变更单。记录范围、发现、级别、处置、
  复验结果与放行结论；不得以沉默表示同意。
- 作者不得把未解决的 S1 或 S2 标记为已解决。

## 例外

偏离规则必须有例外，记录在变更单或 ADR 中，包含：条款、范围、理由、影响、补偿措施、期限、责任人。
例外到期必须复核；未续期的例外视为缺陷；不得建立永久例外清单，不得用批量豁免代替修复。

## 开发约定

- **服务端**：导入绝对化；类型注解完整；异常与日志按 ruff、mypy 规则；不写降级路径与兼容层。
- **网页端**：组件用 `<script setup>`；共享状态进 Pinia store；组件卸载时解除订阅与定时器；
  异步失败必须落到界面上；交互必须可键盘完成、焦点可见；颜色不是唯一信息载体；尊重减少动态效果的系统设置。
  CSS 使用设计令牌（`src/styles/tokens.css`）、小写 kebab-case 类名；不得用 ID 作样式选择器、不得用
  `!important`。图片必须有替代文本；颜色对比度与目标尺寸满足 WCAG 2.2 AA。
- **设备端**：最低与目标 API 固定在 `android/app/build.gradle.kts`（API 19）；不得为通过编译而提高
  `minSdk`；依赖版本按 `android/app/build.gradle.kts` 的冻结线。
- **测试**：服务端 `server/tests/`（pytest），设备端 `android/app/src/test/`（JUnit）。每个用例自建数据并清理，
  不依赖其他用例的残留状态；不得用 `sleep` 等待，异步等待使用事件或受控时钟；单条测试 5 秒超时。

## 文档索引

| 主题 | 所有者 |
|---|---|
| 项目定位、快速开始、开发环境、质量门、目录导览 | [README.md](README.md) |
| 系统边界、组件、数据流、部署拓扑、时间轴、状态派生、不变量、安全设计 | [docs/architecture.md](docs/architecture.md) |
| 部署、回滚、备份、故障处置、部署资产 | [docs/runbook.md](docs/runbook.md) |
| 设备断电与 MCU 布防的现场依据 | [docs/device-poweroff.md](docs/device-poweroff.md) |
| 水控板直控的现场依据 | [docs/water-board.md](docs/water-board.md) |
| 决策背景、备选方案、后果 | [docs/adr/](docs/adr/) |
| 发布历史与用户可见变更 | [CHANGELOG.md](CHANGELOG.md) |

## 代码入口

| 任务 | 入口 |
|---|---|
| 动作名、执行通道、动作边界 | `server/app/core/actions.py` |
| Casdoor 认证、调用方身份与权限字典（scope 唯一出处） | `server/app/modules/auth/` |
| 会话续期、预约续期、自动结算 | `server/app/modules/session/` |
| 延长服务时间、MCU 布防、hold、校时 | `server/app/modules/power/` |
| 免费名单 | `server/app/modules/freelist/` |
| HTTP 问题类型与命令失败原因 | `server/app/core/problems.py`、`server/app/core/reason_codes.py` |
| 配置键的类型、范围与归属 | `server/app/modules/config/spec.py` |
| 协议消息结构 | `protocol/schema/*.json` |
| 数据库命名与时间格式 | `server/app/db/base.py` |

## 停止条件

遇到以下情况必须停止并向人类确认，不得自行继续：

- 需要写生产数据库、删除生产数据、修改生产配置或执行生产命令。
- 需要读取、复制或写入密钥、令牌、签名材料与真实个人信息。
- 需要推送、发布、部署或回滚生产环境。
- 需要绕过质量门、关闭检查、跳过审阅或隐藏失败。
- 需求与文档、已有契约或现有测试冲突。
- 无法核对标准、版本、协议、外部事实或测试结果。
- 需要删除受版本控制的文件、历史数据、证据记录或发布物。
- 需要修改权限、CI/CD 配置、密钥保管方式或生产访问控制。

## 生产边界

- 生产机由 `infra` 仓库的部署脚本管理，服务为 `/opt/ntu-shower` 的 Docker Compose 项目。
- 生产机只读。允许的动作只有：读查询、看日志（`docker logs`）、`docker ps`，以及 runbook 写明的
  运维动作与经明确授权的数据修正。
- 不在生产机上运行测试、演练、重算或临时脚本。需要验证时把数据副本取回本地。
- `deploy/` 与顶层 `compose.yaml` 是应用部署资产；当前服务器由 `infra` 按发布 SHA 检出并部署，不得在服务器上直接改配置。
