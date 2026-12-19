# ADR-0031: 授权边界——Casdoor 身份认证、Open Policy Agent 策略决策与应用内策略执行

- 状态：Accepted
- 日期：2026-12-19
- 决策者：项目负责人
- 关系：取代 ADR-0030 中「组织、角色与权限的职责」「会话权限判定」「外部调用方的业务 scope」三部分；ADR-0030 的 Casdoor OIDC 登录、服务端会话与注销决策继续有效。

## 背景

ADR-0030 将 Casdoor 的 Role、Permission 与 Token `scope` 同时用作业务授权模型。该实现存在结构性缺陷：OAuth `scope` 被当作业务权限表；Casdoor Permission 把 `ntu-shower` 固定为唯一资源，将 `devices:read` 等动作塞入 `Actions`，资源维度被压平；管理台会话、外部 Bearer Token 与本地 `device_scope` 分别维护一套判定逻辑；任一动作权限会自动带来全部设备作用域；设备没有成为一等资源。身份认证与授权决策应由不同组件承担，且服务器仅有 2 vCPU、1.7 GiB 内存，不能引入重型身份与授权组件组合。

## 决策

### 1. 职责边界

运行时采用四层授权架构与一个控制面：

| 组件 | 角色 | 负责 | 不负责 |
| --- | --- | --- | --- |
| Casdoor | Identity Provider（IdP）与 OAuth 2.0 Authorization Server，仅承担身份认证 | Organization、User、Application，登录会话、OIDC/OAuth 令牌签发、发现文档/JWKS、注销 | 项目角色、业务权限、设备范围、业务动作 `scope`、`/api/enforce` |
| Open Policy Agent（OPA） | 唯一 Policy Decision Point（PDP） | 版本化 Rego 策略、默认拒绝判定、策略单元测试 | 用户、会话、业务数据存储 |
| `ntu-shower` FastAPI | 统一 Policy Enforcement Point（PEP）、OIDC 资源服务器与管理台后端 | 认证凭据解析、构造授权请求、调用 OPA、执行允许/拒绝、管理台权限页、审计 | 在应用代码内另写一套授权规则 |
| `ntu-shower` SQLite | Policy Information Point（PIP）与项目业务资源库 | 项目成员、角色定义与分配、设备范围、设备等资源事实 | Casdoor 账号、口令、登录会话、令牌 |
| 设备网关 | 独立设备通道 | 设备接入凭据校验与 WebSocket 会话 | 用户/外部 API 的项目授权 |

授权控制面：策略的编写、评审与发布在 Git 仓库 `opa` 中完成（Policy Administration Point 的职责）；项目成员、角色与设备范围的日常维护在 `ntu-shower` 管理台「成员与权限」页完成并写入项目 SQLite。

### 2. 身份与主体标识

- 用户主体使用 Casdoor 官方定义的稳定用户标识：OIDC `sub` 声明（即 Casdoor User 的 `id`，UUID）。Casdoor API 中的 `<organization>/<username>` 仅用于调用 Casdoor 管理接口，不作为项目授权主体。
- 每个外部 API 调用方使用独立的 Casdoor Application。机器调用采用 OAuth 2.0 Client Credentials 授权；该访问令牌属于 Application，项目内以其 `clientId` 作为主体标识。用户委托调用仍以用户 `sub` 为授权主体。
- 外部调用方的访问令牌必须按 RFC 8707 `resource` 参数绑定到 `PUBLIC_BASE_URL`；本服务校验 `iss`、`aud`、`exp`、`iat` 与令牌类型。
- OAuth `scope` 只表达标准 OIDC/OAuth 客户端范围（管理台保持 `openid profile`），不再承载业务动作或设备范围；令牌中不携带业务权限。
- 设备端不使用 Casdoor 令牌，也不进入项目角色授权模型，继续使用现有每设备接入凭据。

### 3. 授权判定

- 所有受保护 HTTP 端点只经过一个 PEP 入口：先完成身份认证，再从项目 SQLite 读取主体事实，最后调用 OPA 的 Data API 获取唯一授权决定。管理台会话与外部 Bearer Token 除认证方式外共用同一条判定路径。
- OPA 调用遵循官方 Data API：`POST /v1/data/ntu_shower/authz/allow`，请求体为 `{"input": ...}`；响应中的 `result` 必须为布尔值 `true` 才允许。
- Rego 策略遵循 OPA 官方 Rego Style Guide：`snake_case` 规则与变量；包名与目录一致（`ntu_shower.authz`，位于 `policies/ntu_shower/authz/`）；`default allow := false` 实现默认拒绝；使用 `opa fmt --fail`、`opa check --strict` 与 `opa test` 作为策略门禁。
- `input` 使用标准授权属性命名：`subject`（主体标识、主体类型、角色、权限与统一结构 `device_scope: {all_devices, device_ids}`）、`resource`（资源类型、`scope` 与设备标识）、`action`（领域动作）。`resource.scope` 必须显式为 `global`、`fleet` 或 `device`；`device` 范围必须提供非空 `device_id`。缺失或非法范围由策略默认拒绝。路由守卫按资源语义显式选择范围，不再由权限目录的 `device_bound` 标记或路径参数存在性推断。
- 列表类查询带可选 `device_id`：未指定设备时按 `fleet` 要求主体拥有全部设备范围，指定设备时按该设备 `device` 范围判定，PEP 依查询参数执行结果过滤；OpenAPI 同时标注 `x-required-permission` 与 `x-resource-scope`。
- 角色是项目内由 SQLite 维护的命名权限集合，成员可同时拥有多个角色；每个角色由资源类型与动作的允许集合构成。内置 `admin` 是系统角色：权限不落库，由当前权限目录动态展开，新增权限自动生效，且不可修改或删除。管理台维护角色、成员角色分配与设备范围时，其写操作本身也先经 OPA 判定管理权限。
- OPA 不可用、超时或响应格式无效时默认拒绝并返回 `503 auth-unavailable`；不缓存授权决定；不提供回退到 Casdoor、本地 `scope` 或其它判断路径的降级实现。

