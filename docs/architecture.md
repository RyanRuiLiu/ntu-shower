# ntu-shower 架构

## 系统全景

```text
浴室App(com.datalook.bath, bath.db)
        │ root sqlite 读取
        ▼
┌─────────────────┐   WSS /gateway/device   ┌─────────────────────────┐
│  设备 APK        │◀═══════════════════════▶│  ntu-shower.ryanliu.cn │
│  (Android 4.4.4) │   HTTPS /api/v1/*       │  Caddy 443 唯一公网入口    │
│  ANDROID_ID 标识 │   /ota/manifest       │  ┌───────────────────┐  │
│  自更新/自管理    │                         │  │ FastAPI 单服务进程  │  │
└─────────────────┘                          │  └───────────────────┘  │
                                             └─────────────────────────┘
```

前端是 `server/web/` 的 Vue 3 单页（ADR-0026），构建产物 `dist/` 由本进程挂在根路径
（`/api/v1`、`/ota`、`/gateway` 与 `/healthz` 的路由注册在前，不会被静态文件抢走）。
用户面接口无需凭据即可查询状态，操作类需 Casdoor access token（或管理台服务端会话
Cookie）；FastAPI 统一策略执行点读取项目 SQLite 中的成员与角色事实并调用 OPA 作出授权
决定，见 auth 的守卫。

## 已定稿的传输层事实（2026-09 真机实测）

- 设备：Allwinner DS83X，Android 4.4.4（API 19），1.8G 内存，1366×768，adbd 即 root
- 设备无 DNS（系统 DNS 配的 8.8.8.8 被校园网封锁）；114.114.114.114 的 UDP/TCP 53 实测可用 → APK 内置 DNS 解析器，**以域名为唯一主键，不使用缓存、次等解析路径或硬编码地址**
- 系统 TLS 栈上限 TLSv1.2：`SSLSocket.supportedCipherSuites` 真机枚举 54 个，无任何 AES-GCM/CHACHA20（2026-11 实测），系统栈只能 CBC
- 因此 APK 内置 Conscrypt（BoringSSL）提供 TLS1.2 AEAD；服务端为纯 AEAD（TLS1.3 + TLS1.2 GCM/CHACHA20），不保留 CBC
- 实测握手：设备 ClientHello 仅 3 个 AEAD 套件（CHACHA20 / AES128-GCM / AES256-GCM），协商 CHACHA20-POLY1305
- 服务端单张 ECDSA 通配符证书
- 信封 `v` 的升级条件：新增可选字段不升版本（收端忽略未知键，ADR-0006）；改字段语义、
  删字段等不兼容变化升 `v` 并两端同发。网关对入站帧校验 `v`：hello 不符回
  `proto.version_mismatch` 并断开（1002），会话中途不符回错后同样断开——不静默丢帧，
  那会让新协议设备表现为"连着但什么都不动"

## 服务端平面

**版本化的单一资源树**：对外 HTTP 面统一挂 `/api/v1` 前缀（路径版本化，破坏性
变更升 v2）；URL 只表达资源，不表达权限，谁能调用由统一策略执行点与 OPA 策略判定。模块按
领域划分，`/devices/*` 由 devices、sessions、bridge、config 各域按资源归属提供
端点。0.8.18 的 `POST /resume` 契约替换是第一方客户端（管理台与 Flash App）同版本
发布的显式例外：不升 `/api/v2`，以 `BREAKING CHANGE` 标记，见 ADR-0025 第 9 条。

| 域 | 职责（具体路径的权威在代码：各模块的 `APIRouter` 与 `core/protocol.py`） |
|---|---|
| gateway | 设备长连接；调试通道隧道。路径为设备硬编码契约，无版本前缀、冻结 |
| devices | 设备档案与远程操作 |
| doors | 喷头现态与实时推送（door.update 数据承载，直接应用） |
| sessions | 会话操作，目标设备在路径里 |
| config | 全局配置、登记表、单台覆盖 |
| auth | Casdoor OIDC 登录、回调、注销、后端注销通知、当前调用方身份与「成员与权限」管理 |
| ota | 版本清单 / 下载 / 发布管理 |
| audit | 接口调用与命令级审计，以 trace_id 关联 |
| jobs | 后台任务看板：四份名单的开关与规模、延长中的设备、调度器计划（admin） |
| freelist | 浴室 App 读取的免费名单，admin 维护 |
| water | 水控板直控（开阀/关阀/读状态），admin |
| power | 电源计划：hold（今晚延长服务）、MCU 一次布防、时钟校正，按设备上报的计划对账 |

**本表说明模块分工，不作为路由清单**：路由会随功能调整，且已在代码中定义（各模块的
`APIRouter` 前缀与装饰器），前端侧由 `tests/test_api_contract.py` 校验。在文档中另维护一份副本
会增加无测试保障的重复信息。

### 鉴权模型（auth）

**职责边界（ADR-0031）**：Casdoor 是 Identity Provider（IdP）与 OAuth 2.0
Authorization Server，仅承担身份认证；OPA 是唯一 Policy Decision Point（PDP）；
FastAPI 是统一 Policy Enforcement Point（PEP）并承载管理台后端；项目 SQLite 是
Policy Information Point（PIP）与项目业务资源库。OAuth `scope` 只表达标准
OIDC/OAuth 客户端范围（管理台保持 `openid profile`），不承载业务权限或设备范围。
URL 只表达资源，不表达权限。

