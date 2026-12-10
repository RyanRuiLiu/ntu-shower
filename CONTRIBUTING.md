# 贡献指南

本文件规定开发环境、质量门、提交、审阅与发布准备。本文件只写步骤与命令。

## 适用读者

- 修改服务端、设备端、网页端、协议或部署资产的开发者。
- 执行代码审阅的审阅者。
- 准备发布与部署的运维责任人。

## 环境

| 工具 | 要求 |
|---|---|
| Python | 生产运行时 3.15.3；CI 使用 3.15 |
| Node | 26.13.1 LTS（随附 npm 11.20.0）；网页端构建与质量门使用该版本 |
| JDK | 25；`android/app/build.gradle.kts` 的编译目标为 Java 22 |
| Android SDK | 与 `android/app/build.gradle.kts` 的编译版本一致 |
| Go | 1.27；本地质量门用 `go install` 安装固定版本的 oasdiff |
| Git | 支持 `core.autocrlf` 与 `.gitattributes` 的版本 |
| ffmpeg | 语音素材上传与转码需要 `ffmpeg` 与 `ffprobe`，并带 `libmp3lame` |

密钥、令牌、签名口令与生产配置不得写入仓库、脚本参数或文档。签名材料由密钥保管方提供。

## Git 设置

克隆后执行一次：

```bash
git config core.autocrlf input
git config pull.ff only
git config fetch.prune true
```

- 提交钩子由服务端虚拟环境中的 `pre-commit install` 安装，见「服务端开发」；不要再用 `core.hooksPath` 指向自定义目录。
- `core.autocrlf input` 让工作区与索引都使用 LF，换行规则仍以 `.gitattributes` 为准。
- `pull.ff only` 禁止拉取时生成合并提交，历史保持线性。
- `fetch.prune true` 在拉取时清理远端已删除的分支。

合并请求由 CI 用 commitlint 对基线之后的每个提交与 PR 标题运行同一套规则；本地钩子可被 `--no-verify` 绕过，CI 不会。

## 服务端开发

```bash
cd server
python -m venv .venv
.venv/Scripts/pip install -r requirements-dev.txt
.venv/Scripts/pre-commit install
cp .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(32))"   # 填入 .env 的 SESSION_SECRET
.venv/Scripts/alembic upgrade head
npm --prefix web ci
npm --prefix web run build
.venv/Scripts/uvicorn app.main:create_app --factory --reload --port 8000
```

只调 API、不做界面时用 `app.main:create_api_app`（不挂载 `web/dist`）：

```bash
.venv/Scripts/uvicorn app.main:create_api_app --factory --reload --port 8000
```

`server/.env` 只保存本地配置；生产 `.env` 由 Compose 的 `env_file` 注入，不进入仓库。`SESSION_SECRET` 留空即拒绝启动；前端未构建时完整界面组合同样拒绝启动（装配期校验，不静默退化）。本地开发库可以删除重建（`alembic upgrade head` 建 schema，应用启动不做建表——跳过这一步启动即崩）；生产库不得删除重建，数据变更按 `docs/runbook.md` 的「表结构变更的落地」执行。

新增配置键的准入门槛：**只有「运维会在运行时改它」的键才进登记表**——答案为否的值一律钉成消费模块的常量（旋钮即负债：每个键都要测试、文档与界面三端的持续成本）。部署期才确定的事实（域名、镜像仓库、SSH 目标）走部署侧配置，不进配置面。

## 设备端开发

```bash
cd android
cp gradle.properties.example gradle.properties
./gradlew :app:assembleDebug
```

`gradle.properties` 含签名配置，已被 Git 忽略。发布构建使用：

```bash
./gradlew :app:assembleRelease
```

设备端最低 API 版本与目标 API 版本固定在 `android/app/build.gradle.kts`；不得为通过编译而提高 `minSdk`。

## 网页端开发

