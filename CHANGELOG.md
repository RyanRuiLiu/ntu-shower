# Changelog

本文件从 0.6.2 起按 [Keep a Changelog 1.1.0](https://keepachangelog.com/en/1.1.0/) 维护。变更分类固定为 Added、Changed、Deprecated、Removed、Fixed、Security。版本号采用 [Semantic Versioning 2.0.0](https://semver.org/)。

> 版本核对（2026-11-05）：`0.6.4` 从未存在于任何源码树或安装包中——版本号由
> 0.6.3 直接升到 0.6.5（提交 d9e29d2），该节原为一次记档性条目。其内容已并入
> 下方 0.6.5 的 Fixed；不保留一个没有对应版本状态的版本号。

## [0.13.1] - 2026-12-22

### Fixed

- **按钮宽度与提示风格统一**：释放按钮执行中仅禁用不再切换文案，水控与释放按钮保持固定宽度；分配/结算/拍照按钮保留执行中文案并以叠层固定宽度，避免点击后跳动；释放悬停说明改用界面术语「关阀时间」并对齐水控说明句式；同一卡片操作通知统一为「已完成 · 说明」「失败 · 说明」，设备切换时提示本次结果作废。
- **跨端文案统一**：服务端预检与超时提示、设备端分配/释放/水控错误信息统一为「N 号喷头」表述，状态说明使用中文状态名；网页端、设备端与 flash-app-legacy 展示的释放结果统一为「已释放 N 号喷头」。
- **测试残留清理**：清理设备自动化 worker 任务时安全处理已关闭事件循环与未启动协程，消除测试退出阶段的偶发 `Event loop is closed` 报错与未等待协程警告。

## [0.13.0] - 2026-12-22

### Added

- **喷头释放动作**：新增设备动作 `session.release` 与 `POST /api/v1/devices/{device_id}/release`，仅允许服务端派生为 `paused` 或 `waiting`（`bathTime=0`）且满足完整字段快照的喷头；设备端以设备本地时钟将 `closeTime` 写为阈值前 1 秒余量，由浴室 App 原有超时分支完成关阀、临时流水与清库。
- **独立权限 `session:release`**：系统角色 `admin` 自动拥有，非系统角色由管理员在「成员与权限」页显式授予；`/api/v1/devices` 的 `actions` 增加 `release`。
- **管理台释放入口**：概览喷头卡片的「释放喷头」按钮与水控按钮同行，按 `session:release` 权限与设备范围常驻显示；仅派生状态为 `paused` 或 `waiting`（`bathTime=0`）时可点击，其余状态禁用；点击直接下发并在按钮上表达进行中，结果经全局通知；悬停说明仅「已暂停」或「等待开阀」可释放、已暂停可能产生费用、等待开阀不产生费用，以及超时未确认清库时提前写入的 `closeTime` 不恢复、设备恢复后可能继续自动结算。

### Changed

- **多版本浴室 App 行为文档化**：V1/V2/V3 的 `paused` 释放均由 App 原生分支计费（V3 保留 `accno == certno` 免计费例外），`waiting` 在所有版本均无临时流水；新增 [ADR-0032](docs/adr/0032-bath-db-release.md) 记录 `bath.db` 受控写入边界与失败语义。
- **契约与 OpenAPI**：同步生成 `SupportedActions.kt`、`ReasonCodes.kt` 与 `protocol/openapi.json`、网页端 `schema.d.ts`；新增问题类型 `door-not-releasable` 与原因码 `session.release_*`。

### Fixed

- **窄屏布局**：顶栏在窄屏按块分行，避免品牌、设备选择与身份状态区相互遮盖或重叠；成员与权限页在窄屏不再横向撑破页面；审计页在手机与矮视口改为页面滚动，表格区保留可用高度。
- **喷头卡片排版**：卡片最小列宽提升至容纳水控与释放按钮单行显示，按钮行禁止折行；窄卡片下整组按钮折到下一行；卡片头部与明细网格在窄屏自动换行，避免溢出。

## [0.12.0] - 2026-12-19

### Added

- **认证上下文统一**：认证层把每次请求的解析结果写入单一 `Authentication` 对象（`auth_method`、`credential_hash`、`subject_type`、`subject_id`、`username`、`name`、`client_id`）并存入 ASGI scope，审计中间件与调用方构造读取同一对象；认证方式统一为 `session`、`bearer`、`device_enrollment`、`authorization_code`、`logout_token`、`none`。
- **审计客户端维度**：`api_calls` 增加 `client_id`（OAuth 客户端/`azp`）与 `credential_hash`（凭据摘要前 12 位），管理台 `web_sessions` 增加 `client_id` 记录登录客户端；迁移 `b7d1e4a9c2f6` 将历史 `actor_kind`/`actor` 映射到新字段。

### Changed

- **审计认证字段（BREAKING CHANGE）**：`api_calls` 移除 `actor_kind` 与复合 `actor` 列，替换为 `auth_method`、`credential_hash` 与独立的 `client_id`；`GET /api/v1/audit/calls` 查询参数改为 `auth_method`、`subject_type`、`subject_id`、`client_id`，响应字段同步更新。历史行按旧枚举映射（`session`→`session`、`anonymous`→`none`、`device`→`device_enrollment`、旧 `token` 按路径区分设备注册与 Bearer），行数守恒；降级有损，不恢复 `client_id` 与 `credential_hash`。
- **审计页展示与详情排序**：接口审计调用方展示协议值 `subject_type`、`auth_method` 与来源 IP，OAuth `client_id` 仅在详情面板展示，移除“用户”“会话”等中文映射；筛选同步使用原始值并支持 `subject_id`、`client_id`。详情面板字段按时间、标识、主体与客户端、认证、设备与请求、结果、载荷的固定顺序排列，表格样式沿用既有徽章与文本样式。
- **命令流水追溯发起主体**：`GET /api/v1/audit/commands` 按 `trace_id` 关联接口调用回填 `auth_method`、`subject_type`、`subject_id`、`client_id`、`username`、`name`，命令流水表格新增调用方列；后台自动任务无对应接口调用时主体字段为空。
- **命令流水记录执行来源**：`command_audits` 增加可空 `origin`，命令落库时由执行上下文显式写入，取值为 `api` 或后台任务的稳定标识（`session.scheduler.renew_wait`、`session.scheduler.renew_session`、`session.scheduler.auto_settle`、`power.reconcile`、`power.reassign`、`bridge.session_end`）；设备自动化队列在提交时携带来源并传入 worker，命令下发、拒绝与超时的审计行沿用同一来源。历史行为空，不按 `trace_id` 反推。命令流水调用方列对非 `api` 来源展示 `system` 徽章与来源标识，详情面板字段顺序在 `trace_id` 后增加 `origin`。
- **用户可见品牌统一**：登录/注销/目录与权限页面不再显示第三方身份服务品牌，统一使用项目界面文案与“身份服务”“用户目录”等中性表述。

### Fixed

- **应用令牌主体识别**：按令牌 `type=application` 判定应用主体并以 `azp` 同时作为 `subject_id` 与 `client_id`；修正旧实现把 Client Credentials 令牌的 `sub`（所有者/应用名）误判为用户 UUID 的问题，普通用户令牌仍要求 `sub`，所有访问令牌要求 `azp`。
- **凭据来源不降级**：会话 Cookie 存在时只走会话，无效会话不再继续尝试 Bearer；无效 Bearer 保留认证方式、凭据摘要与失败结果供审计。
- **OIDC 与 Casdoor 身份资料映射统一**：访问令牌校验与 OIDC 登录回调共用同一身份声明解析。标准 OIDC 令牌仍以 `preferred_username` 为用户名、`name` 为展示名；Casdoor JWT/JWT-Empty 令牌在缺少 `preferred_username` 时以 `name` 为用户名、`displayName` 为展示名，`displayName` 为空时回退到用户名。`/api/v1/auth/me` 与登录会话因此返回正确的 `username`、`name`，`subject` 仍为 `sub`。
- **审计列表超宽单元统一省略**：接口请求、命令参数、后台任务与链路历史的原因列改用统一的单元内省略包装，完整内容保留在 `title` 与详情面板；移除按列序号绑定宽度的规则，后台任务原因列不再被长文本撑宽。
- **设备与用户标识展示统一**：成员与权限页的设备范围、配置页设备覆盖提示、设备档案读取失败提示统一经 `useDeviceCells` 解析设备名称；成员目录搜索结果不再展示用户 UUID。

### Security

- **审计凭据脱敏**：查询串与 JSON 请求/响应体中的认证凭据字段（授权码、令牌、会话、客户端密钥、设备注册令牌、注销令牌、密码等）写入审计前替换为 `[REDACTED]`；其他字段仍原文记录、不截断。该修订替代 2026-10-01/11-22 的“不脱敏”旧裁定，依据 OWASP Logging Cheat Sheet 并与 ADR-0014 同步。

## [0.11.2] - 2026-12-19

### Added

- **接口审计记录授权主体身份**：`api_calls` 增加 `subject_type`、`subject_id`、`username`、`name`，由认证阶段解析会话与 Bearer 令牌的主体后写入；`actor_kind` 保留为凭据方式（`session`、`token`、`anonymous`、`device`）；匿名请求、无效凭据与迁移前历史行的主体字段为空。新增迁移 `9f2c4d7e1a80`。
- **接口审计主体筛选与展示**：`GET /api/v1/audit/calls` 增加 `subject_type`、`subject_id` 查询参数；审计页接口调用表展示可读请求者（姓名、用户名、主体类型、凭据方式、来源 IP），支持按主体类型与凭据方式筛选，并对历史令牌行显示凭据摘要。
- **后台任务与桥接追踪标识**：`job_runs` 增加 `trace_id`；设备自动化执行上下文携带 trace-id，HTTP 触发任务沿用请求 trace-id，无 HTTP 来源的后台任务生成新的 32 位十六进制 trace-id；桥接 `bridge.open`、`bridge.close` 与 `bridge.session_end` 命令审计记录对应 trace-id，其中 `session_end` 沿用建桥请求的 trace-id。

### Changed

- **审计页与文档同步**：命令流水与后台任务表格展示追踪标识；接口调用页不再显示不适用的设备范围过滤；修正运行手册中接口审计使用 `device_id` 的说明，并补充后台任务审计查询与历史行边界说明。
- **权限写操作日志**：成员与角色变更日志补充 `actor_subject_type` 与 `actor_name`。

### Fixed

- **命令与后台任务追溯断链**：修复桥接命令审计未写入 trace-id、设备自动化任务未把请求 trace-id 传入 worker 与后台任务记录的问题，使接口调用、命令流水与后台任务可按 `trace_id` 串联。
- **登出请求主体身份**：注销请求解析当前会话后写入主体审计字段，不再仅记为匿名凭据。

## [0.11.1] - 2026-12-19

### Changed

- **成员与权限页布局与文案**：成员列表优先展示名称并保留用户名，主体标识仅在详情与编辑表单显示；右栏详情面板随左栏高度伸展；空态文案明确操作入口。
- **前端通用原语统一**：新增 `.tabs` 与窄面板 `.choice-list` 原语；审计页、配置页改用全局页签，发布页改用全局 `.table-scroll`，成员搜索目录改用无横向滚动的选择列表。
- **导航与列表排序**：成员与权限从导航末尾移至管理组首位；角色列表按系统角色优先排序。
- **非项目成员界面提示**：顶栏显示当前账号名称与用户名；已认证但无项目权限的账号显示「无项目权限」标记。

### Fixed

- **Casdoor 用户目录搜索**：按 Casdoor v4.37.0 `/api/get-users` 官方参数 `p`、`pageSize`、`field`、`value` 分别按 `name`、`displayName`、`email` 查询并按用户 `id` 去重合并，修正此前参数无效导致返回整个组织用户的问题。
- **成员身份资料同步**：OIDC 登录回调使用标准 `preferred_username`、`name` 声明并同步已有项目成员的 `username` 与 `name`；非项目成员不写入成员事实。
- **成员删除与降级保护**：服务端禁止删除当前登录成员，并禁止删除或移除最后一名持有系统角色的管理员成员；前端同步禁用按钮并提示原因。
- **初始请求重复**：移除了 `App` 初始化 watcher 的立即触发与 WebSocket 首次连接时的权威数据重拉；仅断线重连时重新同步设备与喷头状态，并补充重连回归测试。

## [0.11.0] - 2026-12-19

### Added

- **系统角色模型**：内置 `admin` 角色改为系统角色，权限不落库、按权限目录动态展开，新增权限自动生效；`RoleView` 增加 `is_system`，系统角色不可修改或删除，权限始终由当前权限目录动态展开。新增数据库迁移 `c3f4a91b2e70` 标记系统角色并清理其冗余权限行。
- **资源范围契约**：受保护路由显式声明 `global`、`fleet`、`device` 或 `device-filter` 资源范围；OpenAPI 为受保护操作同时标注 `x-required-permission` 与 `x-resource-scope`。
- **成员与权限页改版**：采用上方成员名单、下方成员表单/详情与角色维护的双栏工作区；成员与角色表格限高内滚；新增成员详情只读态、角色详情/编辑面板、自定义角色“全部权限”全选与半选状态。

### Changed

- **设备范围表示统一（BREAKING CHANGE）**：`/api/v1/auth/me` 的 `device_scope` 改为与成员接口一致的 `{all_devices, device_ids}`；PEP 主体事实与 OPA 输入统一使用 `device_scope.all_devices` 与 `device_scope.device_ids`，移除通配数组表示。
- **OPA 输入契约升级（BREAKING CHANGE）**：`resource` 必须显式提供 `scope`（`global` / `fleet` / `device`）与设备标识；缺失或非法范围默认拒绝。OPA 仓库策略与测试同步升级。
- **权限目录去除设备绑定标记**：删除 `PermissionDefinition.device_bound` 与 `PermissionView.device_bound`；全局元数据接口（如 `/api/v1/config/spec`）使用全局守卫，全局配置读写使用全队守卫，设备配置使用单设备守卫；审计调用列表使用全队守卫。
- **管理台设备范围消费**：概览会话与拍照面板改用 `/api/v1/devices` 返回的服务端 `actions`；水控、设备信息、设备档案加载、设备页与界面检视统一检查当前设备是否在主体设备范围内；设备档案只请求范围内设备，写操作入口按权限显示。
- **前端设计系统复用**：将 `.grid-3`、`.grow`、`.stack`、表格限高内滚修饰类与双栏 `.workspace-split` 提取为全局共享样式；移除成员与权限页私有样式及 `AppModal.vue` 中未定义的设计令牌。

### Fixed

- 修正 `docs/architecture.md` 中“查看类接口公开”的过时表述，明确列出公开接口、设备注册通道与需认证接口；同步更新 ADR-0031 与运行手册。
- 导出 OpenAPI 的工具补齐 `OPA_URL` 与 `CASDOOR_ORGANIZATION` 占位配置，避免本地与 CI 导出契约失败。

## [0.10.0] - 2026-12-19

### Added

- **独立 OPA 策略仓库**：新增 `opa` 仓库承载 `ntu_shower.authz` 授权策略、策略测试、镜像构建与部署钩子；策略默认拒绝，FastAPI 通过 `OPA_URL` 调用 Data API。
- **管理台「成员与权限」页**：维护项目角色、权限目录、成员（Casdoor 用户或应用 `clientId`）及设备范围（全部设备或显式设备集合）；成员、角色与设备范围保存在项目 SQLite，写操作记录审计日志。
- **项目授权接口**：新增权限目录、Casdoor 用户目录搜索、角色与成员 CRUD 接口，并在 `/api/v1/auth/me` 返回主体、角色、权限与设备范围；OpenAPI 为受保护操作标注 `x-required-permission`。
- **新增配置项**：`OPA_URL`、`CASDOOR_ORGANIZATION` 与 `BOOTSTRAP_ADMIN_SUBJECT`；首位管理员由启动时的 `BOOTSTRAP_ADMIN_SUBJECT` 登记为 `admin` 角色成员。

### Changed

- **认证与授权边界迁移（ADR-0031，BREAKING CHANGE）**：Casdoor 仅承担身份认证与 OIDC/OAuth 令牌签发，不再承载项目角色、业务权限或设备范围；OPA 为唯一策略决策点，FastAPI 为统一策略执行点，项目 SQLite 为策略信息点与资源事实源。受保护请求统一读取项目成员事实并调用 OPA 判定；OPA 不可用时默认拒绝并返回 `503 auth-unavailable`；不再调用 Casdoor `/api/enforce`。
- **业务权限退出 OAuth scope**：令牌 `scope` 只保留标准 OIDC/OAuth 客户端范围；权限目录改由项目角色与 OPA 判定，键保持 `资源类型:动作` 命名，其中 `session:write` 同时覆盖会话分配与结算，不再拆分分配与结算权限。
- **外部调用方接入变更（BREAKING CHANGE）**：用户委托调用以 OIDC `sub` 登记为项目成员，Client Credentials 调用以 Casdoor 应用 `clientId` 登记为 `application` 成员；调用方须在「成员与权限」中分配角色与设备范围，令牌中的业务 scope 与设备作用域不再生效；请求令牌时以 RFC 8707 `resource` 参数指定 `PUBLIC_BASE_URL`。
- 管理台路由守卫、导航与操作按钮统一按项目权限与设备范围渲染；设备操作与拍照权限文案同步更新。

### Removed

- 移除后端 Casdoor 授权客户端与 `/api/enforce` 调用、业务 scope 枚举与解析、令牌设备作用域解析；项目授权不再使用 Casdoor Role、Permission 与 Group 业务对象。

## [0.9.3] - 2026-12-19

### Changed

- **管理台权限改由 Casdoor Role/Permission 实时判定**：移除 `web_sessions.groups` 字段与群组到 Scope 的硬编码映射；服务端以 Casdoor `/api/enforce` 按项目 `ntu-shower` 的动作 Permission 判定权限，权限变更即时生效，Casdoor 不可用时默认拒绝。旧权限组 `ntu-shower-admin`、`ntu-shower-sessions`、`ntu-shower-water` 由角色 `ntu-shower-admin` 与按动作划分的 `ntu-shower-*` Permission 取代；`normal-user` 仅保留为默认注册组。管理台与账号中心应用的 OAuth Scopes 白名单限制为 `openid profile`。

## [0.9.2] - 2026-12-19

### Added

- **按功能叠加的项目权限组**：`ntu-shower-sessions` 映射到 `sessions:write`（分配与结算），`ntu-shower-water` 映射到 `water:read` 与 `water:write`（水控读写）；用户可同时加入多个组，Scope 叠加并授予全部设备作用域。

### Changed

- **管理台操作面按 Scope 精确显示**：拍照面板按 `devices:photo` 显示，分配结算面板按 `sessions:write` 显示，水控状态读取与直控按钮分别按 `water:read` 与 `water:write` 显示。

## [0.9.1] - 2026-12-19

### Added

- **管理台会话保存 Casdoor 用户组**：`web_sessions` 增加 `groups` 字段并新增迁移，登录回调从 OIDC `groups` 声明记录用户所属组。

### Changed

- **管理台权限改由项目用户组映射**：`ntu-shower-admin` 映射为通配动作 Scope 与设备作用域；默认普通组及其他未映射组不授予业务 Scope，业务功能与游客一致；前端导航、路由与管理组件按 Scope 显示。
- **统一 Casdoor 注册配置**：同一 `ryanliu` 组织内的应用统一开启注册、使用默认组 `ryanliu/normal-user`（组 ID）与 `Token group format = Name (group)`（存储值 `Name`）；移除仅允许单个用户登录的准入限制。

## [0.9.0] - 2026-12-19

### Changed

- **账号体系以 Casdoor 为中心（ADR-0030，BREAKING CHANGE）**：管理台登录采用 Casdoor OpenID Connect Authorization Code + PKCE（S256），回调由服务端建立不透明会话 Cookie；外部调用方使用 Casdoor access token（`Authorization: Bearer`），服务端按发现文档与 JWKS 校验签名、`iss`、`aud` 与 `exp`；操作员准入由 Casdoor 应用权限控制；注销走 RP-Initiated Logout 并接收 OIDC Back-Channel Logout 通知。开放平台提供 `OIDC_ISSUER`、`OIDC_CLIENT_ID`、`OIDC_CLIENT_SECRET` 三项配置，回调、注销回跳与 API resource 由 `PUBLIC_BASE_URL` 推导。
- **数据库迁移基线重置**：`server/migrations/versions/` 只保留基于当前模型生成的单一基线；生产升级需先备份数据库，再按本版本基线完成结构对齐。
- **删除 OpenAPI 破坏性检查**：移除 `oasdiff` 脚本、基线快照及本地与 CI 门禁调用；契约同步继续由服务端契约测试与网页端 OpenAPI 对账保证。

### Removed

- 移除旧版认证实现、管理接口、数据表、管理台页面及旧认证 ADR。

## [0.8.24] - 2026-12-17

### Changed

- **帧管线与读模型改造（ADR-0029）**：喷头上次使用改为读取 `door_last_usage` 读模型，消除热路径对段表的全表扫描；异步路径的数据库访问移出事件循环；帧处理完成即回执，调度重算按设备合并异步执行。重放旧帧按连接边界判定：`captured_at` 早于当前连接 `link.hello_ack` 时刻的帧只入历史与现态，不驱动调度器与电源即时动作。
- **下线语音播报、文字通知与楼层状态行**：移除服务端语音模块与 `/api/v1/voice/*`、`/voice/assets/{asset_id}.mp3` 接口及语音能力，移除 `status_line.update` 协议消息，删除三组相关的设备配置键；设备端对应播放、浮层与界面同步移除，网页端删除语音视图并收敛配置控件。既有调用方须停止使用上述接口、消息与配置键；`/api/v1/config/spec` 不再返回 `choices`，配置类型不再提供 `text`、`time`、`weekdays`。
- **删除失效设备配置键**：`command_dedup_max_count`、`bath_response_timeout_ms`、`cert_verify_wait_ms`、`home_timeout_ms` 的业务读取已由设备本地常量替代，服务端规格与设备端默认值一并移除；历史覆盖按未知键过滤忽略。

### Fixed

- **OTA 安装失败后恢复服务并上报真实结果**：安装脚本无论 `pm` 成败都执行一次 `am startservice`，同时检查退出码与 Error 输出；安装尝试锁记录旧版本恢复、新版本接管或服务启动失败，服务重启或回连后补报，失败按 `failed` 与 ERROR 日志上报。
- **OTA 安装结果判定与重推重置尝试**：安装脚本按 `pm` 整行 Success 决定是否启动服务；重推接口为设备与发布版本持久化递增 `rearm_epoch` 并随 `ota.manifest` 下发，设备仅清除对应版本的计数与退避锁。
- **服务器卡顿与重连循环根除（ADR-0029）**：事件循环不再执行同步 SQLite，设备 WS 心跳与帧回执恢复及时；重连积压的旧帧不再按已过点的判据补发结算，消除学号被「顶掉」的触发路径。部署时由 `migrate` 服务执行新增迁移并回填读模型。

### Removed

- 移除语音播报模块、相关 HTTP 操作、权限与原因码，四张语音表随迁移删除；移除文字通知与楼层状态行浮层。

## [0.8.23] - 2026-12-14

### Fixed

- **浴室 App 冷启动后回到首页**：进程不存在时 `am start` 主界面返回成功但界面不出现，自动化因此报 `device.home_unreachable`。拉起前先探测进程，进程已死或免费名单待生效时走 LAUNCHER 完整入口，进程存活时保留主界面快速入口。
- **进程探测不再匹配自身**：原探测命令的 `grep` 参数包含包名，输出恒非空，冷启动判断失效；改为读取 `ps` 输出并按命令名精确匹配主进程，排除 `:子进程`。

## [0.8.22] - 2026-12-13

### Changed

- **服务端迁移到 infra 平台**：入口改为平台 Caddy（`ntu-shower.ryanliu.cn`），部署由 webhook 触发 `deploy.sh`（按提交 SHA 与镜像 digest），数据目录为容器内 `/data`，容器用户与文件属主统一为 33:33，容器日志由主机 journald 收集。
- **入口限流移入应用**：按 Bearer 凭据（SHA-256 分桶）与客户端地址限流，登录端点按客户端地址单独一桶；常规口径为每秒 60 次且每分钟 1800 次，登录为每秒 5 次且每分钟 60 次，超限返回 `too-many-requests`（429）。
- **设备接入域名变更**：APK 构建期域名改为 `ntu-shower.ryanliu.cn`；旧域名在过渡期由旧机反代到新后端，设备全部升级后停用。
- **调试桥端口基址改为 15555**，可分配端口上限为 10 台。

### Fixed

- **调试桥端口段与发布段对齐**：第 11 台设备不再分配到主机没有映射的端口，超出时返回端口不可用。

## [0.8.21] - 2026-11-30

### Changed

- **服务端入口改为应用工厂**：`app.main:create_app --factory` 默认挂载 `webapp/dist`；只提供 API 时用 `app.main:create_api_app --factory`，服务端测试与前端开发不再依赖前端构建产物。
- **服务端模块与文件命名标准化**：模块包改为单数（`device`/`door`/`session`/`job`），`auth` 移入 `modules/`，审计中间件与保留任务移入 `infrastructure/`；持久化模型拆分；统一检索动词、校验函数、审计路由函数与配置单位，导入全部绝对化。
- **OpenAPI 契约命名标准化（BREAKING CHANGE）**：所有操作使用显式 `resource_action` operationId；响应模型按 `View`/`Result`/`Row`/`Request` 后缀统一；协议 schema 的 `$id` 改为仓库 raw URL。外部客户端需重新生成。
- **网页端结构标准化**：路由视图改为 `features/<feature>/views/*View.vue`，feature 组件进 `components/`，检视页纯函数进 `composables/`；全部 Pinia store 集中到 `stores/`；`TaskBoard` 改为 `JobsBoard`；概览样式回到 feature；API 类型全部取自 OpenAPI。
- **设备端包结构标准化**：`selfmanage` 改为 `maintenance`，`remote` 拆为 `bridge` 与 `capture`；`automation` 中的命令映射与幂等缓存移入 `commands`、遮盖层移入 `overlay`、浴室 App 维护移入 `maintenance`；条件判定移入 `conditions`；`core/log` 与 `core/logfile` 合并为 `core/logging`；`ShowerApp` 改为 `NtuShowerApplication`。`applicationId`、JNI 绑定与线协议不变。
- **网页管理台整体重写为 Vue 3 单页（ADR-0026）**：`server/webapp/` 新树（Vue 3 `<script setup>` + Vite + TypeScript strict + Pinia + vue-router + openapi-fetch），概览、设备、界面检视、配置、语音播报、发布、审计七类视图全部重写并逐状态验证；交互口径统一（操作结果走全局通知、进行中由按钮自身表达、长输出就地表内滚、工具型页全出血布局）；设计令牌以 GitHub 深色为基底，状态词与产品词严格对齐 ADR-0025。构建产物 `dist/` 由服务端托管在根路径，运行镜像多阶段构建中生成（node 段 digest 钉版）；缓存协商（静态 no-cache、API no-store）不变。
- **契约生成链换轨**：网页端接口类型改由 `protocol/openapi.json`（`tools.export_openapi` 导出，pytest 守应用一致）经 `npm run openapi` 生成 `src/api/schema.d.ts`（CI web job 重新生成对账）；`sync_contracts.py` 不再产出 `server/web/core/contract.js`。
- **门禁随代码迁移**：CI web job 与 `scripts/check.sh` 改跑 webapp 的 eslint + stylelint（令牌纪律）+ vitest（纯函数单测：节点树解析/搜索前缀、时间与字节换算、命令结果呈现）+ `npm run build`（含 vue-tsc）；dependabot 与 stale-terminology 扫描根同步指向 webapp。
- **静态门禁扩展**：服务端禁止相对导入并校验 ADR 索引；网页端强制类型与组件命名、分层依赖与循环导入；设备端以 Konsist 校验包分层。

### Fixed

- **未登记异常的 500 响应统一为 problem+json**：类型 `internal` 登记进 `/problems/internal`，不再是框架默认的 `{detail}`。
- **`server/.env.example` 的 OIDC 事务 Cookie 签名密钥说明与启动语义对齐**：留空即拒绝启动，不再声称会随机生成。
- **审计页挂载即取数**：原先只在筛选/刷新时加载，首屏误显示为空态；错误态补就地重试。
- **语音规则预览失败走通知**：原先静默吞错表现为点击无反应；空分段规则的预览按钮禁用并说明原因。
- **交互与文案统一**：错误通知与错误态文本统一「失败 · 」口径；四处复制到剪贴板统一「已复制/复制失败」反馈；延长服务按钮与结果文案对齐 ADR-0025 词表（生效中）；任务看板空态使用产品全称。
- **视觉令牌纪律**：stylelint 覆盖 Vue 内联样式块（补门禁缺口，抓出 2px 圆角、9px 字号）；孤立 3px 间距归一 4px 网格；状态块标题字重归档；顶栏设备选择器收缩补省略号；发布表空标记列补占位符。
- **登录后补当前设备档案**：登录不再依赖首屏装载时序；概览与顶栏只取当前设备档案，设备页进入时再取全量。修复访客登录后设备档案停在“正在加载…”、设备信息浮层为空的问题。
- **切设备重拉喷头现态**：顶栏切设备后在任意页面都会刷新门状态；在别的页面切完再回概览不再显示上一台设备的喷头数据，在线徽标同步更新。
- **界面检视改为按钮触发**：进入页面或切换设备不再自动截图与读树，恢复旧版的手动触发；忙碌态文案改为「截图中 / 读取中」并固定两个按钮宽度，点击时工具条不再重排。
- **审计页窄屏详情常驻**：窄屏由整页滚动改为上下两栏（表格在上、详情在下，各自内滚），详情不再需要滚到表格底部才能看到。
- **长列表页操作面板可见**：设备档案表限制高度并在表内滚动；语音规则列表在窄屏限高，编辑表单与命令面板不再被推到列表底部。

### Removed

- **旧零构建网页端 `server/web/` 整体移除**（ADR-0026 裁定不留过渡层）：同一时刻只有一份网页端；公开接口与消费方（小程序、flash-app、status-panel）不受影响。

## [0.8.20] - 2026-11-29

### Changed

- **控制台分访客/管理两种形态（前端门）**：地址公开，喷头状态是公开展示面——未登录访客与小程序、flash-app 消费同一批只读端点，访客可见概览的 KPI 与喷头卡片（实时推送照常），导航只渲染公开视图、深链到管理页一律落回概览；管理面（设备/界面检视/配置/语音播报/发布/审计全部视图，概览的拍照、分配/结算、后台任务面板，水控直控按钮，设备信息浮层入口）只在登录后存在：`body.guest` 由会话校准切换（HTML 默认带类，慢网下不闪现管理面），登录成功展开导航并装载运维档案，登出即回访客态。服务端公开接口不动（`/doors`、`/devices`、`/stream`、OTA 设备契约照旧），纯前端变更。

## [0.8.19] - 2026-11-29

### Changed

- **发布域重构：发布走显式闸门链**：上传的同步重活（APK 解析、哈希、落盘、注册、裁剪）整体移入 `service.publish_release` 并经线程池执行（此前在事件循环上阻塞），闸门顺序固定：体积上限 → APK 内容版本比对（既有根因闸门）→ **非 force 发布的 version_code 必须大于当前最大**——更小的版本号永远不会被任何设备拉取（`latest_for` 只认 `>`），登记它就是把死发布写进注册表，顺带堵死「同版本号换字节重发布」；→ **target 设备必须存在且未停用**——指向不存在/停用设备的发布静默永不生效，无效 id 原样列入 422 详情 → 落盘注册与按保留个数裁剪。新增问题类型 `release-version-not-increasing`、`release-target-invalid`，路由只做编排。
- **安装确认双语义显式化（BREAKING：表结构）**：`ota_release_installs` 加 `kind` 列（基线 schema 直接修订，生产以一次性脚本重建该表并回填，无增量迁移文件）——`installed` 是设备真实上报的安装事实，`suppressed` 是 force 发布的抑制标记（不是「装过」，是「别再推」）；0.8.14 之前旧口径补记的行（非 force 且版本小于设备自报值）按当日裁定口径删除，不保留真伪不可考的灰色类别。`is_installed`（force 防重装循环）对所有情形不变。审计页安装记录增加「种类」列并如实区分两者。
- **发布清单收回管理面（BREAKING：权限）**：`GET /api/v1/ota/releases` 从匿名公开改为 `ota:read`——它不是设备的消费面（设备走 manifest），公开面缩小一个端点；网页与发布脚本（Bearer）不受影响。
- **rearm 仅对 force 发布有效（BREAKING：行为）**：普通发布靠 version_code 判定要不要推，删它的确认行不改变任何行为，是假操作——显式 422 `release-not-force`；网页「重新推送」按钮只在强制发布的行上出现，文案改「清除安装确认」。

## [0.8.18] - 2026-11-24

### Fixed

- **设备关机时建立的 hold 意图现在可以离线取消**：`hold_offset_s` 为空的意图尚未拨钟、没有要写回的偏置，`POST /resume` 此前仍去写设备墙钟，离线必然失败并返回 `resumed=false`——界面把它显示成「设备未在延长中，无需恢复」，看板却继续显示 hold，两处互相矛盾。恢复对未施加意图改为只清状态、不发任何命令（离线亦然）；布防已写入而拨钟未完成的意图仍拒绝取消，清状态会把整夜覆盖布防留在 MCU 上（`arming_deadline` 在布防写入时即落库，作为该状态的唯一标记）；这类意图若在拨钟前跨过 close，对账器也不再静默清除，保留到布防截止后再作废。概览对未施加的意图显示「待生效」，不再显示尚未成立的「恢复时刻未到」。

### Changed

- **产品名「今晚延长」更名为「今晚延长服务」**：原名只说“延长”，没有说清延长的是什么；新名与配置组「延长服务时间」、错误标题「今晚延长服务已停用」同词源。界面状态统一为「生效中 / 待生效」，确认框与后台任务文案不再出现 close、hold、对账器等内部词；历史 CHANGELOG 条目保留当时名称。
- **hold 状态收口为三态 `pending / arming / applied`**：`HoldStatus` 新增派生字段 `state` 与 `resume_at`（恢复时刻 = 施加时刻 + 偏移），看板与设备页不再各自用 `hold_offset_s` 是否为空推断状态。设备页显示 hold 现状与来源，生效中另显恢复时刻与 MCU 布防截止，按钮文案随状态变化；Flash App 同步以四态（本机 `NONE` + 服务端三态）驱动状态卡边框与提示文案。
- **`POST /resume` 改为管理动作风格（BREAKING CHANGE）**：成功族返回 `ResumeResult {previous_state, outcome, clock_restored}`，`outcome` 为 `resumed / cancelled / not-holding`；失败一律 problem+json：正在施加 `409 hold-applying`、布防半施加 `409 hold-arming-pending`（两者带 `Retry-After`）、事实缺失 `409 hold-facts-missing`、设备离线 `409 device-offline`、设备超时 `504 device-timeout`、设备命令失败 `502 device-command-failed`。`PowerActionResult` 与 `reason` 字符串移除。路径版本不变，服务端与 Flash App 同版本发布。
- **0 点附近与 hold 期间的防误操作**：设备离线时点「今晚延长服务」的确认框明确说明只能预约下一次生效窗口、无法立即开机；hold 存在时（含尚未施加的意图），服务端拒绝 `clock.set`、`restart-bath`、`reboot`（409 `hold-active`）——三者都会平移 MCU 截止或让 App/SmdtService 按偏置钟面重布，只能先恢复常规计划或走调试终端（取消尚未施加的意图不发命令；已生效的恢复会先写回墙钟）。
- **`POST /hold` 的拒绝统一为 problem+json 的 409**：设备已停用 `device-retired`、延长服务停用 `hold-disabled`，不再混用 `422 validation-failed`；与 `POST /resume`、管理动作的错误语义保持一致。

## [0.8.17] - 2026-11-23

### Changed

- **浴室 App 参数按设备取值（per-device maxbatchtime）**：各楼浴室 App 配置不同（2026-11-23 体检：六楼占用上限 30 分钟、其余 20 分钟），段长上限、盲区划断与会话续期阈值此前写死 1200 秒——六楼的段长真伪全靠交叉校验硬扛、会话续期提前 11 分钟结算。设备端 `PowerFacts` 重构为 `BathAppFacts`（同一份 data.xml 一次 root 读取：电源计划 + maxbatchtime/maxinspacetime/maxbatchspacetime 三阈值，阈值键为属性形态），`device.status` 契约增三键（缺报可过，服务端回退默认 1200/300/300）；服务端 devices 表增三列（基线 schema 直接修订，生产以一次性脚本加列，无增量迁移文件）、facts 改 NamedTuple 六项，caps 由组合根从 facts 换算传入 doors/sessions（上行合同不破坏）；会话续期阈值 = 设备占用上限 − 60 秒（JobSpec 存提前量而非定值，六楼自动 1740、其余 1140 零变化），job_runs.threshold_s 记录实际按设备值。

## [0.8.16] - 2026-11-23

### Fixed

- **段长的 AB 交叉校验补上分歧处置**：`_close_segment` 的"平移不一致"分支此前无条件采信设备轴差且无上界——2026-11-22 生产实证：OTA 重启把无 RTC 的设备送回出厂钟面（恰为整点 22:00），段内钟跳让设备轴差带上整个跳变量（7331 秒 vs 观测 257 秒）被原样入库。分歧只有两种来历：段内钟跳（A 带跳变量，小时级）或观测起点偏小（帧延迟，秒级）——代价悬殊，分歧时退回观测。统一后两路合一（一致→设备轴差，分歧→观测，观测越物理上限→截断）。ADR-0003 补记修订；存量 4 行损坏段记录同步订正。

## [0.8.15] - 2026-11-23

### Fixed

- **手动恢复不再冒充后台任务**：运维经 API 的 `POST /resume` 此前与后台对账的自动恢复写同一条 job_runs 记录，后台任务审计页分不出"是自动化做的还是人做的"。resume 以 origin 区分调用方：自动恢复照旧记入 job_runs（后台任务审计的本体），手动恢复只在接口调用与命令流水里留审计行（POST /resume 与由此下发的 clock.set），stdout 留日志。

## [0.8.14] - 2026-11-23

### Changed

- **安装确认如实化**（业主裁定）：设备上报版本时不再把所有 ≤ 该版本的未确认发布补记为"已安装"——此前补记的 applied_at 是上报时刻而非真实安装时刻（页面上每台设备同秒出现多个版本的记录即由此而来）。现在只记真实上报的版本；更早的 force 发布仍补抑制标记（防无限重推，不入伪造安装事实）。存量伪造行已从生产库清理。
- **审计页列优化**：命令流水新增参数摘要列（`k=v` 平铺截断，完整原文在详情面板）；后台任务的空动作显示占位符（此前 power 行动作列空白，与其他空值列的 — 不一致）。

## [0.8.13] - 2026-11-23

### Fixed

- **空串设备过滤归一为"全队"**：审计页以空串表达"全部设备"，0.8.12 的 fleet 端点误把它当成过滤器返回空表——页面上看不到任何链路事件。device_scope_filter 统一归一空串与缺省（下游只面对一种"无过滤"形状）。
- **/audit/commands、/audit/job-runs、/ota/installs 补接 device_scope_filter**：0.8.12 提交信息声称"同批接入"而实际遗漏（汇报失实，已纠正）——这三个全队端点此前对设备作用域凭据无过滤读全队不设防。

## [0.8.12] - 2026-11-23

### Changed

- **链路历史全队化并标注设备**：新增 `GET /api/v1/devices/link-events`（全队或按 device_id 过滤，行内 device_id 回答"是哪台设备"），取代按设备的 `/devices/{id}/link-events`——审计页的链路历史此前无视页内设备过滤、固定显示某台设备且不标设备名。审计页与其他四类一致走页内过滤，表格新增设备列。全队读取型端点的对象级边界以 `device_scope_filter` 统一判定：过滤设备须在作用域内，无过滤读全队须持通配作用域（/audit/commands、/audit/job-runs、/ota/installs 同批接入）。

### Fixed

- **部署关闭的 1001 提前到 uvicorn 收尾之前**（0.8.8 修复的更正）：uvicorn 的 shutdown 先对全部连接发 1012、之后才进 lifespan——lifespan 里的发码永远晚于它（2026-11-22 生产实证：设备在部署重启时仍记录 "Code 1012 is reserved"）。部署入口改为 `app/serve.py` 的 `uvicorn.Server` 子类，在 shutdown 最前向全部设备发 1001（Going Away）再交还 uvicorn；关闭码单源化到 core.protocol（消除 main 与 gateway 的重复定义）。

## [0.8.11] - 2026-11-22

### Added

- **今晚延长补纯读端点 `GET /api/v1/devices/{device_id}/hold`**：状态读取此前只能借看板全量（`jobs:read`）或 POST 幂等响应（`devices:write`），缺单台纯读出口。读语义配 `devices:read` + device_scope_guard，形状与派生判据同源（与看板 holds 列表逐字段一致）；未建立意图时 404 problem+json。

## [0.8.10] - 2026-11-22

### Changed

- **网页端收敛为单一界面**：删除新版 React/TS 界面，零构建单页复位为唯一界面（挂根路径，`/legacy/` 前缀随之消失）。两套界面并存的维护成本清零：每页双份实现、双 URL 对账钉、双 CI 门、Dockerfile 的 node 构建段。功能等价——八个功能视图一一对应，登录态由服务端会话承载；网页端工具链自持（devDependencies 仅 eslint/stylelint）；未知路径统一回 problem+json，接口错误不再有 HTML 分叉。

## [0.8.9] - 2026-11-22

### Removed

- **door_snapshots 原始帧表删除**（ADR-0003 后记）：原始层自 v2 数据层上线起没有任何生产读者——派生四表（现态、状态迁移、会话、段）完整覆盖全部业务信息，207MB（全库 66%）的原始帧是纯成本。回执语义相应改为「收到 ack ⇔ 帧已受理」：派生失败在 service 内部止住并照常返回 ok，漏掉的边沿由下一帧 diff 补上，网关据此扣回执的路径一并删除。迁移基线同步改为 20 张表（生产库已先行 DROP，本次部署无迁移动作）；v1 时代的核对工具（audit_timeline、find_out_of_hours，只认旧系统单数表名）随原始层叙事一并移除。

### Changed

- **覆盖率门强化为真拦截**：`fail_under = 96` 之前只让报告打印一行 FAIL，pytest 与 CI 的退出码不受影响——门等于不存在（0.8.8 的 CI 在 95.80% 下仍然绿）。addopts 与 CI 命令显式加 `--cov-fail-under=96`，不足即失败。覆盖率缺口本身（errors.py 的 http.unhandled、status_line 的 tick 失败分支等错误分支）以真实行为测试补齐，恢复到 96.6% 以上。

### Fixed

- **alembic 的 fileConfig 不再殃及应用 logger**：stdlib 的 `fileConfig` 默认 `disable_existing_loggers=True`，alembic 运行时把此刻已存在的 logger 全部置 disabled——应用 logger（导入时创建）被殃及后，同进程内后续日志全部静默（测试并行 worker 的偶发丢日志由此而来）。env.py 显式传 `disable_existing_loggers=False`。

## [0.8.8] - 2026-11-22

### Changed

- **部署关闭发 1001 而非 uvicorn 默认 1012**：uvicorn 优雅关闭时对 WS 发 close code 1012（Service Restart），但 RFC 6455 §7.4.1 明确 1012 保留给基础设施、应用不得发送；OkHttp 正确抛 ProtocolException 拒收——设备看到的是协议错误而非部署断开。lifespan 关闭时先向全部在线设备发 1001（Going Away）。
- **校园网静默断连三层修复**（生产实锤：`connection open` = 2 / `connection closed` = 0，服务端从未感知到任何断连）：校园网 NAT/防火墙静默丢弃 TCP 连接（不发 FIN/RST），服务端 `receive_text()` 永远阻塞——处理协程变僵尸（finally 不跑、offline 不记、device-disconnected 不写）。修复：① 重连时关闭被顶替的旧 WS，旧协程的 `receive_text()` 当场解除阻塞、finally 正常收尾；② 锚点 ping 循环发失败时主动关闭 WS，设备关机或断网（无重连）时服务端也能感知断开；③ 设备端 `classifyFailure` 附带异常消息（截取 120 字符），排障能看到 OkHttp 的具体原因而非只有类名。
- **基础设施迁移**：`/etc/ntu-shower/` 与 `/etc/status-panel/` 不再存在——env_file 与 litestream.yml 迁入部署目录（env 600 gitignored，litestream.yml 版本化），compose 引用改相对路径，与 infra 仓库 README 的纪律声明对齐（`/etc` 只保留主机级系统配置）。xyp-license 为主机级 PHP 应用（非容器），`/etc/xyp-license/` 按 FHS 保留。
- 逐文件复读清理两处半成品残留：gateway/routes.py 的 PING_INTERVAL_S 注释叠放（锚点收敛时旧注释没删净）；bridge/routes.py 的 `_read_bridge_timeouts` 透传函数（配置收编为常量后存在理由消失，还挂着不必要的 `run_in_threadpool`）。
- **跨面 URL 对账入测试门**（`tests/test_web_apis.py` 三钉）：web 两套界面引用的全部取数 URL 与 openapi 逐条对账、audit/{kind} 的 kind 词表单独钉住——漏一个 404 即在测试阶段当场红，不再依赖生产现场发现。

## [0.8.7] - 2026-11-22

### Changed

- **迁移链重置为单一基准**：全部历史增量迁移（initial schema、power hold、列更名、审计标准化）删除，从当前模型自动生成一份干净的 baseline（21 张表一次建齐，与 metadata 逐字节一致）。此后结构变更只在基准上生成增量。审计两表（api_calls/job_runs）为滚动窗口数据随旧表弃用，不写兼容搬运；生产切换经一次性结转脚本（用完即删）完成业务数据迁移。
- **审计按官方标准逐条对账修订**（OWASP Logging Cheat Sheet / NIST SP 800-92 / OpenTelemetry Logs Data Model / W3C Trace Context，官方现文核实，ADR-0014 修订）：自创项清零——api_calls 删 kind 列（网关生命周期行的唯一出处是 device_link_events）与 device_id 列（从路径或查询串推断设备属自创关联，调用审计只记录请求本身）；actor_kind 词表按现行通道收敛为 device/anonymous/token/session；job_runs 的 door_no/cert_no 改可空，0/空串哨兵占位废除，旧行哨兵值改写 NULL；stdout 日志字段名换 OTel 官方键（timestamp/severity_text/body/event_name/attributes/exception.stacktrace/resource.service.name）；X-Problem-Type 自创响应头删除，problem 的 type 与 detail 改从 RFC 9457 响应体官方字段读取。
- **历史可见性补齐**（管理面板此前只覆盖三类）：设备上下线历史（`GET /devices/{id}/link-events`）、日志上送历史（`GET /devices/{id}/logs/history`）、OTA 安装记录（`GET /ota/installs`，新 ota:read 作用域）三个只读出口新增，web 两套审计面板补齐安装与链路两类。

## [0.8.6] - 2026-11-22

### Changed

- **凌晨晚关门（close 早于 open 且已越过午夜+10）的恢复时刻改为 close + 10 分钟**：此前统一按「午夜后 10 分钟」现算，该场景会形成近一整天的跳变；恢复时刻必须落在被跳过的 close 之后，午夜+10 在此刻已是过去。常规夜（含 close ≤ 00:10 的跨午夜触发）语义不变。
- **OTA 自安装的重启掉线不再误报「布防可能未生效」**：设备上报 `ota.progress`/`installing` 后的进程重启掉线是预期表现，gateway 将该时刻通知电源计划并形成 300 秒宽限窗，宽限内的掉线豁免 `hold-failed` 留痕；宽限外恢复正常告警。
- 旧版与兼容残留清理：设备端删除旧播报缓存目录（`/sdcard/ntu-shower/voice`）的升级清理逻辑（0.8.4 起各设备启动时已执行）；web-legacy 剪贴板删除「选中让手动复制」的降级分支（生产 https 安全上下文下 clipboard API 恒可用，统一失败出口）。

## [0.8.5] - 2026-11-22

### Changed

- **今晚延长（hold）改为整夜覆盖布防**：断电目标 = 次日 auto_close_time（`power.schedule` 新参数 `off_day_offset=1`），设备带偏置运行到清晨、次日 auto_open_time 照常上电——取代 0.8.3 的「恢复时刻+余量」短延长（午夜后 20 分钟即断电）；「今晚延长」的业务意图就是整夜不关机（ADR-0025 修订）。短延长的实证缺陷（偏置存续期内校正回退偏置，真实断电时刻从布防目标漂移）随「截止恒在钟面之外」一并消失。
- **恢复补写准一步**：恢复时刻的恢复先把墙钟写回真实轴（无条件执行，不依赖 time_sync 开关——偏置不写回则下一晚的恢复时刻算术即被破坏），再清 hold 列；写准失败（离线、上报事实缺失）hold 保持、下一轮重试。取代 0.8.3 的恢复零命令设计。恢复时刻前的手动恢复是尽力取消：先写准、再重布「真实此刻 + 1.5 分钟」的更早截止。
- 命名随语义更名：`lease_deadline` 列更名 `arming_deadline`（纯更名迁移），自创词清零——「落点」→恢复时刻、「park」→pending、「放回」→重分配；web 两套界面的 hold 文案与「MCU 布防截止」展示同步。
- 网关 app 层 link.ping 降频为纯锚点载体（300 秒），判活唯一实现在 WS 协议层（设备 OkHttp pingInterval 30 秒 / 服务端 uvicorn 默认 20 秒）；OTA manifest 轮询降频到 6 小时（推送为主通道，安装以手动推送为常态）。
- 设备端 `McuPowerSchedule` 支持断电目标的日偏移换算（总延时不足时如实拒绝的 0 延时守卫不变）。

### Fixed

- 事故时间线用例按整夜覆盖语义重写；新增两个边界用例：午夜后请求的 hold 意图跨日存活到今晚触发窗（以建立时刻之后第一次到来的 close 为界）、已施加后再点延长幂等且不下发任何命令。

## [0.8.4] - 2026-11-21

### Changed

- **两端基础代码按 14 个功能方面完成全面重写**（协议契约、持久化基座、时间、安全网络栈、身份与链路、命令通道、电源设备端、配置、审计、采集、OTA、外设、组合根、web），行为语义由既有测试钉住。要点：
  - 消息类型单源化到 protocol/schema（生成两端登记表）；config.ack → config.update_ack、ota.upgrade_available → ota.update_available 按行业用词改名。
  - session_scope 的引擎按 URL 单例缓存（SQLAlchemy 官方模型：进程内创建一次）。
  - 设备端跨端时刻统一到服务端时间轴（信封 ts、日志 ts、落盘配置时刻均取 ServerClock）；ServerClock 锚点改单引用整体交换，消除并发交错下的负增量。
  - TLS 信任面收窄到单一根（ISRG Root X2，生产链实测单根可达）；DNS 事务 ID 换安全随机源；明文 URL 禁入运行时代码并入 semgrep 门禁。
  - 链路心跳三层收敛两层：设备侧判活移交 OkHttp pingInterval（WS 协议层），设备自发 ping 删除；关闭码按 RFC 6455 私用段分工（1008 凭据无效重注册、4403 设备停用停机）。
  - 命令传输层锁等待换标准 wait_for（3.12 起官方重实现）；审计路径收敛两条；维护通道执行前判过期。
  - MCU 写入器按受控实验定论重写：最后写入唯一生效、0 延时在唯一入口拒绝（无立即语义）、enable 固定 3；写钟配对语义对齐单次布防（ADR-0025）。
  - 采集中间件迁纯 ASGI（Starlette 官方推荐形态）；traceparent 按 W3C 规范收紧（小写、拒全零、拒 version ff）。
  - 网关单进程前提写入 Dockerfile；配置登记表自描述对齐实际（归档默认开、四份名单）。
  - 全部注释按正式书面语言标准重述；emoji 全项目禁用并入 semgrep 门禁。

## [0.8.3] - 2026-11-21

### Fixed

- **今晚延长（hold）的断电截止少算一个偏移量**：预补偿布防写在拨钟之前（此刻墙钟=真实轴），拨钟把墙钟推前 offset_s，而 MCU 的钟面检查按拨后钟面走——截止实际在 apply+租期（00:02）到点，而非落点+租期（00:20）。2026-11-21 事故：六台 hold 后在 00:00–00:02 集体断电。公式改为「表盘此刻 + 2×偏移 + 余量」。
- **hold 的恢复判定改为落点**（施加时刻+偏移）：旧判定在被跳过的 close（23:58）一过就恢复，比落点早 12 分钟——延长的全部意义就是越过 close。恢复改为**零命令**：不动钟面，写回由 following_schedule 的自动校时承担，其重布按营业时段判定（过 close 不重布，否则延长被变成 24 小时）；恢复重布按事实换算出 0 分钟延时是当晚集体断电的直接一环。
- 拨钟写准后作废旧钟偏差（`device_clock.forget`）：拨钟后 30 秒内的续租/校正按旧轴换算会把截止布错轴（当晚 3F 的续租布到了次日 00:02）。
- 触发窗外的 hold 意图先 park：此前 00:05 的误点会以「下一个 close」为界把服务延长到次日 00:10，等于 24 小时营业。
- 布防在位、落点未到而设备掉线：留痕一次（布防可能被 MCU 静默丢弃，漏报会让延长无声失效）。

### Changed

- hold 的 MCU 布防从滚动租约（每 2 分钟续写「表盘此刻+租期」）改为**一次布防承担整晚**：滚动续写的截止可能不晚于已在位的那个，与 MCU 的钟面检查语义冲突。服务端消失截止照常到点——到点断电正是期望终态，无需另设失效安全窗口。
- resume 端点不再要求设备在线（409 移除）：恢复只清状态，离线同样可恢复。
- 事故时间线以用例钉死：用当晚真实参数（close 23:58、23:51:44 点击）逐 tick 重演，断电截止必须落在落点+余量、恢复零命令、恢复后的校正不重布。

## [0.8.2] - 2026-11-20

### Changed

- 计划事实的读取时机收敛到**连接建立时**（含重连与服务重启后的首次连接），60 秒看门狗 tick 不再读文件：平台计划一天至多变一次，1440 次/天的轮询没有收益；连接存续期间的变更由下一次重连或次日开机刷新。

### Fixed

- 设备计划事实改为读浴室 App 自己的 `data.xml`（`autoopentime` / `autoclosetime`，与 App 启动时装载并交给 smdt 布防的是同一份值），不再读 `/sdcard/datalook/log/Params_*.txt` 下载日志：日志只是副本、会被 `logExpiredDate` 清理，且 0.8.1 的 `rootRead` 把路径当命令下发，shell 去执行那个 `.txt`，退出码非 0 后按缺失处理——`device.status` 始终缺报。读取统一走 `cat '<path>'`（与 `WaterTargetReader` 读 waterList 同一写法），用例钉住命令形状与键名。0.8.1 发布时设备已断电，缺陷未在真机暴露。

## [0.8.1] - 2026-11-20

### Fixed

- 设备端计划事实上报不出（125 引入）：浴室 App 参数文件 `Params_*` 属 `root:battery`，agent 进程直读拿不到内容，`device.status` 因此始终缺报——改经 root shell 列目录与读文件（与 DoorSnapshotReader 读 bath.db 同一前提）。facts 落库后校时、hold 与语音时区按既有对账链路自愈，无需服务端变更。

## [0.8.0] - 2026-11-20

### Added

- **电源计划域（power）重写**：设备经 `device.status` 帧自报平台开关机计划与本机时区（读浴室 App 参数文件，V8 autoCloseTime/autoOpenTime），服务端不再持有任何时刻配置——`power_off_at` / `power_on_at` / `server_zone_offset_minutes` 三个配置键删除，平台改计划无需服务端改动。延长服务改写为 hold（恒温器行业语义）：影子行状态 + 30 秒对账 + MCU 租约（2 分钟续期/10 分钟租期，失效安全）；写钟一律绝对钟面 step（chrony makestep），禁止增量拨。设备页新增「今晚延长」「恢复计划」按钮（hold/resume 端点）。删除 `modules/extend_hours` 过程式拨钟状态机、`shift_clock_skew` 与 job_runs 词表外的全部旧词汇（shift/restore/clock-moved 等终局值）。迁移重建 `job_runs` 词表 CHECK 并清理二楼残留拨钟态；测试建库改走 alembic（与生产同源），迁移词表漂移由用例逐值 INSERT 钉死。行业参照与事故背景见 ADR-0024。

### Added

- 安全政策（`SECURITY.md`）：漏洞报告渠道（GitHub 私密漏洞报告）、确认时限、支持范围与设计立场；内部威胁模型仍归 `docs/security.md`，两份职责分离互相链接。
- Issue 模板（`.github/ISSUE_TEMPLATE/`）：缺陷报告表单与分类入口；漏洞一律走安全政策渠道，不走公开 Issue。

### Changed

- CI 公开化前置加固：每个 job 全部声明 `timeout-minutes`（挂起按额定分钟计费，不再烧 GitHub 6 小时全局上限）；全部 checkout `persist-credentials: false`；semgrep 两步并入 server job；Dependabot 自动合并改官方 `gh pr merge --auto` 单步；main 推送跳过 ci（同一提交已在 PR 全量验证，main 由 build→deploy 链守卫）。
- 全部文案去 emoji：文档、注释与界面提示的装饰性符号删去（功能性键盘字形与占位符不在禁列）。
- 协议 schema 的 `$id`/`$ref` 文档 URI 换用 RFC 2606 保留域 `example.com`（占位符尖括号不是 RFC 3986 合法 URI 字符；`$id` 是静态文档 URI，不是部署期配置值）。
- ACR 镜像仓库与命名空间改经仓库 secrets 传入（`ACR_REGISTRY` / `ACR_NAMESPACE`），共享构建 workflow 对空值回退合法 local 名——公开后 fork PR 拿不到 secrets 也能完成 build-only 校验。

### Fixed

- 历史重写期 `docker.yml` 的镜像引用被字面占位符化，构建链以 invalid tag 失效——随上一条 secrets 化恢复，build→deploy 链全绿。
- 快速开始补 `alembic upgrade head`：fresh 库直接 uvicorn 启动即崩（lifespan 的未完成命令收尾查询先于 schema 存在），README 与 CONTRIBUTING 已按实测路径修正。
- 0.7.5 配置面精简的收尾：注释与文档里指向已删配置键的引用全部改指现存常量（runbook 语音与桥接排查段、ADR-0007/0012/0013 按现行行为修订、两端代码注释、测试样例键）；遮盖层与崩溃守护钉死后的恒真开关与解析兜底按「不兜底」移除，行为零变化。
- 设备页「已运行」误用钟偏差渲染（0.7.3 重写引入）：改为从开机时刻推算真实运行时长。

### Security

- 现行树生产标识占位符化：compose 镜像仓库、nginx 域名与证书路径、发布脚本默认域、`gradle.properties.example` 服务域名、`bridge_ssh_target` 默认值、全部测试样例学号（2026 段 → 9999 段合成值）；部署侧真实值由服务器私有配置持有。

## [0.7.5] - 2026-11-17

### Changed

- **配置面精简**：86 键 → 47 键、24 组 → 12 组（生产实测 52 键从未被改动）。删诊断调参 10、一次性基建 11、遮罩 5、守护 4、未用布局 5、桥接超时 3、后台任务阈值 7（`renew_wait_threshold_s` 270、`renew_session_threshold_s` 1140、自动结算暂停 90 等钉为消费模块常量，取值均有物理出处）；`bridge_ssh_target` 移入部署侧 `.env`（与镜像仓库同类：部署期事实不是运维旋钮）；`notice_enabled` 保留（业主设置的关闭状态，不改语义）。所有删除值 = 现行默认值，生产行为仅两处可见：`auto_settle` 暂停结算阈值 60 → 90（真实 63 秒回归案例留余量）、`bath_db_archive_enabled` 默认开（自愈即默认）。
- **配置修订号语义闭环**（AWS Shadow version 同型）：设备端拒应用 ≤ 已应用修订号的 config.update（乱序守卫）；服务端校验 config.ack 回执的修订号与推送一致，不符按失败处理并留 WARNING。
- **配置页覆盖可见性**：设备视图按 scope 过滤（服务端键不再渲染为存不了值的空输入）、被覆盖键显示「已覆盖」徽标与「恢复全局」按钮、修订号真实显示；设备清单改走统一 api client。

### Fixed

- 快速开始补 `alembic upgrade head`：fresh 库直接 uvicorn 启动即崩（lifespan 的未完成命令收尾查询先于 schema 存在），README 与 CONTRIBUTING 已按实测路径修正。

## [0.7.4] - 2026-11-15

### Changed

- 协议帧 `session.command` / `session.command_result` 更名 `device.command` / `device.command_result`：24 种设备操作里只有 2 种与 session 有关，session 一词无语义；与 `device.log_upload` 统一设备域 namespace（帧内 `action` 字段取值不变，连接侧零配置改动）。
- 失败码 `door.no_occupied` → `door.unoccupied`（语法规范化）。两端契约生成物同步重生成，versionCode 122 → 123，全部设备经 OTA 自动升级。

## [0.7.3] - 2026-11-15

### Added

- **管理端全部重写**：Vite 8 + React 19 + TypeScript + HeroUI 3.2.7（毛玻璃暗色设计体系）+ TanStack Query + React Router history 模式；9 视图全功能；TS 契约类型对账；Vitest 冒烟；ESLint 10 + typescript-eslint 8 接入门禁与 CI web job。
- **HTTP 契约重排（12 处）**：单设备资源 `GET /devices/{id}` 取代 `/devices/runtime`；集合重排 `PATCH /devices` 取代 `PUT /devices/order`；动作端点扁平化（clock-set / restart-app / restart-bath / ui-dump / ui-touch / ui-key / ui-input）；`water/status` 改 GET `water-status`；ota rearm 目标设备入请求体。
- **SPA fallback**：非 API 未登记路径回应用入口（history 路由刷新）；API/网关/OTA/健康检查前缀保持 problem+json 404。

### Removed

- 旧前端（零构建 JS）与配套门禁三件套（test_web_layout / test_web_api_surface / test_water_terms），由 TS 严格类型 + eslint + vitest 承接。

## [0.7.2] - 2026-11-15

### Added

- **对外业务调用**：外部系统凭最小权限 access token 调用分配/结算/拍照（`sessions:write` / `devices:photo` × 设备作用域）；`/openapi.json` 渲染 securitySchemes 与每操作 scopes，即对接文档。

### Changed

- **权限模型**：动作权限采用 `resource:action` scopes 字典（`*` 通配）；守卫走 FastAPI 官方 SecurityScopes，失败码对齐 RFC 6750（`invalid-token` / `insufficient-scope`）。
- **会话生命周期**：12 小时固定过期改为 30 天滑动 + 90 天绝对（OWASP Session CS），管理台不再每天重登。
- **限速按调用方分桶**：持凭据按凭据一桶、匿名按 IP 一桶，登录端点专用桶；`/docs` `/redoc` 调试面关闭。

### Security

- 登录限速、按凭据分桶限速（OWASP API4）、调试面关闭（OWASP API8）。

## [0.7.1] - 2026-11-14

### Changed

- **设备域表归位**：设备相关 6 张表集中到 `models/device.py`（devices/credentials/
  configs/logs/link_events/clock_shifts），`clock_shifts` 更名 `device_clock_shifts`
  （设备表统一 `device_` 前缀）；`identity.py` 仅剩 Principal，`settings.py` 仅剩
  AppSettings；`persistence/device_credentials.py` 并入 `devices.py`。
- **凭据无过期语义**：`device_credentials.expires_at` 列删除（生命周期=签发→吊销，
  enroll 轮换即吊销重发，无"到点失效"第三态）；authenticate 不再收 now 参数。
- **保留期声明=实现**：清理任务从 2 张表扩到 6 张——api_calls/command_audits 90 天
  （可配）、job_runs 180 天、device_link_events 90 天、door_snapshots 30 天、
  voice_deliveries 90 天（天数与各表 docstring 声明一致，
  tests/test_retention.py 钉住）；device_logs 声明修正为实际机制（每设备每类滚 5 份）。
- **索引整备**：删 3 个被复合索引覆盖的冗余单列（door_states/door_snapshots/
  usage_sessions 的 device_id）与 4 个无消费者索引（devices.last_seen_at、
  api_calls.trace_id、usage_sessions.ended_at、voice_deliveries 的两个）；补
  ota_release_installs.device_id 单列索引；`api_calls.kind` 闭集枚举化
  （ApiCallKind，http/gateway）。
- 看板信封键与前端消费统一 `jobs` 词根（#59 遗留的 `row.task` 静默 bug 一并修复）。

### Changed

- **设备双 ID 消灭**（业主裁定：全库实体标识统一，外键 `device_id` int 与业务键
  `device_id` str 同名异型的唯一漂移根除）：`devices` 表主键直接采用设备业务键
  （ANDROID_ID，ADR-0008 的设备身份），12 张子表外键改 str 直引；审计三表
  （api_calls/command_audits/job_runs）与 voice_deliveries 的 `device_id` 改为
  无外键的业务键留底（审计事实不因设备除档失联），`device_key` 冗余列全部删除；
  persistence 层 `_device_pk` 换算层整片移除。对外契约（API 字段、协议 payload、
  三端代码）**零改动**——`device_id` 名称与值不变。未登记设备的状态/配置写入由
  外键当场拒绝（原静默跳过），存储层落不变量。迁移为基线再重置 + 一次性脚本
  （子表 int→str 经 join 值改写，仓库外，用后即删）。

### Changed

- 后台任务域全链更名为 **jobs**（业主裁定全新重写式整改，旧名不作为锚点）：模块
  `tasks`→`jobs`、接口 `/api/v1/jobs/status`、数据库表 `background_task_runs`→`job_runs`
  （列 `feature`→`task`→`job`）、日志事件 `background-task.*`→`job.*`、审计端点
  `/audit/job-runs`、契约模型 `Job*`、管理台字段与页签。迁移方式为**基线重置**：
  迁移链回归单一初始 schema（与模型零漂移），生产库由一次性脚本原地改名并盖版本戳
  （脚本用后即删，不进仓库）；旧迁移链（含 task 中间态）不再保留。
- 名单读取函数 `roster`→`students_of`、看板字段 `roster`→`students_count`、事件
  `roster-changed`→`students-changed`：roster/students 双词并存指同一份名单，统一到
  `students` 词根（freelist 对外契约已在用）；配置键 `*_students` 不动。
- 看板响应模型 BaseModel→TypedDict，对齐项目"响应用 TypedDict、请求用 Pydantic"分工。

### Added

- import-linter 契约扩到 5 条：业务模块全族禁环（acyclic_siblings）、核心层零向上依赖、
  持久化层禁业务模块整包、持久化层禁认证层，加上原有两条——分层纪律全部机器化。
- 网关对入站帧校验协议版本：hello 与会话帧的 `v` 不符回 `proto.version_mismatch` 并断开
  （RFC 6455 1002），信封版本字段首次有了运行时语义。
- CI server job 补 ESLint 门禁（与本地 check.sh 同参）：全仓唯一"本地有门、CI 无门"的检查补齐。

### Changed

- 破除 config↔sessions↔devices 三个包级循环依赖：命令传输下沉 `devices/actions.py`、
  会话领域入口下沉 `sessions/service.py`、设备在线守卫落到 `access.dependencies`、
  共享形状 `CommandOutcome` 上移 `app/contracts.py`、配置推送改依赖倒置
  （`config/notifier` 通知槽 + `main.py` 组合根装配）。
- `core/audit.py` 按归属拆分：采集与装配 → `app/audit_middleware.py`，存储 →
  `persistence/api_calls.py`；令牌工具从 auth 下沉 `core/tokens.py`。
- `semgrep` 文档引用规则封堵三种真实逃逸形态（裸文件名、反引号分隔、书名号章节、行号），
  现存文档清单补全。
- 语音素材上传只接受 **44.1kHz 单声道 MP3**（设备端拼流的硬性要求），时长/采样率/声道
  由 mutagen 校验；服务端不再转码，ffmpeg 与 ffprobe 移出运行时镜像（其静态层约占镜像
  六成），转换收敛到上传方（`ffmpeg -i in.wav -ac 1 -ar 44100 -b:a 128k out.mp3`）。
  `GET /voice/status` 不再返回 `ffmpeg_available` 字段。

### Removed

- 后台任务命名全链统一为 task（此前 task/feature/「服务端业务」三词并存）：判据表
  FeatureSpec/FEATURES→TaskSpec/TASKS、`background_task_runs.feature` 列改名 `task`
  （迁移，列值不变）、看板响应字段与配置页页签同步；接口收敛为 `/api/v1/tasks/status`
  （原 /background-tasks/status，唯一消费者是自有管理台）。
- 小程序自助登记接口删除（业主裁定 2026-11-14：名单配置的唯一入口是管理台）：
  GET /tasks、PUT /tasks/{task}、用户面文案模板与取值机器、`tasks` 能力位与
  require_capability/DEVICE_SCOPED 守卫机制（最后一个消费者消失后随之移除）；
  概览页后台任务看板保留，ADR 不涉及。
- 小程序统计功能全链删除（业主裁定 2026-11-14，功能早已下线）：`/api/v1/stats/*` 三条
  路由、stats 模块（1710 行）、`stats` 能力位、persistence 层 4 个 stats 专属取数函数；
  ADR-0004 标 Deprecated 留档。
- 无消费者的死面整体移除：`ui.scroll` 动作三端全链（含唯一配置键 `ui_swipe_duration_ms`）、
  `power.schedule` HTTP 端点（动作保留，延长服务在用）、`DELETE /devices/{id}/config` 全链、
  `SOURCE_IMPORT`、`SnapshotSource` 枚举、`adhoc_problem`、v1 遗留裸 sqlite3 层 `core/db.py`。

### Fixed

- CHANGELOG 0.7.0 的 Added/Changed 重复块与"systemd 冻结保留"失实描述；
  12 篇 ADR 的悬空引用（不存在的模块/路由/日志文件、单数表名、备份机制描述）以后记修正。

### Changed

- main 分支保护上线：五个门禁为 required checks、线性历史强制、管理员不豁免（应急旁路保留）；android 门禁按 PR 变更路径裁剪，纯服务端改动不再等待安卓全量构建（push main 仍全量）。
- 基镜像按 digest 钉版（python 构建两级与 litestream），tag 保留供人读；升版即换 digest 走评审。

### Added

- ADR-0022：安卓依赖冻结 API 19 兼容线的裁定、备选方案与重启条件（useAndroidX=false、okhttp 3.12.x、conscrypt 2.5.x、dependabot ignore 编码上限）。

## [0.7.0] - 2026-11-13

### Added

- 服务端切换为 Docker Compose 部署：镜像由 CI 构建并双推 GHCR/ACR，服务器 `docker pull` +
  `compose up -d`；容器以非 root（UID 997）运行，根文件系统只读、能力全丢弃、端口仅绑回环。
  旧 systemd 单元与 venv 已于 2026-11-12 删除：回滚只有指回上一个镜像 tag 一条路。
- compose 为 ADB 调试桥补回环端口段映射（15655-15664）：桥接监听随服务进入容器后，
  运维的 SSH 隧道需要这段映射才能到达。

- 根目录 `LICENSE`：此前许可证缺位（按默认版权处理），现以专有声明显式登记。
- Docker 构建资产（`Dockerfile`、`compose.yaml`、`.dockerignore`）入库：此前仅存在于本机工作区，
  `docker.yml` 工作流在远端按可复用流程构建时缺少 Dockerfile。
- 持续集成新增安全门禁：gitleaks 秘密扫描（全历史）与 pip-audit 依赖漏洞扫描
  （OSV，高危未修复即红灯），对应执行矩阵两项"待建立"转"已执行"。
- compose 增加 `migrate` 一次性服务：业务容器启动前先 `alembic upgrade head`，迁移
  失败业务容器不拉起；新增 `tests/test_migrations.py` 看守模型与迁移的一致性
  （`alembic check` 无差异），改模型忘生成迁移在门禁里当场红。
- Dependabot 依赖更新（pip / gradle / github-actions，每周）：patch 与 minor 升级在
  CI 全绿后自动 squash 合并，major 与非 semver 升级留人工审阅；设备 ROM 冻结
  Android 4.4（API 19），okhttp 与 conscrypt-android 的升级上限以 ignore 规则钉死。

### Changed

- TLS 策略（纯 AEAD）由服务器全局 nginx 配置移入仓库 `deploy/nginx/ntu-shower.conf` 的
  server 块，部署资产恢复对安全关键配置的唯一事实源地位。
- GitHub Actions 全部按完整 commit SHA 固定（此前按主版本 tag）。
- 设备 OTA 进度帧（`ota.progress`）服务端开始接收并记日志：协议此前只有 Schema 没有
  分支，设备的每帧进度都会收到 `proto.unknown_type` 错误帧。
- 服务端代码完成 ruff 0.16.9 修复与 `StrEnum` 迁移；`main` 上的质量门恢复全绿
  （本地曾三处红灯：lint 27 项、禁词 2 处、覆盖率 95.91%）。
- ffmpeg/ffprobe 改为静态二进制内置（wader/static-ffmpeg，按 manifest digest 钉版，
  含 libmp3lame），替代 apt 全量编解码库：镜像 222.0MB → 166.5MB，最大层 164.1MB →
  108.5MB，跨境推送冷启动时长显著下降；构建时以生产同参数实转音频作冒烟门禁。

### Fixed

- 修复 CI 依赖解析失败：`jsonschema==4.26.0` 与 `semgrep==1.184.0`（要求 `~=4.25.1`）
  冲突，Linux 上 pip 无法安装 server 依赖集；版本降至 4.25.1。
- 修复测试对 caplog 的顺序偶发：应用 logger 生产态关闭冒泡（避免与 uvicorn 重复输出），
  caplog 靠冒泡收记录——同一 worker 里是否先跑过 `client` 决定记录是否可见。
  测试夹具统一恢复冒泡，用例语义不再依赖执行顺序。
- 运维手册「表结构变更的落地」重写为 Alembic 流程：原步骤引用已删除的
  `tools/rebuild_derived` 与不存在的 `db.py` DDL，是 v1 残留。
- 修复后台任务跨线程使用 ORM Session 导致的 SQLite access violation：楼层状态汇总
  在线程池里读库，但会话建在事件循环线程上，两条线程并发使用同一连接，进程直接
  段错误——pytest 并行时的「worker crashed」即此。会话边界改归任务自己：会话在
  哪个线程里生就在哪个线程里关（`app/core/background.py`）；CI 的 pytest 不再用
  `-n 0` 串行规避。
- 修复镜像运行时工作目录：`uvicorn app.main:app` 在容器内无法解析 `app` 包
  （systemd 时代的 `WorkingDirectory` 依赖被带进了 Dockerfile），CI 只构建不运行故未暴露；
  同批把 ffmpeg/ffprobe 纳入镜像（语音素材转码依赖，slim 基镜像不带）。
- 网关对接收方不认识的时段格式坏的语音规则行，跳过并留痕，不再中断整帧投递
  （此前非数组形状的坏行会以 TypeError 冒泡）。
- 清理指向已废弃 `server-config` 项目的全部引用（两份文档横幅与两个 systemd 单元的
  `Documentation=`），以及 detekt 配置与构建脚本中两处不存在的小节编号。
- 运维手册拓扑表与部署说明对齐 FHS 迁移后的实际路径（配置 `/etc/ntu-shower`、
  数据 `/var/lib/ntu-shower`）；实时推送路径在架构与参考文档中更正为 `/api/v1/stream`。
- 修复桥接测试的并行帧串位：xdist 多 worker 共用固定桥端口，A worker 的 TCP 客户端
  会连进 B worker 的桥，表现为 nonce 随机错乱——端口按 worker 分段后，
  `pytest -n auto` 在两个 pytest 版本下各 5 轮全绿（此前 9.1.1 与 9.2.0 均随机失败）。

### Removed

- 删除 `docs/glossary.md`：源自已删除的自创术语扫描器，无执行机制，且代码仍引用其已不存在的 `CANONICAL`。
- 删除 `docs/testing.md`：通用条款与自创的 R0-R3 变更分级，与 `CONTRIBUTING.md` 的质量门重复。
- `docs/runbook.md` 删除「发布与部署规则」「运行与维护规则」两章：已删除的自创工程标准残页，
  其中「备份必须加密」与 ADR-0018 直接冲突。
- `docs/reference.md` 的字段表、端点表与典型流程移出：可从 `server/app/models/`、
  `/openapi.json` 与代码读出；字段的特殊语义改写入模型字段注释。
- 清理代码与配置中指向已删除文档的引用（`STANDARDS.md`、`docs/DECISIONS.md`、
  `docs/runbook.md` 的章节号）。

## [0.6.5] - 2026-11-04

### Changed

- 设备端内置 Conscrypt（BoringSSL）：API 19 系统 TLS 栈实测无任何 AEAD 套件，
  仅靠系统栈无法与纯 AEAD 服务端握手。APK 现在提供 TLS1.2 AES-GCM/CHACHA20，
  服务端同步收敛为纯 AEAD，不再提供 CBC 套件。

### Fixed

- 修复设备离线期间喷头状态变化数据丢失：采集入队此前被错误地绑定在连接状态上，
  未连接（`trusted=false`）时喷头变化在写入发件箱前就被丢弃。现改为无论连接与否都
  采集入队，未连接时帧留在本地发件箱，重连后按序补传，断网不再丢历史原始数据。

## [0.6.3] - 2026-10-30

### Added

- 新增 `STANDARDS.md`：覆盖生命周期、文档、代码、文本、审阅、发布、运行、安全与 AI 协作的工程标准。
- 新增 `CONTRIBUTING.md`：开发环境、质量门、分支、提交、审阅与发布准备步骤。
- 新增 `docs/security.md` 与 `docs/testing.md`：安全控制与测试策略的所有者文档。

### Changed

- 重写 `README.md` 与 `AGENTS.md`：入口文档只保留定位、快速开始与导航；AI 操作边界与停止条件集中到 `AGENTS.md`。
- 文档体系按唯一所有者重整：架构、参考、运行手册、安全、测试与决策记录各自负责一类事实。
- 修正文档中的失效引用、重复命令、过期版本说明与路径不一致。
- 网页端审计、配置与界面检视的页签、列表行、树节点和菜单支持键盘操作；表单补齐标签与分组名称。
- 设备端将启动配置读取、数据库打开与 TLS 初始化移出主线程；测试改为事件驱动，不再依赖固定睡眠。

### Fixed

- 修复概览页喷头卡片的转义遗漏。
- 为设备 WebSocket 发送、调试桥写入与命令通道等待增加超时与截止时间处理。
- 限制设备日志上送大小；超出上限的请求直接拒绝，不入库。
- 网页端统一设备未选择与重启确认文案，补充 `prefers-reduced-motion` 支持，移除无效样式与重复文案。
- 修复 Python 3.10 下取消命令被忽略：已放弃的命令不再继续下发并占住通道。

### Security

- stdout 日志不再写入身份标识与完整学号；审计表中的请求原文按受限数据管理。
- nginx 增加内容安全策略，并移除样式来源的 `'unsafe-inline'`。
- 设备端约束 OTA 清单 URL 与版本格式；移除 `READ_EXTERNAL_STORAGE` 权限，`BootReceiver` 不再导出。

### Removed

- 移除仓库中的生成物与临时验证产物；运行数据、覆盖率报告与本地配置不进入版本控制。

## [0.6.2] - 2026-10-30

### Added

- 首个按本文件维护的基线记录。此日期是记录日期，不是历史发布日；此前变更见 Git 记录。