| 端点类别 | 能做什么 | 凭证与判定 |
|---|---|---|
| 公开 | 设备与喷头查看、实时推送、发布清单与下载 | 无需凭据 |
| 用户操作 | 分配与结算（`session:write`）、释放喷头（`session:release`）、拍照（`device:photo`），设备须在成员设备范围内 | 管理台服务端会话 Cookie 或 Casdoor access token；统一经 OPA 判定 |
| 管理 | 设备档案与远程操作、配置、发布写、审计、成员与权限 | 同上；操作所需权限见 OpenAPI 的 `x-required-permission` |

**身份与凭据（ADR-0030 继续有效）**：

- 管理台走 Casdoor OpenID Connect Authorization Code + PKCE（S256）登录并建立服务端
  不透明会话 Cookie；会话只保存令牌摘要，空闲超时、服务端滑动续期与绝对超时由服务端
  强制。Casdoor 应用与组织只用于身份认证与用户目录查询；应用客户端凭据以 HTTP Basic
  调用 `/api/get-users` 按 `name`、`displayName`、`email` 分别搜索 `CASDOOR_ORGANIZATION` 内用户并合并去重，取得稳定用户 `id`。
- 外部调用方持 Casdoor access token，以 `Authorization: Bearer` 传输；本服务按发现
  文档与 JWKS 校验 `iss`、`aud`（等于 `PUBLIC_BASE_URL`，请求令牌时以 RFC 8707
  `resource` 参数指定）、`exp`、`iat` 与 `tokenType = access-token`。用户令牌以 OIDC
  `sub`（Casdoor User 的 UUID）为授权主体；Client Credentials 令牌以应用 `clientId`
  （`azp`）为授权主体。OAuth `scope` 不参与业务授权。
- 退出登录删除本地会话并走 RP-Initiated Logout；Casdoor 的 Back-Channel Logout
  通知按 OIDC Back-Channel Logout 1.0 校验并按 `sub`/`sid` 撤销本地会话。

**项目授权（SQLite PIP + OPA PDP）**：

- 项目 SQLite 保存角色及其资源-动作权限、成员、成员多角色分配与设备范围。成员主体
  类型为 `user`（Casdoor `sub`）或 `application`（Casdoor 应用 `clientId`）；设备
  范围以 `{all_devices, device_ids}` 在数据库、领域模型、PEP、API、OPA 输入与前端
  中保持同一结构，不引入设备分组对象。
- 权限目录唯一定义在 `server/app/modules/auth/permissions.py`，键为
  `资源类型:动作`；权限目录只描述权限，不携带设备范围标记。`session:write` 同时
  覆盖分配与结算，`session:release` 单独覆盖释放喷头且不自动授予既有非系统角色。
  角色是命名权限集合，成员可拥有多个角色；角色权限并集决定主体
  可用权限。内置 `admin` 角色为系统角色，权限由当前权限目录动态展开且不落权限行，
  新增权限自动生效；系统角色不可修改或删除，权限始终为当前权限目录全集。
- 每个受保护请求由 FastAPI PEP 解析凭证、从 SQLite 读取主体事实（主体标识、类型、
  角色、权限与设备范围），按路由显式声明的资源范围构造 `subject` / `resource` /
  `action` 输入并请求 OPA Data API `POST /v1/data/ntu_shower/authz/allow`；仅当
  `result` 为布尔值 `true` 时允许，否则返回 `403 insufficient-scope`。OPA 不可用、
  超时或响应格式无效时默认拒绝并返回 `503 auth-unavailable`；不缓存决定，不提供
  回退路径。
- 资源范围由路由守卫显式声明为 `global`、`fleet`、`device` 或 `device-filter`：
  `global` 不检查设备范围，`fleet` 要求主体拥有全部设备范围，`device` 校验路径或
  查询参数指定设备在主体设备范围内；OPA 策略对缺失或非法 `resource.scope` 默认
  拒绝。列表查询未指定 `device_id` 时按 `fleet` 判定，指定时按该设备 `device`
  判定，PEP 依查询参数过滤结果。设备面写路径另要求设备存在、已信任且在线。
- 管理台「成员与权限」页通过 `access:read` / `access:write` 维护项目角色、成员及
  设备范围；写操作记录结构化审计日志，自身同样经 OPA 判定。首位管理员由部署配置
  `BOOTSTRAP_ADMIN_SUBJECT` 在启动时显式登记为 `admin` 系统角色成员。
- 退出登录与后端注销只撤销认证会话；每次请求的授权都重新读取项目事实并询问 OPA，
  因此成员、角色或设备范围变更在下一次请求即生效。
- `/api/v1/devices` 的 `actions` 由服务端按项目权限目录与设备范围计算，客户端不复制
  授权规则。`/openapi.json` 声明 OAuth2 安全方案（`openid profile`），并为每个受保护
  操作标注 `x-required-permission` 与 `x-resource-scope`，作为外部调用方对接依据。

**OPA 策略与部署**：策略位于独立仓库 `opa` 的 `policies/ntu_shower/authz/`，包名
`ntu_shower.authz`，以 `default allow := false` 默认拒绝；策略仓库通过 `opa fmt`、
`opa check --strict` 与 `opa test` 门禁后构建镜像，仅接入内部 `web` 网络，由
`OPA_URL` 访问，不发布公网端口。

### HTTP 错误响应

对齐 RFC 9457 Problem Details：`application/problem+json`，
`{type, title, status, detail}`，统一由 `core/errors.py` 装配（含 422 校验错误）。

## 设备端结构