网页端是 `server/web/` 下的 Vue 3 + Vite + TypeScript 单页，构建产物（`dist/`）由服务端托管在根路径。首次或依赖变更后先 `npm ci`；本地开发用 `npm run dev`（Vite dev server，`/api` 等前缀代理到服务端，可用 `WEB_PROXY_TARGET` 指向本机后端）。要由服务端托管完整界面时先 `npm run build` 生成 `dist/`（服务端 `create_app` 默认挂载它）。接口类型唯一来源是 `src/api/schema.d.ts`，由 `protocol/openapi.json` 经 `npm run openapi` 生成——服务端接口变了，先 `python -m tools.export_openapi` 再 `npm run openapi`；视图不直接出网，网络访问只经 `src/api/index.ts`。

- 组件用 `<script setup>`；共享状态进 Pinia store；组件卸载时解除订阅与定时器；异步失败必须落到界面上。
- 交互必须可键盘完成、焦点可见；颜色不是唯一信息载体；尊重减少动态效果的系统设置。
- CSS 使用设计令牌（`src/styles/tokens.css`）、小写 kebab-case 类名；不得用 ID 作样式选择器、不得用 `!important`。
- 图片必须有替代文本；颜色对比度与目标尺寸满足 WCAG 2.2 AA。

## 质量门

本地唯一入口是 `scripts/check.sh`，与 `.github/workflows/ci.yml` 逐条对应：

```bash
sh scripts/check.sh
```

它依次执行：ruff format --check、ruff check、mypy --strict、lint-imports、semgrep（p/python + p/security-audit）、
semgrep 项目规则（`.semgrep.yml`）、pytest + 覆盖率、oasdiff（与基线分支对比 OpenAPI 破坏性变更）、
网页端 `npm run verify`（eslint、stylelint、vitest + 覆盖率、构建、OpenAPI 对账）、markdownlint。提交前由 pre-commit 自动执行同一脚本（`.pre-commit-config.yaml` 的 `project-checks`）。

设备端单独执行：

```bash
cd android
./gradlew detekt :app:lintDebug :app:testDebugUnitTest :app:jacocoUnitTestCoverageVerification
./gradlew assembleDebug
```

### 质量门的解释

- 格式、lint、类型、覆盖率门槛由工具配置定义；本文件不复制阈值。
- 单条测试有 5 秒超时；超过 5 秒的用例在等待一个不会到达的事件。
- 覆盖率与测试数量由 CI 输出；文档不写死。
- Markdown 格式（标题、链接、代码围栏、表格）由 markdownlint 执行，配置见 `.markdownlint-cli2.jsonc`。
- 任何命令超过 10 秒，先判断是否在等待网络、设备或未结束的事件，不得用增加等待时间掩盖。

测试入口：服务端 `server/tests/`（pytest），设备端 `android/app/src/test/`（JUnit）。每个用例自建数据并清理，不依赖其他用例的残留状态；不得用 `sleep` 等待，异步等待使用事件或受控时钟。

## 分支与提交

`main` 始终可发布。除纯文档改动外，变更通过短生命周期分支与合并请求进入 `main`：

```text
<类型>/<kebab-case-slug>
```

提交信息采用 Conventional Commits 1.0.0：

| 项 | 规则 |
|---|---|
| 类型 | `feat`、`fix`、`docs`、`refactor`、`test`、`build`、`ci`、`chore`、`perf`、`style`、`revert` |
| 范围 | 可选的领域名，写在括号内，例如 `server`、`web`、`android`、`protocol`、`deploy`、`docs` |
| 摘要 | 中文，祈使式，说明“做了什么”；长度与标点由 commitlint 的 config-conventional 校验 |
| 正文 | 说明“为什么”和“影响”，不逐行复述代码 |
| 页脚 | `BREAKING CHANGE:`、`Refs:`、`Reviewed-by:` 等；破坏性变更按 Conventional Commits 使用 `!` 或 `BREAKING CHANGE:` 页脚 |
| 禁止 | 表情符号、无意义摘要、混合多个逻辑变更、提交生成物而不提交源 |

