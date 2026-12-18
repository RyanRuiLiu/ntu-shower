# ADR-0028: 质量门——应用级最小门禁与 infra 职责边界

- 状态：Accepted
- 日期：2026-12-13
- 决策者：项目负责人

## 背景

项目由单人维护，后续要大幅精简。现有门禁是在功能扩张期逐步累积的：12 条 import-linter 契约、
服务端 96% 与设备端 98% 覆盖率、pre-commit 执行全量 `check.sh`、6 条自定义 semgrep 规则，
以及应用仓库内的 Litestream、nginx、SSH 部署资产。

平台层能力已由 infra 集中提供：Caddy 负责 TLS 与安全响应头，`deploy.sh` 负责部署、健康检查与回滚，
`backup.timer` 负责 SQLite 转储与 restic 仓库，sops 负责密钥，运行环境负责日志收集（当前 journald）。
应用仓库继续重复这些职责，
会让每次重构同时改代码、门禁与平台配置。

行业标准在这里的用法是选取最小子集，而不是逐条合规：NIST SSDF 提供开发实践框架，OWASP ASVS 提供应用
安全验收清单，SLSA 与 OWASP Top 10 CI/CD Security Risks 提供供应链与流水线检查，OpenSSF Scorecard
作为定期体检。工具默认配置以官方文档为准；项目偏离必须写明理由。

## 决策

1. **职责边界**：应用仓库只保留应用级检查；TLS、部署、回滚、备份、密钥、主机安全、日志归 infra。
2. **工作流**：人工变更直接推送至 `main`；Dependabot 通过 PR 提交并在 required checks 全部通过后自动合并；CI 监听
   `push: main` 与 `pull_request`；部署只在 `main` 推送时触发。
3. **应用级门禁**：
   - Python：`uv lock --check` 与版本一致性、ruff format/check、mypy strict、pytest、覆盖率 80%（重构后）、
     `uv run pip-audit`。
   - Web：Prettier、ESLint、Stylelint 官方标准配置、Vitest、覆盖率 70%（重构后）、vue-tsc 与构建、npm audit。
   - Android：detekt/ktlint、Android lint、JUnit、JaCoCo 70%（重构后）。
   - 安全：gitleaks、Semgrep（`p/python`、`p/security-audit`、`p/javascript`、`p/typescript`、`p/kotlin`）、
     Dependabot PR 上的 dependency-review。
   - 文档：markdownlint、lychee、actionlint。
4. **覆盖率过渡**：重构期间保留服务端 96%、设备端 98% 与网页端现有门槛；重构完成、结构稳定后一次性
   切换到 80/70/70。不得在重构中途全局降低门槛，也不得靠豁免清单抬高数字。
5. **本地 pre-commit**：按变更文件所属端执行，仅包括格式、lint、类型与秘密扫描；测试、SAST、构建不由
   pre-commit 执行，由 `scripts/check.sh` 与 CI 执行。Python 执行 ruff/mypy，Web 执行 prettier/eslint，
   Kotlin 执行 detekt；任何变更均执行 gitleaks。
6. **明确不引入**：变异测试、Playwright E2E、SBOM、SLSA provenance、OpenSSF Scorecard、Trivy 镜像扫描、DAST。
7. **平台迁移**：服务器切换时，在 infra 增加 Caddy 站点与备份路径，应用 CI 改为调用部署 webhook；
   验证后删除应用仓库的 Litestream、nginx、SSH deploy。迁移前保留现有平台资产。
8. **Python 依赖工具链**：uv 0.13.14 + `uv.lock`；运行时依赖在 `[project]`，开发工具在 PEP 735
   `[dependency-groups].dev`；不再维护 `requirements*.txt`。

## 默认配置