```text
com.ryanliu.ntushower
├── core/       配置、身份、内置 DNS、TLS、HTTP 工厂、root shell、性能日志、无障碍运行时、时钟、日志
├── transport/  协议编解码（MessageCodec 单一来源）、网关客户端（连接/认证/心跳/重连）
├── features/   doors 采集上报 / automation A11y 自动化 / bridge 调试通道 / capture 截屏与拍照 / commands 命令映射与幂等缓存 / maintenance 自更新与无障碍启用 / water 水控板直控
├── service/    AgentService 主服务 / A11yService 无障碍实体
├── receiver/   覆盖安装自启（MY_PACKAGE_REPLACED）与开机广播（标准 ROM 路径）
└── NtuShowerApplication   崩溃捕获
```

### 设备端拉起矩阵（全部真机实测）

| 场景 | 拉起者 | 恢复实测 |
|---|---|---|
| 开机 | 系统重绑无障碍 → A11yService 自举 AgentService（本 ROM 不投递开机广播） | 30 秒 |
| OTA/手动重装 | MY_PACKAGE_REPLACED（stopped 状态也送达） | 两次 OTA + 桥上 install -r |
| 进程被杀 | 看门狗告警（进程死后系统侧仍存活） | ~60 秒 |
| 崩溃 | NtuShowerApplication 未捕获异常 → 1 秒告警重启 | 实现（机理同看门狗） |
| 浴室 App 被杀 | A11yService 事件流 → BathAppGuard 决策拉起 | 实现并单测 |

多路径并发拉起经 AgentService.onStartCommand 一次性初始化守卫收敛，无冲突。

## 时间轴与换算约定

系统使用两条时间轴。**本节为时间轴的唯一规范**：设备端、服务端与调用方均按本节
理解时间字段，字段所属时间轴不重复写入各模块注释，仅在此处定义。

### 两条轴

| 轴 | 形态 | 出现位置 |
|---|---|---|
| 设备轴 | `yyyyMMddHHmmss`，设备墙钟读数，不含时区 | 浴室 App 的 `t_doorlist`、设备上报的帧载荷 |
| 服务端轴 | RFC 3339 UTC 毫秒 | 库内一切时刻、对外一切时刻、帧里的 `captured_at`（由设备侧锚定，见 `core/clock/ServerClock`） |

设备轴的原始值不写入数据库：帧载荷是其唯一载体，派生换算后即丢弃；数据库与对外接口统一使用服务端轴。

**两处例外**：`link.pong` 的 `device_time` 与帧载荷里的 `device_clock`，都是设备墙钟上的当前
读数，但经过设备侧格式化、呈 RFC 3339 形态。格式不改变它们的轴——它们必须与 `t_doorlist` 的
墙钟同源，所以取墙钟；用途见 `server/app/core/device_clock.py`。除这两处，上报的时刻一律走锚定。

### 三条换算规则

**一、分段时长取同一时钟的差值，恒为真实值。**

一段出水从开阀到关阀的秒数 = 关阀时刻 − 该段开阀时刻。开阀时刻在段开始那一帧记下
（`in_time`），关阀时刻在段结束那一帧取得（`close_time`；设备在写它的同一条语句里把
`in_time` 清空，所以两个值分属相邻两帧）。

两个读数来自同一时钟，**差值不受时钟调整量影响**，因此无需任何修正。这是本系统中唯一无需
换算即成立的量。各分段相加即一场会话的出水总秒数。

**二、每个读数使用其对应时刻的偏差。**

```text
assigned_at = open_time  + skew@开会话那一刻
opened_at   = in_time    + skew@开这一段那一刻
closed_at   = close_time + skew@关这一段那一刻
```

`open_time` 在整场会话里不变——设备只在释放喷头时清零，暂停与恢复都不改它——所以它平移
出来的是**真实的分配时刻**，不是下界。`in_time` 与 `close_time` 各自平移，得到那一段的真
实起止。

**逐个平移之所以安全，是因为窗口内偏差是常量**：一次占用压在 20 分钟以内（设备满
`maxbatchtime` 就强制释放），而 20 分钟里的漂移只有 0.03 秒。常规跳变只有 23:5x 一处
（设备那时已释放全部喷头），任何一次会话都不会跨过它；**例外是 hold**——延长服务故意
拨钟跨过 23:53/23:58（[ADR-0025](adr/0025-single-arming-hold.md)），跨跳的会话由下面的
自洽检验与交叉校验退回观测口径。（该设计依据及被其取代的锚点方案
换算错在哪，见 [ADR-0002](adr/0002-time-axis.md)。）

早先的做法是"整场会话仅使用一次偏差"（以 `open_time` 为锚点、其余时刻相对它换算）。该做法
使基准唯一，但会把**锚点之后发生的时钟调整计入后续每个读数**：分段内时钟调整十分钟，该段时长
会额外增加十分钟。现改为逐个平移，再以"设备轴差与观测差"交叉校验识别受影响的分段
（见 `service._close_segment`）。

偏差的来源见 `server/app/core/device_clock.py`，该文件为唯一定义位置。

**三、无法计算真实值时，采用与浴室 App 相同的规则。**

设备侧的判断都是"某个已存储的时刻与此刻之差"，而"此刻"取自设备钟：

```text
|openTime  − now|    等待开阀
|closeTime − now|    关阀空闲
|inTime    − now|    本段已淋浴时长
bathTime             各段累加，每次关阀时 += |inTime − now|
```

钟一旦变化这些值全部变化，且因为是绝对值，**向前拨与向后拨的后果相同**。四个自动释放条件
（`maxinspacetime` / `maxbatchtime` / `maxbathspacetime` / 关机前 5 分钟）都建立在这些差值上。