摘要说明做了什么，正文说明为什么与影响；提交信息由 `commitlint.config.mjs`（extends `@commitlint/config-conventional`）校验。

合并请求必须包含：

- 变更与原因。
- 验证方式与结果。
- 风险级别与影响面。
- 回滚点或还原方案。
- 文档与变更记录更新。

提交前执行自审；合并前完成逐行审阅。审阅范围、严重级别与放行规则见本文的「审阅」。作者不得把未解决的 S1 或 S2 标记为已解决。

## 审阅

### 目标

审阅的目标是找出事实错误、规则冲突、遗漏、歧义、安全隐患与风格不一致。审阅不是确认作者已经做过的事，也不是只读变更摘要。

### 准备

1. 取得变更的完整文件清单；按代码、文档、配置、协议、生成物、二进制分类。
2. 标记生成物与二进制：生成物只读头部与差异；二进制只核对来源、校验和与许可证。
3. 建立事实台账：事实、所有者、副本、检查方式。台账是过程产物，不入库。
4. 确认变更级别、验收条件、质量门结果与回滚点。
5. 确认审阅范围：只改文档或内部实现时可只读变更文件与直接上下文；改接口、数据、安全控制、设备控制或部署流程时必须读完整文件与相关所有者。
6. 项目级审阅必须覆盖全部受版本控制的文本文件；规范文档与源码逐行读完；生成物只读头部与差异；二进制只核对来源、校验和与许可证。不得抽样。

### 逐行审阅

1. 从第一行读到最后一行，不跳读，不以搜索结果代替全文。
2. 每行检查：正确、必要、属于当前所有者、无歧义、与上下文一致、可执行。
3. 每段检查：主题单一、结论在前、条件完整、没有复制他人内容。
4. 每个代码块检查：语法、语言标记、可执行性、占位符、敏感信息。
5. 每个数字检查：来源、单位、格式、时间范围、是否写死。
6. 每个链接检查：目标存在、锚点存在、文字可读。
7. 每个术语检查：正名、拼写、首次出现解释、没有别名。
8. 每个规范句检查：规范词正确、条件完整、可验证、没有模糊限定。
9. 每个例外检查：理由、范围、补偿措施、期限。
10. 每个删除检查：没有遗留引用、没有丢失仍然有效的事实。

### 跨文件审阅

1. 对事实台账中的每个事实，检查所有副本：谁是所有者、副本是否含值、是否一致。
2. 对每个所有者，检查是否有其他文件复制其表、清单、命令或字段全集。
3. 对每个契约，检查 Schema、服务端、设备端、网页端、生成物与测试是否一致。
4. 对每个配置键，检查登记表、校验、客户端渲染与文档是否一致。
5. 对每个错误码与动作名，检查登记表、实现、测试与文档是否一致。
6. 对每个版本号与覆盖率，检查是否被写死。
7. 对每个文档，检查入链、出链、标题、类型与所有者。
8. 对每个角色，检查职责矩阵是否覆盖活动。

### 读者路径

1. 以新读者身份从 `README.md` 开始，按快速开始执行。
2. 以开发者身份从 `CONTRIBUTING.md` 开始，完成环境准备、修改、测试与提交。
3. 以运维责任人身份从 `docs/runbook.md` 开始，完成部署、验证与回滚。
4. 以消费方身份从 `protocol/schema/` 与 `/openapi.json` 开始，完成接口对接。
5. 记录每个卡点：缺失步骤、错误命令、失效链接、无法理解的术语。

### 修复与复验

1. 每个发现必须有位置、规则、影响与修正方案。
2. 修复后重新阅读修改行与直接上下文；不得只看差异摘要。
3. 修复后运行相关质量门；失败必须继续修复。
4. 同一类问题在全仓排查；不得只修指出的那一处。
5. 修复不得引入新的重复、例外或未验证内容。

### 严重级别

