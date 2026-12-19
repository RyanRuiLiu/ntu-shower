# ADR-0030: 账号体系以 Casdoor 为中心——组织级统一身份、多应用 SSO 与项目权限

- 状态：Accepted（组织、角色与权限、会话权限判定与外部调用方业务 scope 部分被 ADR-0031 取代）
- 日期：2026-12-19
- 决策者：项目负责人

## 背景

ntu-shower 的账号、凭据与令牌统一由 Casdoor 管理，本服务承担 OAuth 2.0 / OpenID Connect
资源服务器与 OIDC 依赖方职责：管理台完成标准登录流程，外部调用方使用 Casdoor 签发的
access token 访问 API。后续项目共用同一账号体系，因此权限模型必须按项目隔离并可横向增加应用。

## 决策

- **唯一身份中心**：Casdoor 管理账号、口令、授权与令牌签发；本服务数据库只保存服务端会话与
  后端注销防重放记录。Casdoor 组织 `ryanliu` 是公司统一用户池，用户只属于该组织；组织内所有
  Application 共用登录会话（SSO），入口为 `https://auth.ryanliu.cn`。
- **多项目应用**：每个项目至少一个独立 Casdoor Application（OAuth 客户端）。`app-ntu-shower`
  用于 ntu-shower 管理台，`app-ryanliu` 用于账号中心；后续项目新建自己的 Application，不与其他
  项目共用客户端凭据。
- **管理台登录**：采用 OpenID Connect Authorization Code + PKCE（S256）流程（OIDC Core 1.0、RFC 7636），客户端使用 Authlib；本服务仅保留 `OIDC_ISSUER`、`OIDC_CLIENT_ID`、`OIDC_CLIENT_SECRET`，回调地址、注销回跳地址与 API resource 由 `PUBLIC_BASE_URL` 推导。
- **服务端会话**：登录回调建立不透明会话 Cookie（`__Host-ntu-shower-session`），`web_sessions` 只保存令牌 SHA-256 摘要；Cookie 使用 HttpOnly、SameSite=Lax、Secure、Path=/ 且不设 Domain（`__Host-` 前缀，draft-ietf-httpbis-rfc6265bis §4.1.3.2）；空闲超时 30 天、滑动续期阈值 1 天、绝对超时 90 天均由服务端强制。Authlib 授权事务使用独立签名 Cookie（`__Host-ntu-shower-oidc-tx`，有效期 600 秒），签名密钥为 `SESSION_SECRET`。会话不保存 `groups` 或权限快照。
- **注销**：本地删除会话后走 RP-Initiated Logout（携带 `id_token_hint` 与 `client_id`）；Casdoor 的 OIDC Back-Channel Logout 通知发送至 `/api/v1/auth/backchannel-logout`，本服务按 Back-Channel Logout 1.0 校验签名、`iss`、`aud`、`iat`、`jti`、`events`，拒绝含 `nonce` 的令牌，按 `jti` 防重放并按 `sub`/`sid` 撤销会话。
- **外部调用方**：持 Casdoor 签发的 access token，以 `Authorization: Bearer` 访问；本服务按发现文档与 JWKS 本地校验签名、`iss`、`aud`（等于 `PUBLIC_BASE_URL`）、`exp`、`iat` 与 `tokenType`；`scope` 声明同时承载动作 scope 与设备作用域（`device:*` 或 `device:<device_id>`）；令牌请求以 RFC 8707 `resource` 参数指定 API 受众。每个外部调用方使用独立 Casdoor Application 并配置最小 Scopes 白名单；管理台应用 `app-ntu-shower` 与账号中心 `app-ryanliu` 只允许 `openid profile`。
- **组织、角色与权限的职责**：
  - **Group** 只表达用户集合、默认注册组与批量管理，不参与业务授权。`normal-user` 仅作为默认注册组保留。
  - **Role** 表达职责，由项目前缀命名；当前为 `ntu-shower-admin`。
  - **Permission** 表达项目资源上的动作，按 Casbin `built-in/user-model-built-in` 模型配置。每个动作 scope 对应一个组织内 Permission：名称为 `ntu-shower-<resource>-<action>`（冒号替换为连字符），`ResourceType=Custom`，`Resources=["ntu-shower"]`，`Actions=["<resource>:<action>"]`，`Effect=Allow`。角色或用户通过 Permission 的 `Roles` 或 `Users` 字段获得动作；不创建 `ntu-shower-sessions`、`ntu-shower-water` 角色或权限组。
  - **项目隔离**：Casdoor 的 Role/Permission 是组织级对象，项目隔离依靠项目前缀、项目资源标识与后端只查询本项目权限；`ntu-shower` 后端只向 Casdoor 查询 `ntu-shower-*` Permission，请求资源为 `ntu-shower`。