当偏差尚无法确定或设备离线（差值包含与使用无关的时间）时，本项目**按相同公式、使用第一条
与第二条给出的时刻重新计算**，得到与浴室 App 一致的结果，并明确标注该分段不可信。无法确定的
判定规则见 `server/app/core/device_clock.py`。

### 离线与重启

**浴室 App 重启不清库。** 启动时的 `initDoorInfos()` 只做三件事：删掉不在本班牌范围内的行、
补齐缺失的行、重写水控板映射；`cardno` / `certno` / `openTime` / `inTime` / `closeTime` /
`bathTime` 原样保留。断电、进程被杀、覆盖安装之后的形态一样。

重启后的第一轮扫描（一秒内）会处理这些残留记录，根据残留形态匹配不同条件：

| 离线时学生在 | 库里的残留 | 命中的条件 | 该次的时长口径 |
|---|---|---|---|
| 已分配未开阀 | `openTime` 有 | `\|openTime − now\| ≥ maxinspacetime` | 不计时长 |
| 正在出水 | `openTime` + `inTime` 有 | `\|openTime − now\| ≥ maxbatchtime` | `min(\|inTime − now\| + bathTime, maxbatchtime)` |
| 暂停中 | `openTime` + `closeTime` 有 | `\|closeTime − now\| ≥ maxbathspacetime` | `bathTime` |
| 已选中未分配 | `status = 2` | `\|openTime − now\| ≥ maxinspacetime` | 不计时长 |

**"正在出水"与"暂停中"的差别仅在于 `inTime` 是否为空**，但两者的时长计算规则差异显著：前者将整个
离线时长计入并截断至上限，后者完全不计入。

设备在线但两次上报之间隔了较长时间（漏帧、读库失败）与真正的离线是两回事，判据是网关的
连接事件（`device_link_events` 表），而不是帧间隔。

### 消费者的契约

| 字段 | 轴 | 含义 |
|---|---|---|
| `open_time` | 服务端 | 分配时刻，由设备轴换算 |
| `in_time` | 服务端 | 当前这一段的开阀时刻；等待开阀时为空。**暂停后不空**——设备清空了 `inTime`，这一段的开阀时刻由段表回答 |
| `close_time` | 服务端 | 本次关阀时刻；正在出水时为空 |
| `bath_time_s` | — | 各段出水秒数之和，是时长不是时刻，不受设备钟影响 |
| `reported_at` | 服务端 | 这一帧的采集时刻 |
| `last_used_at` | 服务端 | 上次开阀时刻；取自该喷头上一个**已关阀**的段，会话表只用来说明是谁用的 |

**对外不出现设备轴的值。** 设备轴没有时区标记，任何消费者按本地时间解析都会得到错误结果
（实际发生过：设备时钟快一小时，网页将分配时刻渲染为 `00:55`，并将 `|时刻 − 本地时间|` 视为
已洗时长进行计时）。

## 领域规则与不变量

字段、类型、约束与逐字段注释以模型定义为准：`server/app/persistence/models.py`、
`server/app/modules/*/models.py` 与 `server/app/db/base.py`。HTTP 接口与请求/响应形状以运行中的
`/openapi.json` 为准；协议消息结构以 `protocol/schema/*.json` 为准。本节只写从代码里读不出来的那一层。

### 喷头状态：七个取值

由设备报的四个原始整数派生。判定的唯一实现是 `app/modules/door/service.py` 的 `derive_state`——
判定顺序、占用判据、对任意输入的满射性，以及「报修/停用排在占用之前」的原因，都在该模块注释里，
此处不复述。

两个集合的唯一实现是 `server/app/contracts.py`（`OCCUPIED_STATES` / `ASSIGNABLE_STATES`）。
可分配一组正着列（列出谁是可分配的）而不是反着列排除项：新增状态默认落到不可分配一侧，
这是枚举注释没有说的那条理由。

中文名的唯一数据源是 `app/modules/door/schemas.py` 的 `_STATE_LABELS`，与小程序展示文案一致。

### 易混字段对照

| 容易混 | 区别 | 混了会怎样 |
|---|---|---|
| `captured_at` / `device_clock` / `received_at` | 服务端轴的采集时刻 / 设备墙钟原值 / 服务端接收时刻 | 将 `device_clock` 作为时刻会将会发生调整的时钟当作事实 |
| `open_time` / `in_time` / `close_time` | 分配 / 开阀 / 关阀；均位于服务端轴 | 将 `in_time` 作为会话起点 → 会话时长整体偏小 |
| `assigned_at` / `opened_at` | **会话**起点 / **段**起点 | 统计占用时用了段，零出水的会话全丢 |
| `last_seen_at` / `ended_at` | 最后确认占用 / 观测到结束 | 前者才是可信下界；后者跨盲区时不是真实时刻 |
| `assigned_source` / `observed_span` / `source` / `segments_complete` | 四个**不同维度**的可信度：起点来源 / 本项目是否观测到 / 分段长度证据强度 / 分段是否完整 | 混为单一维度会把“下界”“盲区”“截断”混为“不可信” |
| `door_sessions.total_flow_s` / `door_segments.flow_s` | 段之和 / 那一段的长度 | 不同词，无歧义 |
| `flow_s` / `device_flow_s` | 本项目计算的 / 设备上报的 | 两者不等 = 有段未入表；以二者相等作为"完整"证据属于循环论证 |
| `bath_time_s` / `device_flow_s` | 现态中的瞬时值 / 会话上的最大值 | `bath_time_s` 不单调，不得用于相减 |
| `opened_at` / `opened_raw` | 服务端轴 / 设备轴 | 对外只能出服务端轴；原文只用于复核 |
| `status_raw` / `state` | 设备报的原始整数 / 本项目派生的七个取值 | 直接判整数，新增状态时静默走错分支 |
| `card_no` / `cert_no` | 卡 / 人 | 本机无卡，卡号恒 0；将其作为人员标识等同于未判断 |
| `device.clock_skew_s` / 帧 `device_clock` | 持久化的偏差 / 帧中的设备时钟读数（不写入数据库） | 偏差随时间变化，仅能由后者计算得出 |
| `revision` / `version_code` | 配置修订号 / 设备端版本号 | 两个"版本"毫不相干 |
| `last_used_at` / `last_used_s` / `last_used_cert`（`DoorView` 视图字段，不是表列） | 上次**开阀**时刻 / 该次出水秒数 / 该次使用者 | 仅在喷头**没有进行中的会话**时有展示意义；判据为**是否存在已完成分段**，从未出水的"分配后直接结算"会话无分段可表示 |

