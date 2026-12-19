# ntu-shower

[![CI](https://github.com/RyanRuiLiu/ntu-shower/actions/workflows/ci.yml/badge.svg)](https://github.com/RyanRuiLiu/ntu-shower/actions/workflows/ci.yml)

无人值守的校园浴室自动化控制系统：设备端寄生在浴室中控上，用无障碍服务代替人工操作浴室 App；服务端集中管理多台设备，提供 HTTP API、WebSocket 推送和网页管理台。

## 背景

浴室 App 只能现场操作：开阀要人站在机器前点界面，断电时间一到全体强制释放。设备没有 NTP，时钟漂移和人为拨动都无法自愈。

本系统不改浴室 App 的代码，通过无障碍服务驱动其完成全部操作；缺失的能力（计时、自动化、集中管理）由服务端补充。设备端内置布防与自愈：服务端不可用时按最后一次配置断电，浴室 App 无响应时自动重启，掉电恢复来电后恢复全部状态。

## 工作原理

```text
浴室中控设备（Android 4.4，Kotlin）
 │  无障碍服务驱动浴室 App、直控现场硬件、采集喷头状态
 │  WSS · JSON 信封（protocol/schema/）
 ▼
服务端（FastAPI 模块化单体）
 ├─ 设备网关：凭据握手、命令下发与回执、幂等接收
 ├─ HTTP API（FastAPI 统一 PEP + OPA 授权判定）+ WebSocket 推送 → 网页管理台（Vue3 单页）
 ├─ Casdoor 仅承担身份认证与 OIDC/OAuth 令牌签发；项目成员、角色与设备范围存于 SQLite
 └─ 后台自动化：会话与喷头生命周期的判据、调度与执行
```

服务端与设备端共享一套机器契约：动作名、原因码、配置键由生成器从服务端登记表同步到两端，不一致会在 CI 直接报错。

## 使用

### 服务端

Python 生产运行时为 3.15.3；服务端依赖与锁文件由 uv 管理；网页端构建使用 Node.js 26.15.0 LTS。
完整环境要求见下方「开发」。

```bash
cd server
uv sync
cp ../.env.example .env
uv run python -c "import secrets; print(secrets.token_urlsafe(32))"   # 填入 .env 的 SESSION_SECRET
uv run alembic upgrade head
npm --prefix web ci
npm --prefix web run build                       # 管理台构建产物（首次或前端改动后）
uv run uvicorn app.main:create_app --factory --reload --port 8000
# 只调 API、不做界面：uv run uvicorn app.main:create_api_app --factory --reload --port 8000
```

`SESSION_SECRET`、`PUBLIC_BASE_URL`、`OIDC_ISSUER`、`OIDC_CLIENT_ID`、`OIDC_CLIENT_SECRET`、`OPA_URL` 与 `CASDOOR_ORGANIZATION` 留空时服务端拒绝启动；`web/dist` 缺失时完整界面组合同样拒绝启动。本地开发在 `server/.env` 填写上述配置，并启动可由 `OPA_URL` 访问的 OPA Data API；数据库与 OTA 目录等键由 `config.py` 的默认值提供。`BOOTSTRAP_ADMIN_SUBJECT` 用于首次登记项目管理员，值为 Casdoor 用户 `id`（OIDC `sub`）。

### 设备端

```bash
cd android
cp gradle.properties.example gradle.properties
./gradlew :app:assembleRelease
```

`gradle.properties`（gitignore）持有签名与构建期注入配置：服务域名、设备自注册 claim 令牌——留空即关闭注册通道。

### 网页端

网页端是 `server/web/` 下的 Vue 3 + Vite + TypeScript 单页，构建产物 `dist/` 由服务端挂在根路径。

```bash
cd server/web
npm ci
npm run dev          # Vite dev server；/api 等前缀代理到服务端，可用 WEB_PROXY_TARGET 指向本机后端
npm run build        # 生成 dist/，含 vue-tsc 类型检查
```

接口类型唯一来源是 `src/api/schema.d.ts`，由 `protocol/openapi.json` 经 `npm run openapi` 生成。服务端接口变了，先在 `server/` 执行 `python -m tools.export_openapi`，再在 `web/` 执行 `npm run openapi`；视图不直接出网，网络访问只经 `src/api/index.ts`。

## 开发

### 环境

| 工具 | 要求 |
|---|---|
| Python | 生产运行时 3.15.3；CI 使用 3.15 |
| uv | 0.13.14；服务端依赖与锁文件由 uv 管理 |
| Node.js | 26.15.0 LTS（随附 npm 11.21.3）；网页端构建与质量门使用该版本 |
| JDK | 25；`android/app/build.gradle.kts` 的编译目标为 Java 22 |
| Android SDK | 与 `android/app/build.gradle.kts` 的编译版本一致 |
| Git | 支持 `core.autocrlf` 与 `.gitattributes` 的版本 |

密钥、令牌、签名口令与生产配置不得写入仓库、脚本参数或文档。签名材料由密钥保管方提供。

克隆后执行一次：

```bash
git config core.autocrlf input
git config pull.ff only
git config fetch.prune true
```

- 提交钩子由服务端虚拟环境中的 `pre-commit install` 安装：
  `cd server && uv run pre-commit install`。
- `core.autocrlf input` 让工作区与索引都使用 LF，换行规则仍以 `.gitattributes` 为准。
- `pull.ff only` 禁止拉取时生成合并提交，历史保持线性。
- `fetch.prune true` 在拉取时清理远端已删除的分支。

### 依赖更新

需要立即升级时，服务端执行：

```bash
cd server
uv lock --upgrade                  # 全部升级
uv lock --upgrade-package fastapi  # 单个包
uv sync
uv lock --check                    # 验证锁文件与 pyproject 一致
```

服务端、网页端、设备端、GitHub Actions 与基镜像由 Dependabot 创建 PR；patch/minor 与 docker
digest-only 在 required checks 通过后自动合并，major 与预发布由人工审阅。共用规则见
[共享工作流仓库](https://github.com/RyanRuiLiu/.github/blob/main/README.md#依赖更新与发布策略)。

网页端单个依赖可使用 `npm --prefix web install <包>@latest`，然后 `npm --prefix web run verify`。
本地完整验证执行 `scripts/check.sh`。

### 质量门

质量门的目标、默认配置与迁移顺序见 [ADR-0028](docs/adr/0028-quality-gates.md)。当前完整入口仍是：

```bash
sh scripts/check.sh
```

Windows 用 Git Bash 执行上述命令。它依次执行：ruff format --check、ruff check、mypy --strict、
lint-imports、semgrep（Python/Web/Kotlin 官方规则集）、semgrep 项目规则（`.semgrep.yml`）、pytest + 覆盖率、
网页端 `npm run verify`（Prettier、eslint、stylelint、
vitest + 覆盖率、构建、OpenAPI 对账）、markdownlint。

网页端格式化用 `npm run format`，只检查格式用 `npm run format:check`。actionlint 与 lychee 只在 CI 的
security-docs job 执行，`check.sh` 不包含这两项。

提交时 pre-commit 按变更文件所属端执行快速检查：Python 执行 ruff/mypy，Web 执行 Prettier/ESLint，
Kotlin 执行 detekt，任何变更均执行 gitleaks；测试、SAST 与构建由 CI 或 `scripts/check.sh` 执行。

设备端单独执行：

```bash
cd android
./gradlew detekt :app:lintDebug :app:testDebugUnitTest :app:jacocoUnitTestCoverageVerification
./gradlew assembleDebug
```

CI 在 `push: main` 与 `pull_request` 上运行 4 个 job：server、web、android、security-docs；
security-docs 还运行 gitleaks、pip-audit/npm audit、Dependabot PR 的 dependency-review、
Python/Web/Kotlin 三端 Semgrep、actionlint 与 lychee 文档链接检查。部署仍由 `docker.yml` 在 `main` 推送时触发。格式、lint、类型与覆盖率阈值由工具配置定义，本文不复制阈值。单条测试有 5 秒超时；超过 5 秒的用例在等待一个不会到达的
事件。任何命令超过 10 秒，先判断是否在等待网络、设备或未结束的事件，不得用增加等待时间掩盖。

### 分支与提交

分支、提交信息与审阅规则见 [AGENTS.md](AGENTS.md) 的「分支与提交」「审阅」。

### 发布准备

见 [docs/runbook.md](docs/runbook.md) 的「发布准备」。

### 开发环境问题

开发环境问题先查看 `server/.env`、依赖版本与数据库路径。生产故障按 [docs/runbook.md](docs/runbook.md) 处置；生产机只读，不在生产机上进行测试、演练、重算或临时脚本。

## 文档

| 文档 | 内容 |
|---|---|
| [`AGENTS.md`](AGENTS.md) | AI 协作者入口、开发约定、分支与提交、审阅 |
| [`docs/architecture.md`](docs/architecture.md) | 系统边界、组件、数据流、时间轴、状态派生、不变量、安全设计 |
| [`docs/runbook.md`](docs/runbook.md) | 部署、回滚、备份、故障处置、部署资产 |
| [`docs/device-poweroff.md`](docs/device-poweroff.md) · [`docs/water-board.md`](docs/water-board.md) | 断电布防与水控板直控的现场依据 |
| [`docs/adr/`](docs/adr/) | 决策记录 |
| [`CHANGELOG.md`](CHANGELOG.md) | 发布历史 |

接口契约以 `protocol/schema/` 与代码路由为准；文档只做索引，不复制字段表。

## 项目结构

```text
android/          设备端 APK（Kotlin，API 19）
server/           服务端、测试、网页端与仓库级工具
protocol/schema/  协议消息的 JSON Schema
docs/             架构、运行手册、现场依据与决策记录
deploy/           本地发布工具（APK 上传 OTA）
```

## 安全

安全问题不要以公开 Issue、PR 或 Discussion 披露。使用 GitHub 的私密漏洞报告（仓库 Security 标签页 → Report a vulnerability）提交；报告请包含受影响的端点或组件、复现步骤或概念验证、影响评估。收悉后 72 小时内确认，确认后协商修复窗口，修复发布前不公开细节。修复发布后在 `CHANGELOG.md` 的 Security 分类登记；如报告者愿意，一并致谢。

支持范围：`main` 分支的最新发布版本（版本序列见 `CHANGELOG.md`）。更早的版本不接收安全修复。

资产分级、信任边界、威胁模型与安全控制见 [docs/architecture.md](docs/architecture.md) 的「安全」一节；事件处置见 [docs/runbook.md](docs/runbook.md) 的「安全事件响应」。
