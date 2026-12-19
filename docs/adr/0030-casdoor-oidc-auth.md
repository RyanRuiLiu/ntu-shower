# ADR-0030: 账号体系以 Casdoor 为中心——OIDC 登录、服务端会话与标准令牌校验

- 状态：Accepted
- 日期：2026-12-19
- 决策者：项目负责人

## 背景

ntu-shower 的账号、凭据与令牌统一由 Casdoor 管理，本服务仅承担 OAuth 2.0 / OpenID Connect
资源服务器与 OIDC 依赖方职责：管理台完成标准登录流程，外部调用方使用 Casdoor 签发的
access token 访问 API。

## 决策

- **唯一身份中心**：Casdoor 管理账号、口令、授权与令牌签发；本服务数据库只保存服务端会话与
  后端注销防重放记录。
- **管理台登录**：采用 OpenID Connect Authorization Code + PKCE（S256）流程（OIDC Core 1.0、RFC 7636），客户端使用 Authlib；本服务仅保留 `OIDC_ISSUER`、`OIDC_CLIENT_ID`、`OIDC_CLIENT_SECRET`，回调地址、注销回跳地址与 API resource 由 `PUBLIC_BASE_URL` 推导。
- **服务端会话**：登录回调建立不透明会话 Cookie（`__Host-ntu-shower-session`），`web_sessions` 只保存令牌 SHA-256 摘要；Cookie 使用 HttpOnly、SameSite=Lax、Secure、Path=/ 且不设 Domain（`__Host-` 前缀，draft-ietf-httpbis-rfc6265bis §4.1.3.2）；空闲超时 30 天、滑动续期阈值 1 天、绝对超时 90 天均由服务端强制。Authlib 授权事务使用独立签名 Cookie（`__Host-ntu-shower-oidc-tx`，有效期 600 秒），签名密钥为 `SESSION_SECRET`。
- **注销**：本地删除会话后走 RP-Initiated Logout（携带 `id_token_hint` 与 `client_id`）；Casdoor 的 OIDC Back-Channel Logout 通知发送至 `/api/v1/auth/backchannel-logout`，本服务按 Back-Channel Logout 1.0 校验签名、`iss`、`aud`、`iat`、`jti`、`events`，拒绝含 `nonce` 的令牌，按 `jti` 防重放并按 `sub`/`sid` 撤销会话。
- **外部调用方**：持 Casdoor 签发的 access token，以 `Authorization: Bearer` 访问；本服务按发现文档与 JWKS 本地校验签名、`iss`、`aud`（等于 `PUBLIC_BASE_URL`）、`exp`、`iat` 与 `tokenType`；`scope` 声明同时承载动作 scope 与设备作用域（`device:*` 或 `device:<device_id>`）；令牌请求以 RFC 8707 `resource` 参数指定 API 受众。
- **准入与权限**：Casdoor 组织 `ryanliu` 承载全部项目用户，每个项目一个 `Application`；允许注册的应用统一开启 `Enable signup`、关闭 `Disable self signup`、使用默认组 `ryanliu/normal-user`（组 ID）与 `Token group format = Name (group)`（配置存储值 `Name`，输出组名 `normal-user`）。管理台登录回调保存 Casdoor `groups` 声明，`ntu-shower-admin` 映射为通配动作 scope 与设备作用域，`ntu-shower-sessions` 映射为 `sessions:write`，`ntu-shower-water` 映射为 `water:read` 与 `water:write`；多个用户组的 Scope 叠加，默认普通组及其他未映射组不授予业务权限；公开只读接口、设备网关凭据、学生浴室账密对与 `/api/v1/doors` 保持不变。
- **范围**：本轮覆盖 ntu-shower 管理台与资源服务器；Flash 应用、status-panel 等外部消费方的凭据迁移另行处理。

## 备选方案

- 自建账号与口令存储：未选择——需要持续承担口令找回、多端登录、客户端管理与令牌签发等安全责任，且无独立账号体系价值。
- 仅用令牌内省（RFC 7662）校验 access token：未选择——Casdoor 提供发现文档与 JWKS，本地校验符合 OIDC 资源服务器常规做法，且避免每个 API 请求额外访问身份提供方。

## 后果

- 正面：本服务不承担账号与凭据管理面；管理台登录与注销遵循标准 OIDC 流程；外部调用方权限继续由 scope 与设备作用域表达。
- 负面：外部调用方须使用 Casdoor 签发的 access token；生产部署需在 Casdoor 配置管理台应用、回调地址、注销回跳地址、后端注销地址、scope 与应用权限。

## 验证

`pytest` 全量通过；`ruff format --check`、`ruff check`、`mypy app --strict`、`lint-imports` 与前端 `format:check`、`lint`、`lint:css`、`test:coverage`、`build` 通过。认证测试覆盖 OIDC 授权码 + PKCE 回调、ID Token 声明校验、access token 与 logout token 校验、会话超时与续期、注销与后端注销防重放。

2026-12-19 已按本方案完成生产部署（0.9.0 建立 Casdoor OIDC 基座；0.9.1 起管理台会话按 Casdoor 用户组映射权限，并统一注册配置；0.9.2 增加 `ntu-shower-sessions` 与 `ntu-shower-water` 权限组）：管理台应用 `app-ntu-shower`、账号中心 `app-ryanliu` 与默认组 `normal-user` 已配置，生产库在保留设备、配置、OTA 与审计数据的前提下完成基线及增量结构对齐。