### 不变量

1. **一次会话的总长从分配时刻起算，≤ 1200 秒**（= 设备的 `maxbatchtime`；这个值 2026-05 前是 1800）。
2. **任何一次连续无水 ≤ 300 秒**——从未开阀、或中途关阀，两条各管一段。
3. **盲区 > 1200 秒时必须切分会话**，不得视为连续。
4. **`observed_span` 只增不减**。
5. **`flow_s ≠ device_flow_s` 即存在未写入数据库的分段**。
6. **`segments_complete` 在有 `derived` 段时恒为假**。
7. **对外只出服务端轴**。
8. **一个喷头同一时刻只有一个占用者**（换人先结旧账再开新账）。
9. **喷头状态中文名只有一个数据源**：`app/modules/door/schemas.py` 的 `_STATE_LABELS`。
10. **后台动作的意图随结果持久化**：任何会改变设备或会话状态的后台动作，其"待执行"意图持久化于 `job_runs`（续期补分配的意图即 `settled` 行），不依赖进程内存；重启后由审计表派生重建（`app/modules/session/scheduler.py` 的意图派生）。
11. **意图的收敛由时钟驱动**：未闭环意图由帧与周期对账双触发推进，时限（补分配 30 秒）按时钟判定，不依赖"下一帧何时到达"；设备仅在状态迁移时上报，帧为边沿事件，不保证到达。
12. **后台动作幂等**：同一意图重复推进不重复执行，稳定键（设备、会话、功能）在执行器排队合并，执行中的重放由领域层前置拒绝；闭环以终态记录写入数据库表达，内存不保留待办。
13. **装配契约缺失即拒绝启动**：声明"组合根装配"的上行合同（如调度器的 caps 提供器）在启动期校验，未装配即拒绝启动，不静默回退默认值。
14. **事件循环零同步数据库访问**：异步上下文（设备网关、调度器、电源对账、后台间隔任务、HTTP `async` 路由）的数据库工作经线程池执行，会话在线程内创建、线程内关闭；命令下发路径不持有跨 `await` 的 `Session`。
15. **喷头上次使用是读模型**：`door_last_usage` 与段关闭同事务维护，`list_doors` 只读该表，不扫描段表（ADR-0029）。
16. **重放旧帧不驱动后台动作**：`captured_at` 早于当前 WS 连接 `link.hello_ack` 时刻的帧只入历史与现态，不驱动调度器定时器与即时动作；当前连接采集的帧（含 `source=startup` 全貌帧）正常驱动。

> 第 1 与第 2 条是**浴室 App 的规则**（`DoorStatusConfirmThread` 每秒轮询、四条超时判定、
> 同一句清零 SQL），不是本项目的算法。它们与 `SESSION_MAX_S` 的关系见
> `app/modules/door/service.py` 的常量注释。

### 注意事项

- **盲区不等于故障**：它仅表示本项目未观测到该时段。
- **段长来源强度不同**（`app/contracts.py` 的 `SegmentSource`：measured / observed / capped / derived），统计必须分开看。
- **被截断的段（`capped`）不等于实际持续该时长**。
- **结束原因不可判定**，不得写为"这是超时释放/主动离开"（完整清单见
  `app/modules/door/service.py` 模块注释）。
- **DDL 只走 Alembic**：应用不建表，库结构变更经迁移（compose 的 migrate 服务先于应用执行 `upgrade head`）。
- 推送是尽力而为（队列满即丢），**现态以 REST 为准**。
- 命令是**同步**的：服务端等到设备答复或超时。时限是环境值（`assign_timeout_s` /
  `settle_timeout_s` / `config_ack_timeout_s`，默认值与语义见 `app/core/config.py`）。
- 设备声明的能力集决定能下发什么：**声明了、但不含这个动作**就拒发；**空能力集不据此拦截**。
- 同通道的命令排队执行，**队满才拒绝**，与"设备正忙"属于不同情形。
- 协议 schema 为唯一来源；Kotlin 常量由 `server/tools/sync_contracts.py` 生成，
  `test_contract_sync.py` 逐字节断言。修改契约应修改 schema，不得手动修改生成物。
- `/stream` 的消息类型唯一来源为 `app/core/events.py`；网页端 `stores/stream.ts` 引用同名取值，
  由 `test_contract_sync.py` 核对。网页端接口类型由 `protocol/openapi.json` 生成至
  `src/api/schema.d.ts`，一致性由 pytest 与 CI web job 校验（ADR-0026）。

## 安全

