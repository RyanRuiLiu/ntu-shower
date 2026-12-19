# ADR-0014: 可观测性

- 状态：Accepted
- 日期：2026-10-30（整理入档；原始决策日期见 Git 历史）
- 决策者：项目负责人
- 取代：无

## 背景

> 后记 2026-11-14：文中 `/ops` 路由与设备端 `audit.log` 是 v1 时代机制；v2 起可观测性为
> stdout JSON 事件流 + `api_calls`/`command_audits`/`job_runs` 三张审计表（见
> `app/infrastructure/audit.py` 与 `docs/adr/` 本篇其余部分），决策本体不变。
>
> 后记 2026-11-22：本篇按官方现文逐条对账后修订（OWASP Logging Cheat Sheet、
> NIST SP 800-92、OpenTelemetry Logs Data Model、W3C Trace Context 均为当日现抓）。
> 自创项清理：api_calls 删 kind/device_id（网关生命周期归 device_link_events 唯一出处，
> 从路径猜设备属自创关联）；actor_kind 删 identity；job_runs 哨兵 0/空串改 NULL；
> stdout 字段名换 OTel 官方键；X-Problem-Type 头删除，problem 的 type/detail 从
> RFC 9457 响应体官方字段读取。设备网关连接含来源 IP 的事实随 kind 列一并删除，
> 上下线历史以 device_link_events 为唯一出处。
>
> 后记 2026-12-19（授权模型迁移至 Casdoor 身份 + 项目主体 + 设备范围 + OPA）：
> api_calls 保留 `actor_kind` 表示凭据方式（session/token/anonymous/device），新增
> `subject_type`、`subject_id`、`username`、`name` 记录认证解析后的授权主体；匿名请求、
> 无效凭据与迁移前历史行为空，历史行不重写。job_runs 新增 `trace_id`；桥接与设备自动化
> 执行器在任务上下文中传递 trace-id，无 HTTP 来源的后台任务生成新 32 位十六进制值，
> 使 api_calls、command_audits 与 job_runs 可按 trace_id 串联。
>
> 后记 2026-12-19（审计认证上下文迁移）：`api_calls` 的 `actor_kind`/`actor` 两列替换为
> 正交维度：主体（`subject_type`、`subject_id`、`username`、`name`）、OAuth 客户端
> （`client_id`）、认证方式（`auth_method`：`session`、`bearer`、`device_enrollment`、
> `authorization_code`、`logout_token`、`none`）与凭据摘要（`credential_hash`）；
> `web_sessions` 增加 `client_id` 绑定登录客户端。认证层把解析结果写入单一
> `Authentication` 对象并存入 ASGI scope，审计只读取该对象。查询串与 JSON 请求/响应体中的
> 认证凭据字段按 OWASP Logging Cheat Sheet 的禁记清单脱敏为 `[REDACTED]`（替代 2026-10-01、
> 2026-11-22 的“不脱敏”旧裁定）；其余字段仍原文记录、不截断。迁移 `b7d1e4a9c2f6` 将历史行
> 按旧枚举映射并保持行数；降级恢复旧列但有损（`client_id` 与 `credential_hash` 不保留）。

本条目汇总该领域的有效决策；原始讨论、实测与取舍见相关代码注释与 Git 历史。

## 决策
>
> 标准依据：OWASP Logging Cheat Sheet（记什么、不记什么）、NIST SP 800-92
> （审计记录的生成/保护/保留）、W3C Trace Context（关联标识）、OpenTelemetry
> Log Data Model（字段命名）。2026-10-01 采纳。

- **三层痕迹，一条链**：`api_call`（HTTP 审计）→ `command_audit`（命令级审计）
  → 设备端 `audit.log`（命令痕迹 JSONL），以 `command_id` 与 `trace_id` 贯通——
  "这个命令服务端发给谁、设备收到没有、结果是什么"在三个层面各有一行可查。
  `job_runs` 同样携带 `trace_id`，后台任务与触发它的接口调用、下发命令可按同一
  trace-id 串联。
- **审计记什么**：全部 /api、/ota 请求（认证失败、授权失败、参数不合法、
  服务端错误直接写入数据表，属于 OWASP 要求记录的事件类别）。
  不记录静态资源与 /healthz；发布上传的 APK 二进制体不写入数据库（本体已存 ota_releases，
  审计行记版本与大小即完整事实）。