### 4. 项目权限管理

- Casdoor 自带管理后台只管理账号、Organization、Application 与登录配置。
- `ntu-shower` 管理台新增「成员与权限」页：通过 Casdoor 用户查询接口搜索用户并取得其 `id`，在项目 SQLite 中维护成员、角色、成员多角色分配与设备范围（全部设备或指定设备集合），并记录审计。
- 当前仓库不存在设备分组领域对象，本 ADR 不新增该对象；设备范围仅以全部设备或显式设备标识集合表达。若需要可复用的命名设备组，须另行决策并定义领域模型。
- 不建设跨项目统一权限管理后台；各业务项目在自己的管理台维护本项目授权数据。
- 首位管理员的初始化由部署操作显式登记 Casdoor 用户 `id`，不把 Casdoor 组织管理员身份自动映射为项目权限。

### 5. 仓库与部署边界

| 仓库 | 边界 |
| --- | --- |
| `casdoor` | Casdoor 部署与配置封装；仅保留身份相关配置。清理线上旧业务对象：Role `ryanliu/ntu-shower-admin`、15 个 `ryanliu/ntu-shower-*` Permission、旧权限 Group；不保留业务 Permission、动作 scope 映射与 `/api/enforce` 调用方 |
| `opa`（新增） | 共享授权规范、各项目 Rego 策略与测试、OPA 运行镜像与 Compose 配置。仓库名采用 OPA 官方项目与上游仓库简称 `opa`（上游仓库为 `open-policy-agent/opa`），沿用既有 `casdoor` 仓库以组件官方名命名的惯例；此前暂称的 `authz` 不再使用。运行时使用官方镜像 `openpolicyagent/opa`，以 `opa run --server` 启动；仅接入内部 Docker 网络，不发布公网端口，不新增 Caddy 站点 |
| `infra` | 在 `projects.json` 登记 `opa` 项目、镜像构建与部署钩子；把 `OPA_URL=http://opa:8181` 注入 `ntu-shower` 运行环境。OPA 无状态，不新增数据库与备份对象 |
| `ntu-shower` | 保留 Casdoor OIDC 登录、`web_sessions` 会话与注销；删除 `CasdoorAuthorizer`、`/api/enforce`、业务 `Scope` 枚举、令牌 `device_scope`/动作 scope 解析与会话通配设备作用域逻辑；新增 OPA 客户端、统一 PEP、项目授权数据与「成员与权限」页；同步 OpenAPI、前端类型、文档与测试 |

未来若升级服务器，分层边界保持不变：可将 Casdoor 替换为 Keycloak、将 OPA 替换为 OpenFGA、将 SQLite 替换为 PostgreSQL，不改变「身份认证—策略决策—策略执行—资源与属性」的职责划分。

## 备选方案

- 继续由 Casdoor Role/Permission 判定：未选择——资源维度被 Permission 的单一 `Resources` 压平，无法表达设备范围与对象级约束，且认证与授权耦合。
- Casdoor 仅身份 + OpenFGA 作为 PDP：未选择——OpenFGA 关系建模适合 ReBAC，但需要同时运行服务和数据库；在当前 2 vCPU、1735 MiB 内存的生产机上余量不足，成熟度与资源占用均不如 OPA。
- 将业务权限放回 Casdoor Group 或 Token `scope`：未选择——Group 是用户集合，`scope` 是 OAuth 客户端授权范围，均不能作为项目资源授权模型。

## 后果

- 正面：Casdoor 只承担身份职责；所有项目共用 OPA 与同一套策略规范；设备成为一等资源；管理台会话与外部 API 共用 PEP/PDP 路径；默认拒绝与策略测试可验证；现有服务器可承载 OPA 单二进制/单容器。
- 负面：每次受保护的 HTTP 请求需要一次本地 OPA 查询并读取项目授权事实；OPA 成为授权可用性依赖，故障时默认拒绝；新增 `opa` 部署项目与 `ntu-shower` 授权管理页面；需要清理 Casdoor 线上旧对象与旧代码、旧文档。

## 依据

- OPA Data API 与命名决策：<https://www.openpolicyagent.org/docs/latest/integration/>
- OPA `default` 默认拒绝：<https://www.openpolicyagent.org/docs/policy-reference/keywords/default>
- Rego Style Guide（包名与目录一致、`snake_case`、`opa fmt`、`opa check --strict`）：<https://www.openpolicyagent.org/docs/style-guide>
- OPA Docker 部署：<https://www.openpolicyagent.org/docs/deploy/docker>
- Casdoor Core concepts（User ID、Organization、Application）：<https://casdoor.ai/docs/basic/core-concepts/>
- Casdoor OAuth 2.0（Client Credentials、RFC 8707 `resource`）：<https://casdoor.ai/docs/how-to-connect/oauth/>
- NIST Zero Trust Architecture 术语（PDP/PEP/PIP/PAP）：<https://pages.nist.gov/zero-trust-architecture/glossary.html>
- XACML 3.0 Core（subject/resource/action 授权属性）：<https://docs.oasis-open.org/xacml/3.0/xacml-3.0-core-spec-cs-01-en.html>