安全不依赖设计保密：协议（`protocol/schema/`）与契约（`/openapi.json`）即对外文档，公开是常态；
凭据与生产标识不进仓库，提交历史与现行树由 gitleaks 与仓库内扫描器双门禁守住。

### 资产与数据分级

| 资产 | 分级 | 存放位置 | 处理要求 |
|---|---|---|---|
| 公开状态、学号（等同姓名，业主裁定 2026-11-14）、公开文档 | 公开 | 仓库、公开接口 | 可公开；保证完整性 |
| 架构、运行手册、非敏感配置 | 内部 | 仓库、服务器配置 | 仅协作者可读 |
| 使用记录、设备标识、审计记录、项目授权数据 | 机密 | 生产数据库、审计表 | 最小权限；传输与存储加密；不写入文档与测试 |
| 学生浴室口令、Casdoor 客户端凭据与会话令牌 | 受限 | 生产数据库（口令随审计受限存储；会话只存 SHA-256 摘要）、部署密钥配置 | 专用保管；访问审计；不写入日志与文档 |
| APK 签名密钥与私钥 | 受限 | `android/ntu-shower.keystore`（gitignore）+ 异地备份 | 加密存储；访问审计；备份与轮换 |
| 数据库、发布物、备份 | 机密 | 服务器数据目录；备份在 R2 备份桶 | 最小权限（独立备份令牌）；恢复演练；备份加密暂不执行——例外见 ADR-0018 |
| 源代码、测试、协议 Schema | 内部 | 仓库 | 按仓库权限管理；不包含真实个人信息 |

数据分级方案由本节规定；本表只记录本项目的资产实例。

### 信任边界

| 边界 | 一侧 | 另一侧 | 控制 |
|---|---|---|---|
| 设备边界 | Android 中控设备 | 校园网络 | 设备身份、TLS、服务端信任名单、命令审计 |
| 网络边界 | 校园网络与公网 | 服务端 | 平台 Caddy 入口、TLS、防火墙、应用内限流 |
| 管理边界 | 浏览器 | 服务端 | Casdoor OIDC（Authorization Code + PKCE）、服务端会话 Cookie、项目角色与 OPA 判定、审计 |
| 消费边界 | API 调用方 | 服务端 | 公开接口与受保护接口分离；Casdoor access token（Bearer）+ 项目成员授权与 OPA 判定 |
| 设备调试边界 | 运维者 | 设备 root shell 与 ADB | 按需开启、一次性 nonce、仅回环、空闲回收、审计 |

设备物理接触假设：设备位于浴室现场，攻击者取得物理接触后可读取设备存储、操作 root shell 或替换 APK。
依赖物理安全的控制必须写明这个前提；远程控制不能假设设备端绝对可信。

### 威胁模型

威胁分类使用 STRIDE：身份伪造、数据篡改、否认、信息泄露、拒绝服务、权限提升。每个改动安全控制、
数据删除、设备控制或 OTA 的变更必须更新本节并记录剩余风险。

| 威胁 | 场景 | 控制 | 剩余风险 |
|---|---|---|---|
| 身份伪造 | 未授权设备连接网关；调用方伪造身份 | 设备身份与信任名单；Casdoor OIDC / JWT 签名校验；服务端会话；统一 PEP 与 OPA 默认拒绝；TLS | 设备标识不是第二凭据；物理接触设备后可冒用 |
| 数据篡改 | 修改审计、会话、配置或项目授权数据；经释放动作提前改写浴室数据库 `closeTime` | 数据库约束；审计只追加；配置登记表校验；备份校验；权限写操作审计；释放需 `session:release`、状态快照校验与设备端条件 UPDATE | 拥有数据库写权限的运维者可以改库；审计记录不是不可抵赖证据；释放命令超时后提前的 `closeTime` 不恢复，设备恢复后仍可能自动结算（见 ADR-0032） |
| 否认 | 调用方否认执行过操作 | 接口审计记录授权主体（`subject_type`、`subject_id`、`username`、`name`）、OAuth 客户端（`client_id`）与认证方式（`auth_method`）、凭据摘要（`credential_hash`）、来源 IP、请求与结果；命令流水与后台任务通过 `trace_id` 与触发请求或自动化执行串联；角色与成员变更审计 | 单运维者环境缺少独立第三方见证；迁移前历史审计行主体字段为空，凭据摘要无法反推身份 |
| 信息泄露 | 日志、错误、备份或前端泄露个人信息 | 日志脱敏；错误不返回内部细节；备份完整性校验与独立令牌；访问最小权限 | 备份不提供保密性（ADR-0018）；会话 Cookie 为 HttpOnly，脚本不可读；XSS 仍可能以会话身份发请求，依赖 XSS 防护与 SameSite |
| 拒绝服务 | 高频请求、超大上传、长连接占满 | 应用内限流；请求体上限；队列有界；连接数限制 | 单机部署；大规模流量仍可造成服务不可用；OPA 不可用时按默认拒绝处理 |
| 权限提升 | 普通身份调用管理面；设备端命令越权 | 项目成员角色与设备范围；统一 PEP 调用 OPA；URL 不表达权限；默认拒绝；命令白名单 | 令牌或会话被窃取后拥有其主体被授予的项目权限与设备范围 |

### 身份与授权控制

身份与授权边界见「鉴权模型（auth）」、[ADR-0030](adr/0030-casdoor-oidc-auth.md)
与 [ADR-0031](adr/0031-casdoor-opa-authorization.md)；控制要求如下：