| 级别 | 定义 | 示例 | 放行 |
|---|---|---|---|
| S1 | 会造成数据丢失、安全事件、服务不可用、设备失控或契约破坏 | 错误的生产命令、缺失授权、删除原始数据 | 不得放行 |
| S2 | 关键功能错误、无法回滚的部署、规范冲突、事实错误、缺失所有者、失效链接、无法验证的要求、关键路径缺少测试 | 两份文档给出不同字段含义、版本号写死 | 发布前必须修复 |
| S3 | 歧义、风格不一致、缺少示例、文案不清、次要功能错误、可绕过的界面问题 | 术语不统一、段落过长 | 当前变更修复或排期 |
| S4 | 文字、样式、体验问题或个人偏好，未被标准覆盖 | 同义但等价的命名 | 不阻塞 |

本表同时用于缺陷与审阅发现的严重级别。处置：S1 停止发布，修复后重新验证；S2 发布前必须修复；S3 当前或下一迭代修复；S4 排期。

### 放行

1. 合并前不得有 S1 与 S2。
2. 发布前不得有 S1 与 S2；S3 必须有责任人与期限。
3. 审阅者必须明确写出放行结论；不得以沉默表示同意。
4. 作者不得自行把未解决的 S1 或 S2 标记为已解决。

### 记录

1. 审阅记录写入合并请求：范围、发现、级别、处置、复验结果。
2. 审计型审阅报告必须记录：提交标识、范围、方法、发现、级别、处置、放行结论。
3. 审阅记录不写入仓库，除非项目负责人要求归档。
4. 审阅记录必须能回答：读了哪些文件、发现了什么、如何验证、谁放行。

### 禁止的审阅方式

1. 只搜索关键词，不读全文。
2. 只读差异，不读上下文与所有者文档。
3. 只检查格式，不检查事实与规则。
4. 用“看起来没问题”代替逐项检查。
5. 把机器门禁通过当作审阅通过。
6. 把作者的自述当作证据。
7. 对高风险变更（接口、数据、安全控制、设备控制、部署流程）抽样审阅。

## 例外

偏离规则必须有例外；例外记录在变更单或 ADR 中，不写入规则文档。

- 例外必须包含：条款、范围、理由、影响、补偿措施、期限、责任人。
- 例外到期必须复核；未续期的例外视为缺陷。
- 不得建立永久例外清单；不得用批量豁免代替修复。

## 发布准备

发布准备在本地完成，生产部署由 `docs/runbook.md` 规定的步骤执行。

1. 更新版本号；三处版本号的一致性由测试强制。
2. 更新 `CHANGELOG.md`；破坏性变更单列并给出升级步骤。
3. 运行全量质量门。
4. 构建发布物并校验校验和与签名。
5. 按 `docs/runbook.md` 执行部署、部署后验证与回滚准备。
6. 创建带注释的 `v<版本>` 标签并推送；用 `CHANGELOG.md` 对应章节创建 GitHub Release。

发布准备步骤属于本文件；生产部署与回滚步骤属于 `docs/runbook.md`。两者不得互相复制命令。

## 文档

修改行为、接口、配置、数据或运维步骤时，同一变更内更新对应所有者文档：

| 变更 | 更新位置 |
|---|---|
| 项目入口与导航 | `README.md` |
| 开发流程与质量门命令 | `CONTRIBUTING.md` |
| 系统结构与时间轴定义 | `docs/architecture.md` |
| 状态派生规则与取数口径 | `docs/reference.md` |
| 部署、回滚、备份与故障处置 | `docs/runbook.md` |
| 资产、威胁模型与安全控制 | `docs/security.md` |
| 决策理由与后果 | `docs/adr/` |
| 发布历史 | `CHANGELOG.md` |

文档中的命令必须能执行；代码块必须有语言标记；示例必须标注示例；Markdown 格式由 markdownlint 检查。

## 问题与故障

开发环境问题先查看 `server/.env`、依赖版本与数据库路径。生产故障按 `docs/runbook.md` 处置；生产机只读，不在生产机上进行测试、演练、重算或临时脚本。