- **会话权限判定**：`/api/v1/auth/me` 通过 Casdoor `Roles`/`Permissions` 实时判定全部动作；需要具体 scope 的接口只判定所需动作。后端使用 Casdoor Application 的 `clientId`/`clientSecret`（HTTP Basic）调用 `/api/enforce?permissionId=<org>/<permission>`，请求体为 `[sub, "ntu-shower", "<resource>:<action>"]`。Casdoor 返回 `status=ok` 且 `data=[true]` 才允许；返回 `false` 或不存在的 Permission 视为未授权；Casdoor 不可用、认证失败或响应格式无效时默认拒绝并返回 `503 auth-unavailable`。不缓存判定结果，Permission 变更无需重新登录即生效。任一动作被授予时管理台会话获得 `device:*` 设备作用域；无任何动作时设备作用域为空。
- **范围**：本轮覆盖 ntu-shower 管理台与资源服务器；Flash 应用、status-panel 等外部消费方的凭据迁移另行创建各自 Casdoor Application 并配置最小 scope。

## 备选方案

- 自建账号与口令存储：未选择——需要持续承担口令找回、多端登录、客户端管理与令牌签发等安全责任，且无独立账号体系价值。
- 仅用令牌内省（RFC 7662）校验 access token：未选择——Casdoor 提供发现文档与 JWKS，本地校验符合 OIDC 资源服务器常规做法，且避免每个 API 请求额外访问身份提供方。
- 用 Casdoor Group 映射项目权限：未选择——Group 是用户集合而非授权模型，无法表达角色组合、资源范围与动作权限，且群组变更需要重新登录才能进入会话快照。管理台权限改由 Role/Permission 表达。

## 后果

- 正面：一个组织一套账号与登录会话；多个项目各自建 Application 即可共享 SSO；不同用户在会话内按项目获得不同动作权限；权限变更即时生效；项目之间通过前缀与资源标识隔离。
- 负面：会话鉴权的每个受保护请求需要一次或少数几次 Casdoor `/api/enforce` 调用，管理台 `/me` 需判定全部动作；Casdoor 成为管理台授权的运行时依赖，不可用时按默认拒绝处理；外部调用方须使用 Casdoor 签发的 access token；生产部署需在 Casdoor 配置组织、角色、按动作划分的 Permission、应用回调地址与 scope 白名单。

## 验证

`pytest` 全量通过；`ruff format --check`、`ruff check`、`mypy app --strict`、`lint-imports` 与前端 `format:check`、`lint`、`lint:css`、`test:coverage`、`build` 通过。认证测试覆盖 OIDC 授权码 + PKCE 回调、ID Token 声明校验、access token 与 logout token 校验、会话超时与续期、注销与后端注销防重放、Role/Permission 权限组合、群组不授予权限、权限变更即时生效、项目资源隔离与 `/api/enforce` 失效默认拒绝。

2026-12-19 已按本方案完成生产部署（0.9.0 建立 Casdoor OIDC 基座；0.9.1 起管理台会话按 Casdoor 用户组映射权限，并统一注册配置；0.9.2 增加权限组；0.9.3 改为 Casdoor Role/Permission 实时判定并移除群组映射）：管理台应用 `app-ntu-shower`、账号中心 `app-ryanliu` 与默认组 `normal-user` 已配置，生产库在保留设备、配置、OTA 与审计数据的前提下完成基线及增量结构对齐。