- 公开访问边界明确限定为：`GET /api/v1/devices`（精简设备清单）、`GET /api/v1/doors`、
  `GET /ota/manifest`、`GET /api/v1/ota/releases/{version}/download`、认证入口
  （`/api/v1/auth/login`、`/api/v1/auth/callback`、`/api/v1/auth/logout`、
  `POST /api/v1/auth/backchannel-logout`）、`/healthz` 与问题类型文档
  `/problems/{problem_code}`；`POST /api/v1/devices/enroll` 使用独立设备注册令牌。
  `GET /api/v1/auth/me` 要求已认证身份但不需要项目权限；其余接口均要求 Casdoor
  access token 或管理台服务端会话 Cookie，并经 OPA 判定。
- 认证只解析身份：Casdoor 签发令牌，OAuth `scope` 不承载业务权限；用户主体为 OIDC
  `sub`，外部应用主体为令牌 `azp`（Casdoor Client Credentials 令牌的 `type` 为
  `application`，其 `sub` 是所有者与应用名，不作为主体标识）。
- 所有受保护端点统一经 FastAPI PEP 构造授权请求并调用 OPA Data API；OPA 是唯一
  PDP，默认拒绝；OPA 不可用、超时或响应无效时返回 `503 auth-unavailable`，不回退
  到其他判断路径。
- 项目成员、角色、权限与设备范围保存在项目 SQLite（PIP）；成员、角色或设备范围变更
  在下一次请求生效，管理台「成员与权限」写操作同样经 OPA 判定并记录审计。
- 账号、口令、登录与令牌签发由 Casdoor 管理；本服务只保存服务端会话、后端注销防重放
  记录与项目授权/业务数据。
- 管理台与外部调用方使用同一套授权判断与审计；不存在绕过审计的特权通道。
- 会话生命周期：空闲超时 + 滑动续期 + 绝对超时，全部服务端强制（OWASP Session CS）。
- 凭据不可枚举；只通过 TLS 传输；不写入日志与文档。

授权实现入口：`server/app/modules/auth/`。权限字典：`server/app/modules/auth/permissions.py`
（唯一出处）。OPA 策略与部署：独立仓库 `opa`。

### 密钥与凭据

- APK 签名密钥位于 `android/ntu-shower.keystore`（gitignore），签名配置在 `android/keystore.properties`；
  备份与恢复步骤见 [runbook.md](runbook.md)。
- 生产配置由 Compose 的 `env_file` 注入；`.env` 不入库；仓库只保留 `.env.example` 的键名与占位符。
- 密钥必须有唯一保管人、异地备份、访问记录与轮换方案。轮换不得中断服务。
- 密钥、口令、令牌与签名材料不得写入代码、镜像、日志、文档、测试与提交信息。
- 签名密钥丢失会导致所有在网设备无法覆盖安装，必须物理接触重装。备份必须定期校验。

### 设备与远程操作

- 设备端只申请必要权限；无障碍服务、root shell 与开机自启都是受控能力。
- 远程调试通道按需开启、一次性 nonce、仅绑定回环地址、空闲回收并审计；不对公网开放任何端口。
- 设备端敏感数据保存在应用私有目录；共享存储不写入口令、令牌与完整学号。
- 设备日志不包含口令、令牌、完整学号与剪贴板内容。
- OTA 必须校验版本、校验和与签名；安装失败停止重试并留下记录。
- 设备控制命令必须有授权、超时、终态与审计；不得留下未定义的物理状态。
- 浴室 App 数据库默认只读；唯一受控写入为 `session.release` 在 `paused`/`waiting` 且通过快照与字段校验后更新 `closeTime`，边界见 [ADR-0032](adr/0032-bath-db-release.md)。
- 命令执行使用参数数组与固定路径；不得拼接未校验的输入，SQL 值必须按 SQLite 字面量规则转义。

### Web 与 API

- 全站使用 HTTPS；HTTP 自动跳转 HTTPS。
- 平台 Caddy 统一配置 HSTS、`X-Content-Type-Options`、`X-Frame-Options`、`Referrer-Policy`
  与内容安全策略（CSP）；API 速率限制在应用内实现。
- 身份标识只通过加密通道传输；不放在 URL 查询参数中。
- 跨源访问默认同源；需要跨源时使用允许列表，不使用通配符。
- 错误响应使用 RFC 9457 问题详情；不返回堆栈、SQL、内部路径与密钥。
- 关键接口有请求大小限制；资源耗尽返回明确错误。
- 前端不使用未转义的外部内容写入 `innerHTML`；所有输出按上下文编码。
- 网页端会话 Cookie 由浏览器自动携带，HttpOnly + SameSite=Lax，HTTPS 部署带 Secure；
  XSS 防护是会话不被滥用的前提。OIDC 授权事务 Cookie 独立签名，有效期 10 分钟。

### 供应链

- 运行依赖与开发依赖分开声明；生产版本锁定在 `uv.lock`，开发工具走 PEP 735 `[dependency-groups]`。
- 依赖漏洞扫描进入发布检查；高危与严重漏洞修复前不得发布。
- 发布物有校验和；APK 使用正式签名；下载方必须校验。
- 构建环境与发布权限最小化；构建脚本变更按高风险变更审阅。

### 日志、审计与隐私