- **如实记录、凭据脱敏、不截断**（2026-12-19 修订）：本系统是单运维者工具，审计的价值在于
  如实——身份、来源 IP、User-Agent、请求体原文**全文写入数据库**，`device.exec` 的输出
  （不可重现的运维事实）随命令审计落 `data` 列。认证凭据字段（`authorization`、`code`、
  `state`、`token`、`token_hash`、`id_token`、`id_token_hint`、`access_token`、
  `refresh_token`、`client_secret`、`device_enroll_token`、`logout_token`、`password`）
  按 OWASP Logging Cheat Sheet 的禁记项在查询串与 JSON 请求/响应体中替换为 `[REDACTED]`；
  该修订替代 2026-10-01 与 2026-11-22 的“不脱敏”旧裁定。媒体（截图/拍照的 base64）与可重取的
  `ui.dump` XML 不写入数据库，超出体积上限的体写入占位说明而不截断。stdout 日志不写身份、
  学号、口令与令牌；两者分工见 `docs/architecture.md` 的安全章节。
- **两个审计分类的分工**：`api_call`（接口调用）记"每一次后台请求——谁、从哪个
  IP、调了什么、结果如何"；`command_audit`（命令流水）记"每条发到设备的命令——
  参数、结果、设备回报"。**必要分开**：命令是"先登记、结果异步回填"的两段式
  生命周期，与一次写完的请求行形状不同；合并会得到一张两边都缺列的稀疏表。
  前端用标签切换并以 tooltip 写明各自职责。
- **stdout 日志是 JSON 事件流**（12-Factor §XI）：一行一个对象，字段照 OTel
  Log Data Model（`ts`/`level`/`logger`/`message`/`event`），`trace_id`/
  `request_id` 有值才输出。`event` 是给机器检索的稳定代号（kebab-case），与
  中文 `message` 分开——改文案不能破坏检索；属性只收标量。不写文件、不做轮转，
  归档是运行环境的职责。
- **HTTP 与命令的关联**：W3C `traceparent`（调用方带就沿用其 trace-id，否则生成），
  响应回 `X-Request-ID`；问题响应的 type/detail 从 RFC 9457 响应体官方字段读取
  （`X-Problem-Type` 头已删除）。
  命令派发时将 trace_id 写入 `command_audit`，跨层查询一次 SQL 即可获得全链路信息。
  命令流水查询按 `trace_id` 关联同一追踪下最新接口调用，回填发起主体与 OAuth 客户端，
  `command_audits` 不冗余保存身份列；无 HTTP 来源的后台任务没有关联接口调用。
  命令来源在写入时经执行上下文显式记录到 `command_audits.origin`：HTTP 入口记 `api`，
  后台任务记 `模块.任务` 稳定标识（如 `power.reconcile`、`bridge.session_end`）；来源与
  认证主体是独立维度，不从 `trace_id` 或任务表反推，历史行为空。
- **保留期执行而不是声明**：审计两表（`api_call` 与 `command_audit`）按
  `audit_retention_days`（默认 90 天）由每日任务删除——审计是滚动窗口；**业务
  数据（喷头状态迁移、使用会话）永久保留**，那是运营历史。OTA 发布按
  `ota_release_keep`（默认 5 个）在新版登记时裁剪。
  设备端落盘文件全部有界且集中：`/sdcard/ntu-shower/` 下 device.log（统一日志，
  见下）/ crash.log / automation.log 各 256KB 封顶、ota-install.log（脱手脚本
  唯一可写通道）每次安装截断、OTA 下载包装完即删、outbox 按行数上限裁剪、
  shell pid 文件正常完成与超时两条路径都自清。敏感数据（发件箱含学号）在应用
  私有目录 `/data/data/<包名>/databases/agent.db`，共享存储上无敏感内容。
- **设备端统一日志（core.log.DeviceLog）**：全设备唯一结构化落盘入口——一个类、
  一个文件（device.log，JSONL）、一种格式，事件名与服务端 log_event 同族
  （command.*/ gateway.* / service.*/ config.* / ota.*）。服务生命周期、配置
  变更、命令痕迹、网关状态全部经它落盘；敏感红线（学号/密码/令牌/剪贴板内容
  永不入日志）写入类注释作为硬约定。看门狗闹钟用 setExact 逐次排（4.4 的
  setRepeating 有不可纠正的批处理漂移；setExactAndAllowWhileIdle 要 API 23）。
- **设备端痕迹是文件而不是 Logcat**：Logcat 环形缓冲重启即空，而"命令收到没有、
  回了什么"是远程排障的第一直觉；`/sdcard/ntu-shower/audit.log` 用 `device.exec`
  直接 `cat` 取回。

## 备选方案

原始记录未保留完整的备选方案；被取代的结论见 Git 历史。

## 后果

见各条决策正文与相关代码注释。

## 验证

由相关测试、`docs/architecture.md` 与运行记录验证。