| 工具 | 官方默认/推荐 | 项目配置 | 偏离理由 |
|---|---|---|---|
| uv | 官方 lockfile + `uv sync` | 0.13.14；`uv.lock`；dev 组走 PEP 735 | 可复现安装与运行时/开发依赖分离 |
| Ruff | 行宽 88，默认规则 E4/E7/E9/F | 行宽 120；选择 E/W/F/I/N/UP/B/A/C4/SIM/RET/ARG/PTH/RUF/ANN/TRY/BLE/EM/PT/LOG/G/TD/TID | 中文注释与长类型签名；更严格的规则服务于契约与边界 |
| mypy | strict | strict + `ignore_missing_imports` | 第三方库缺少 stubs；严格检查保留 |
| pytest | 无全局超时/并行默认 | 5 秒单例超时、12 进程并行、strict markers | 防止等待不会到达的事件；全量串行约 65 秒 |
| coverage | 默认不设阈值 | 当前 96%/98%，重构后 80/70/70，`branch = true` | 重构期间保护行为；重构后按新结构重定 |
| Semgrep | 官方 registry 规则集 | 上述五套规则集；项目规则在 `.semgrep.yml` | 一个 SAST 工具覆盖三端；项目规则只保留标准工具覆盖不到的约定 |
| gitleaks | 默认规则 | pre-commit 扫描 staged 内容；CI 全历史扫描 | 本地拦截与历史清理并重 |
| dependency-review | 官方 action，PR 场景 | Dependabot PR 上启用，`fail-on-severity: high` | 人工直推无 PR；依赖漏洞由 pip-audit/npm audit 覆盖 |
| ESLint | 官方 flat config 与 recommended | 现有 flat config，加 boundaries/import-x/jsdoc/tsdoc | 分层依赖与文档约束是项目不变量 |
| Prettier | 行宽 80、双引号、分号 | 行宽 100、单引号、无分号 | 与现有网页端代码风格一致；其余用官方默认 |
| Stylelint | `stylelint-config-standard` | 标准配置 + 设计令牌覆盖 | 先查通用 CSS 错误，再查项目令牌 |
| Vitest | v8 coverage，默认不设阈值 | 重构后 70% | 与覆盖率政策一致 |
| detekt | 默认规则 + ktlint wrapper | 现有 `detekt.yml`，局部例外就地声明 | 设备端硬件常量与无人值守异常处理有明确理由 |
| Android lint | 默认检查 | 关闭 ExpiredTargetSdkVersion、SdCardPath、HardwareIds、NewerVersionAvailable | API 19 冻结与 ANDROID_ID 身份是既定决策 |
| JaCoCo | 官方指令覆盖率 | 重构后 70%，收缩豁免清单 | 98% 靠 71 条豁免换来，维护成本高于收益 |
| markdownlint | 默认规则 | 关闭 MD013/MD024/MD060 | 中文长行、重复标题与表格列样式是项目排版约定 |
| lychee | 默认配置 | CI 检查仓库内相对链接 | 文档移动后的断链是真实故障；外链避免网络抖动 |
| actionlint | 默认配置 | CI 执行 | workflow 语法与表达式错误在合并前发现 |
| Dependabot | 官方 weekly | uv/npm/gradle/actions/docker 五生态；patch/minor 与 docker digest-only 自动合并 | major 与预发布人工审阅；共用规则见[共享仓 README](https://github.com/RyanRuiLiu/.github/blob/main/README.md#依赖更新与发布策略) |

## 备选方案

- **保留现状**：未选择。单人维护下门禁与平台职责重叠，重构期间维护成本持续上升。
- **完全照搬某个轻量应用仓库的配置**：未选择。其他项目的技术栈与风险面不同，配置不是标准；应以官方默认
  与本项目不变量为准。
- **按 SSDF/ASVS/SLSA 全量合规**：未选择。个人项目缺少对应的组织流程与审计成本，收益低于维护成本。
- **覆盖率改为报告制**：未选择。70-80% 下限能防止重构后的明显回退，又不至于催生为数字而写的测试。
- **引入 CodeQL 替代 Semgrep**：未选择。两套 SAST 功能重叠；Semgrep 已覆盖 Python/JS/TS/Kotlin，
  且不依赖 GitHub Advanced Security。

## 后果

- 正面：应用仓库只对代码质量负责；CI 覆盖直接推送；覆盖率与门禁数量回到可维护水平；平台迁移路径清晰。
- 负面：SAST 深度不如 CodeQL；没有变异测试与 E2E；设备端覆盖率从 98% 降到 70%，依赖单测、契约测试与
  人工验证补足。
- 风险控制：重构期间保留现有高门槛；重构完成后按新结构重定；关键模块的契约与不变量测试优先保留。

## 迁移顺序

1. 文档：本 ADR、AGENTS 质量门规范、README 同步。
2. Prettier：单独一个格式化提交。
3. CI：加 `push: main`；合并为 server/web/android/security+docs 四个 job。
4. 本地：pre-commit 改为按变更端运行的快检。
5. 安全：Semgrep 扩到 Web/Kotlin；Dependabot PR 加 dependency-review；依赖审计锁版本（现由 uv 管理）。
6. 文档：加 lychee。
7. 重构完成后：覆盖率切 80/70/70；import-linter 12 → 2-3；Android 豁免收缩；Stylelint 换标准配置；
   自定义 semgrep 精简。
8. 服务器切换：infra 接 Caddy 与备份；CI 调 webhook；删除 Litestream/nginx/SSH deploy。

> 2026-12-13 完成：迁移顺序第 1-6 项已完成，依赖工具链已迁 uv；覆盖率与架构收缩等待重构，
> 平台迁移等待服务器切换。
>
> 2026-12-14 完成：第 8 项完成，应用仓库已删除自建入口与备份资产，入口、部署与备份由 infra 负责。

## 验证

- 文档：markdownlint、lychee、ADR 索引测试。
- 迁移期间：`sh scripts/check.sh` 与 CI 检查全部通过。
- 重构完成后：覆盖率门槛按本 ADR 生效，以 CI 输出为准。