- 审计覆盖身份变更、权限变更、配置变更、发布、回滚、数据修正与设备控制命令。
- 接口审计行记录认证解析出的三个维度：授权主体（`subject_type`、`subject_id`、`username`、
  `name`）、OAuth 客户端（`client_id`）与认证方式（`auth_method`：`session`、`bearer`、
  `device_enrollment`、`authorization_code`、`logout_token`、`none`），并记录凭据摘要
  （`credential_hash`，凭据摘要前 12 位，不存明文）；匿名请求、无效凭据与迁移前历史行的
  主体字段为空，历史 `actor_kind` 已按迁移 `b7d1e4a9c2f6` 映射。管理台会话绑定登录
  OAuth 客户端的 `client_id`。命令流水与后台任务记录 `trace_id`：HTTP 触发的操作沿用请求
  trace-id，无 HTTP 来源的后台任务生成新的 trace-id，三类审计记录按 `trace_id` 串联。
  命令流水查询按 `trace_id` 读取同一追踪下最新接口调用的认证上下文，回填发起主体与 OAuth
  客户端；无 HTTP 来源的后台任务没有关联接口调用，主体字段为空。命令来源与认证主体独立：
  `command_audits.origin` 在命令写入时由执行上下文显式记录，HTTP 入口为 `api`，后台任务
  为 `模块.任务` 稳定标识（`power.reconcile`、`power.reassign`、`session.scheduler.*`、
  `bridge.session_end`）；历史行为空，不按追踪标识反推来源。
- 接口审计对查询串与 JSON 请求/响应体中的认证凭据字段脱敏为 `[REDACTED]`（字段清单见
  `app/infrastructure/audit.py`）；其余字段原文记录，不截断。
- 审计记录只追加；访问最小权限；导出记录；保留期由配置项 `audit_retention_days` 定义
  （默认值见 `app/core/config.py`）。
- 设备端落盘文件全部有界，无需人工清理；数据库由 `infra` 的每日主机任务生成 SQLite
  快照并上传 R2（见 [runbook.md](runbook.md)）。
- 日志是事件流；不包含口令、令牌、密钥与完整敏感请求体（学号按业主裁定为公开信息，可入日志）。
- 审计表为受限存储：请求体与命令参数保留原文，包括浴室口令；仅最小权限可读，导出操作记录事件。
  stdout 日志不写这些字段。
- 只收集完成功能所需的最少个人数据；个人数据有明确用途、保留期与访问权限。
- 个人数据不写入文档、测试、日志与提交信息；必要展示必须脱敏。
- 数据导出与删除经过批准并记录；第三方共享说明目的、范围与保护措施。
- 新增个人数据字段或新增处理目的时执行隐私影响评估。

### 验证与证据

| 控制 | 验证方式 | 状态 |
|---|---|---|
| Web 应用安全 | OWASP ASVS 5.0.0 适用条目 | 待建立评估记录 |
| 移动应用安全 | OWASP MASVS 2.1.0 适用条目 | 待建立评估记录 |
| 依赖漏洞扫描 | 持续集成 | 已执行（`uv run pip-audit`，OSV） |
| 秘密扫描 | 持续集成 | 已执行（gitleaks，全历史） |
| 内容安全策略 | 平台 Caddy 响应头 | 已部署并验证响应头 |
| API 速率限制 | 应用内中间件：按凭据哈希与客户端地址分桶，常规 60 r/s 且 1800/min，登录跳转 5 r/s 且 60/min | 0.8.22 起部署；行为探针待补 |
| APK 签名 | 发布检查 | 已执行 |
| 服务端发布物校验和 | 发布检查 | 待建立 |
| 威胁模型复核 | 每个高风险变更与年度复核 | 本文件为初始版本 |
| 备份恢复演练 | 每季度 | 见 [runbook.md](runbook.md) |
| 安全事件复盘 | 每个 SEV1 与 SEV2 | 见 [runbook.md](runbook.md) 的「复盘」 |

“待建立”不是长期豁免；在建立前按 [AGENTS.md](../AGENTS.md) 的「审阅」人工审阅，并在发布记录中留下证据。
控制状态变化时更新本表。

安全事件的处置步骤见 [runbook.md](runbook.md) 的「安全事件响应」。

## 签名

`android/ntu-shower.keystore`（RSA 2048，有效期至 2056；别名与口令由密钥保管方提供）。
**必须直接采用正式证书的原因及其失效后果，见 [ADR-0013](adr/0013-ota.md)。**

证书指纹（SHA-256，OTA 时设备端校验用）：`72ac1447302225b16a621be9461c6202c4796f787acc780b376b75c2572b7fb5`

## 设备上的旧系统组件（卸载前必读）

迁移期间设备上仍存在旧系统组件。在**仍保留这些组件的设备上**，它们属于有意保留的路径，并非无效残留数据：

| 包 | 归属 | 说明 |
|---|---|---|
| `com.ryanliu.ntushower` | 本项目 | 主力 agent |
| `com.ntu.remoteshower.showeragent` | 旧系统 | 迁移期保留；**2F 已卸载** |
| `com.ntu.remoteshower.adbtunnel` | 旧系统 | 迁移期保留；**2F 已卸载** |
| `com.datalook.bath` | 浴室 App | 被控对象，不可动 |

**2026-10-25**：2F 浴室（设备标识不入文档）经人工确认卸载上述两个旧包，设备上仅保留本项目；
1F/3F–6F 未动。卸载**只由人显式决定并手动执行**，不写自动卸载脚本，也不在部署流程里代为清理。

**调试时必须知道的一件事**（真机实测结论，以仍保留旧组件的设备为前提）：旧系统的两个无障碍服务
与本项目的 `A11yService` **同时处于启用状态**。UI 自动化出现随机异常时，先排除旧组件干扰，
再怀疑本项目代码。**本项目不读取、不写入、不依赖旧系统的任何资源。**
