# 运维手册

本册只写**已实际执行验证过**的步骤。每步标注验证方式；未验证的步骤不得写入。

## 拓扑

入口、发布、回滚与备份由 `infra` 仓库统一管理；本册只写应用侧的操作与验证。

| 项 | 值 |
|---|---|
| 入口 | `https://ntu-shower.ryanliu.cn`（平台 Caddy 反代容器 8000） |
| 服务器 | `root@ryanliu.cn`；项目目录 `/opt/ntu-shower`（按发布 SHA 检出） |
| 运行形态 | Docker Compose：`migrate` 先执行 `alembic upgrade head`，`ntu-shower` 通过健康检查后提供服务 |
| 镜像 | ACR 单一 `main` 标签，按发布记录的 digest 固定 |
| 配置 | `/opt/ntu-shower/.env`（由 SOPS 解密生成，600）；`compose.env` 提供 `IMAGE`（600） |
| 数据目录 | `/opt/ntu-shower/data`（`ntu-shower.db`、`ota_releases/`；属主 33:33） |
| 发布记录 | `/opt/infra/state/ntu-shower.json`（current/previous 的 SHA、镜像 digest 与时间） |
| 备份 | `infra` 的 `backup.timer` 每日 05:00 生成 SQLite 转储并写入 restic 仓库 |

应用不发布公网端口；只有调试桥段绑定在主机回环（`127.0.0.1:15555-15564`）。

## 部署资产

应用仓库只保留应用级资产；入口、TLS、主机与备份配置归 `infra`。

| 文件 | 服务器位置 | 生效方式 |
|---|---|---|
| 根目录 `compose.yaml` | `/opt/ntu-shower/compose.yaml` | 随发布 SHA 检出；`deploy` 重建容器 |
| `deploy/publish_apk.ps1` | 不上服务器：本地工具 | `.\deploy\publish_apk.ps1 -Token <Casdoor access token>` |

## 痕迹取回（出问题时按设备 + 时间段还原现场）

三张审计表、设备端痕迹与 stdout 事件流以 `command_id` 与 `trace_id` 贯通（标准见 docs/adr/「可观测性」）：

```bash
# ① HTTP 审计（谁、经哪个 OAuth 客户端、何种认证方式、何时、调了什么、结果）。管理面需具备 audit:read 权限的成员 access token
#   可按 auth_method、subject_type、subject_id、client_id 过滤；api_calls 不关联设备，不接受 device_id
curl -s -H "Authorization: Bearer <Casdoor access token>" \
  "https://ntu-shower.ryanliu.cn/api/v1/audit/calls?subject_type=user&limit=100"
#   认证方式：session / bearer / device_enrollment / authorization_code / logout_token / none
curl -s -H "Authorization: Bearer <Casdoor access token>" \
  "https://ntu-shower.ryanliu.cn/api/v1/audit/calls?auth_method=bearer&client_id=<client_id>&limit=100"

# ② 命令级审计（trace_id 与 ① 互通）
curl -s -H "Authorization: Bearer <Casdoor access token>" \
  "https://ntu-shower.ryanliu.cn/api/v1/audit/commands?device_id=<设备>"

# ③ 后台任务审计（trace_id 与 ① ② 互通；无 HTTP 来源的后台任务使用新生成的 trace-id）
curl -s -H "Authorization: Bearer <Casdoor access token>" \
  "https://ntu-shower.ryanliu.cn/api/v1/audit/job-runs?device_id=<设备>"

# ④ 设备端命令痕迹（与 ② 同一 command_id 呼应）
#    经管理台设备页的命令执行，或 bridge shell：
tail -n 50 /sdcard/ntu-shower/device.log     # JSONL：受理/重复/结果/网关生命周期
tail -n 50 /sdcard/ntu-shower/automation.log # 自动化性能采样
tail -n 50 /sdcard/ntu-shower/crash.log      # 崩溃现场

# ⑤ 应用 stdout（journald，JSON 事件流，含 trace_id 可与 ① 对上）
ssh root@ryanliu.cn 'journalctl CONTAINER_NAME=ntu-shower-ntu-shower-1 --since "1 hour ago" --no-pager' \
  | grep '"trace_id":"<trace-id>"'
```

迁移前的 `api_calls` 历史行没有主体字段，令牌凭据仅保留摘要前 12 位，无法反推身份；历史行不重写。

保留期：`api_calls` 表按 `audit_retention_days` 每日自动清理；OTA 发布按
`ota_release_keep` 裁旧。默认值都见 `server/app/core/config.py`。设备端各落盘文件全部有界，无需人工清理。

## 发布准备

发布准备在本地完成；生产部署见下一节。

1. 更新版本号：`server/app/core/version.py`、`server/pyproject.toml`、
   `android/app/build.gradle.kts` 三处由 `tests/test_version_consistency.py` 强制一致；
   `server/uv.lock` 的项目版本由 `uv lock --check` 校验。
2. 更新 `CHANGELOG.md`；破坏性变更单列并给出升级步骤。
3. 执行全量质量检查 `sh scripts/check.sh`；设备端另行执行
   `./gradlew detekt :app:lintDebug :app:testDebugUnitTest :app:jacocoUnitTestCoverageVerification`。
4. 构建发布物并校验校验和与签名。
5. 按「部署」执行部署与部署后验证。
6. 创建带注释的 `v<版本>` 标签并推送；用 `CHANGELOG.md` 对应章节创建 GitHub Release。

## 部署

部署前置：`opa` 服务已按独立 `opa` 仓库发布并在内部 `web` 网络可达；加密配置包含
`OPA_URL`、`CASDOOR_ORGANIZATION` 与首位管理员的 `BOOTSTRAP_ADMIN_SUBJECT`。

**自动路径（默认）**：推送 `main` → CI 构建并推送镜像 → 签名调用 webhook → `deploy`
校验配置、按提交 SHA 与镜像 digest 检出并重建容器 → 健康检查通过后写入发布记录；失败时
按上一份记录自动回退。

**手动路径（回滚、CD 不可用时）**：

```bash
# 回滚到上一发布；再次执行回到回滚前的版本
ssh root@ryanliu.cn '/usr/local/bin/deploy ntu-shower rollback'

# 按当前发布重建容器（env 变更后）
ssh root@ryanliu.cn '/usr/local/bin/deploy ntu-shower redeploy'
```

部署后验证：

```bash
# healthz 的 version 字段证明目标版本生效（不止在运行）
curl -fsS https://ntu-shower.ryanliu.cn/healthz
ssh root@ryanliu.cn 'docker ps --filter name=ntu-shower --format "{{.Names}}\t{{.Status}}"'
ssh root@ryanliu.cn 'journalctl CONTAINER_NAME=ntu-shower-ntu-shower-1 -n 20 --no-pager'
```

- 重建窗口内设备会自动回连；断电时段的设备在上电后回连，以日志出现
  `WebSocket /gateway/device` 为准。
- `migrate` 失败时业务容器不会拉起，失败日志在 `ntu-shower-migrate-1` 容器。

## 数据库迁移

迁移由编排内置：compose 中的 `migrate` 服务在业务容器启动**之前**执行
`alembic upgrade head`（`depends_on: service_completed_successfully`——迁移失败业务容器
不会拉起，日志在 `ntu-shower-migrate-1` 容器里单独可查）。日常部署不需要任何手动迁移
步骤；库已是 head 时 migrate 为 no-op（Exited 0）。

### 表结构变更（单基线）

表结构的唯一事实来源是 `server/migrations/versions/` 的基线迁移，不是模型定义本身。
模型修改而迁移未更新时，`tests/test_migrations.py` 会立即失败（`alembic check` 检测模型与迁移库的差异）。

开发侧流程：

```bash
# 删除旧基线，对空库重新 autogenerate（alembic 拒绝在已有表的库上生成）
rm server/migrations/versions/*.py
DATABASE_URL=sqlite:///<空库路径> alembic revision --autogenerate -m "<主题>"
# 人工核对生成的 op（autogenerate 对索引与约束的增删有盲区），再验证：
alembic upgrade head && alembic check
```

- **应用**：部署时 compose 的 `migrate` 服务先于业务容器执行 `alembic upgrade head`，
  失败则业务容器根本不拉起；不在服务器上手动执行迁移。
- **涉及既有数据的变更**：写一次性脚本，先在备份副本上演练
  （`DATABASE_URL=sqlite:///<副本>` 后 `alembic upgrade head`），起一次应用冒烟并核对关键读数；
  生产由 `migrate` 服务执行 `upgrade head`。
- **历史重算**：原始帧不写入数据库，派生层为唯一记录；规则口径变更后无法对既有历史重算
  （ADR-0003 后记）。更早的历史在备份的旧系统原始库里；v1→v2 切换期的重放与
  核对工具已随旧持久化层一并移除（git 历史可查）。
- **验证记录**：2026-11-09 实测空库 `alembic upgrade head` 建出全部表、`alembic check` 无差异；
  2026-10-04 历史导入演练 36168 帧 → 会话 5625 / 段 9676，越界检查全 0。两条由
  `test_migrations.py` 常驻看守。

生产排障（migrate 失败、业务容器未启动时）：`docker logs ntu-shower-migrate-1` 看失败
原因；修复后重新发布。回滚 = `deploy ntu-shower rollback` 并恢复备份库（见「备份与恢复」）；
迁移不设旧库兼容脚本——零兼容策略下回滚即恢复备份。

### 注意事项

- 运行时由镜像锁定（`python:3.15.3-slim-bookworm`），CI 测的就是同一份依赖集；"本地通过不代表生产通过"
  的旧预检教训由镜像同一性天然解决（历史教训：3.10 时代 `typing.TypedDict` 被
  pydantic 拒绝，本地检查全部通过但线上失败——这正是此前平台部署预检存在的原因）。
- 打包与依赖安装不再存在：依赖变更走 pyproject.toml + uv.lock → CI 镜像 → 发布。
- 配置的唯一事实来源是仓库的 `compose.yaml` 与 `infra` 的加密配置；**不要在服务器上直接改**。
- 数据库备份由 `infra` 的主机任务生成快照并上传 R2，应用容器不参与备份。

### v2 运行形态

- 凭据校验在 `accept()` 之后，无效凭据以 RFC 6455 1008 关闭帧拒绝；设备端收到 1008 清凭据后走 claim 自注册换真凭据（决策见 `docs/adr/`）
- `DEVICE_ENROLL_TOKEN` 在 `/opt/ntu-shower/.env`，值与 APK 构建期的 `deviceEnrollToken` 一致；留空即注册通道关闭，装了 APK 的设备会收到 401
- 账号与令牌由 Casdoor 管理：管理台完成 OIDC 登录后建立服务端会话，外部调用方持 Casdoor access token 访问 API；OAuth `scope` 只表达标准 OIDC/OAuth 客户端范围（管理台为 `openid profile`），不承载业务权限。
- 生产 Casdoor 组织 `ryanliu` 是统一用户池，组织内各项目使用独立 Application 并共享 SSO 会话；`app-ntu-shower` 用于管理台，`app-ryanliu` 用于账号中心。两者重定向 URI 分别为 ntu-shower 的回调地址/站点根地址与账号中心配置，`app-ntu-shower` 的 Back-Channel Logout 指向 `/api/v1/auth/backchannel-logout`；两应用统一默认组 `ryanliu/normal-user`（组 ID）与 `Token group format = Name (group)`（存储值 `Name`），允许用户从任一应用注册。
- 授权边界按 ADR-0031：Casdoor 不再负责项目角色、业务权限与设备范围，后端不调用 `/api/enforce`；OPA 为唯一 PDP，FastAPI 为统一 PEP，项目 SQLite 保存成员、角色、权限与设备范围（PIP）。Casdoor 中曾用于旧授权模型的 Role、Permission 与 Group 不被本服务读取。
- 必需配置：`OPA_URL` 指向 OPA Data API（容器编排内为 `http://opa:8181`）；`CASDOOR_ORGANIZATION` 指定管理台搜索用户目录的 Casdoor 组织 name；`BOOTSTRAP_ADMIN_SUBJECT` 为首位管理员的 Casdoor 用户 `id`（OIDC `sub`），留空时不初始化管理员。
- 项目角色、权限、成员与设备范围在管理台「成员与权限」页维护；写操作记录审计日志。`user` 主体标识为 Casdoor 用户 `id`，`application` 主体标识为 Casdoor 应用 `clientId`。内置 `admin` 为系统角色，权限由权限目录动态展开，新增权限自动包含，且不可修改或删除；设备范围仍按「全部设备」或显式设备集合维护，新增设备不会自动加入显式集合。OIDC 登录回调会用 Casdoor 身份声明同步已有成员的 `username` 与 `name`；不能删除当前登录成员，也不能删除或降级最后一名系统管理员成员。非项目成员可完成认证，但项目权限为空，管理台显示「无项目权限」。
- 受保护请求由 PEP 按路由显式声明的 `global` / `fleet` / `device` / `device-filter` 资源范围读取项目主体事实并调用 OPA Data API；OPA 不可用、超时或响应无效时默认拒绝并返回 `503 auth-unavailable`；成员、角色与设备范围变更在下一次请求生效，无需重新登录。
- 外部调用方接入：每个调用方在组织 `ryanliu` 建立独立 Application，使用 Client Credentials 获取 access token，并在管理台以该应用 `clientId` 登记 `application` 成员、分配所需角色与设备范围；请求令牌时以 RFC 8707 `resource` 参数指定 `PUBLIC_BASE_URL`。用户委托调用以 OIDC `sub` 作为成员主体标识。
- OTA 只保留稳定回滚点与当前版本；带缺陷的过渡版按 `DELETE /api/v1/ota/releases/{version}` 下架，发布记录与 APK 文件一起删

## 备份与恢复

备份由 `infra` 统一管理，运行在主机层；应用仓库不包含备份配置。

- `backup.timer` 每日 05:00 用 SQLite 在线备份 API 生成一致性副本，`PRAGMA integrity_check` 通过后写入
  restic 仓库 `s3:<endpoint>/ryanliu-backup/restic/ntu-shower`（每项目一个仓库）。
- 保留由 restic 策略执行：日备 7、周备 5、月备 12；每次运行 `forget`，周日 `prune`；每次 `check`，
  周日 `check --read-data-subset=5%`。
- 最近一次实测（2026-12-14）：转储 171 MiB，有父快照时备份 15 秒；恢复 37 秒，`PRAGMA integrity_check` 为 ok。
- 恢复：取出最新快照并校验，替换 `/opt/ntu-shower/data/ntu-shower.db` 与其 `-wal`/`-shm`，再执行
  `deploy ntu-shower redeploy`，以 `/healthz` 的 version 与业务读数确认。保留期与凭证见 `infra`
  仓库 README 的「数据库备份」。

```bash
# 备份状态与最近一次执行
ssh root@ryanliu.cn 'systemctl status backup.timer --no-pager'
ssh root@ryanliu.cn 'journalctl -u backup.service -n 40 --no-pager'
# 立即执行一次
ssh root@ryanliu.cn 'systemctl start backup.service'
# 恢复到临时目录并校验
ssh root@ryanliu.cn 'set -a; . /opt/infra/backup/backup.env; set +a; \
  RESTIC_REPOSITORY="${RESTIC_REPOSITORY_BASE%/}/ntu-shower" restic --insecure-no-password \
  dump latest /var/lib/backup/staging/ntu-shower/sqlite/database/database.db > /tmp/ntu-shower.db; \
  sqlite3 /tmp/ntu-shower.db "PRAGMA integrity_check;"'
```

### keystore（不做自动滚动）

keystore 是**全系统唯一长期绑定物件**：丢失意味着所有在网设备都必须物理接触、卸载重装。
它体积小且不变，因此采用人工副本 + 指纹校验，而不是自动滚动（滚动反而增加误删风险）。

keystore 副本保存在密码管理器与离机介质；服务器侧副本按下表放在
`/var/backups/manual/ntu-shower/ntu-shower.keystore`（600），该目录不存在时先建立再放入。

```bash
# 校验两侧一致（指纹必须相同）
Get-FileHash android/ntu-shower.keystore -Algorithm SHA256    # 本地
ssh root@ryanliu.cn 'sha256sum /var/backups/manual/ntu-shower/ntu-shower.keystore'
```

keystore 的可用性验证：从备份副本执行 `gradlew assembleRelease` 能签名成功
即证明副本可用（签名不匹配的 APK 无法覆盖安装在网设备）。

### 恢复演练

备份与恢复链路按季度演练；演练在本地副本或临时目录进行，不在生产机执行。任一次失败均说明
备份链路存在故障，须在下一轮之前修复。

## 故障处置

### OTA 反复下载同一个版本

**症状**：日志每数秒一轮 `WebSocket accepted → GET /ota/manifest → GET /api/v1/ota/releases/<版本>/download`，
设备被反复重装。

**根因**：`force` 发布 + `ota_release_installs` 表无该设备的安装确认 →
每次握手都判定"未安装"→ 永远推送。

```bash
# 诊断：发布记录与安装确认
curl -s -H "Authorization: Bearer <Casdoor access token>" \
  "https://ntu-shower.ryanliu.cn/api/v1/ota/installs?limit=50"

# 止损：下架该发布（最直接）
curl -X DELETE -H "Authorization: Bearer <Casdoor access token>" \
  https://ntu-shower.ryanliu.cn/api/v1/ota/releases/<版本>
```

**预防**：`mark_installed_upto` 已在设备 hello 时调用（且早于 `latest_for`），
并有回归测试 `test_force_release_not_repushed_after_install_confirmation` 锁定。

### 服务起不来

```bash
ssh root@ryanliu.cn 'docker ps -a --filter name=ntu-shower --format "{{.Names}}\t{{.Status}}"'
ssh root@ryanliu.cn 'journalctl CONTAINER_NAME=ntu-shower-ntu-shower-1 -n 40 --no-pager'
```

- 容器反复重启（Restarting）→ 看日志首屏的异常栈；启动即崩的代码问题按「部署」回滚到
  上一发布。镜像与 CI 测的是同一份依赖集，`PydanticUserError` / `ImportError` 这类
  解释器版本错配在当前形态下应已绝迹——真出现说明镜像构建与 CI 不一致，先查发布记录里的 digest。

### 设备能力集（capabilities）

规则（设备声明方式、服务端比对方式与空数组放行依据）见 `docs/adr/`「协议与契约」。
**排查**：若某命令被拒且 `reason_code=device.unsupported_action`，首先检查设备声明中是否存在该项：

```bash
curl -s -H "Authorization: Bearer <Casdoor access token>" \
  https://ntu-shower.ryanliu.cn/api/v1/devices/runtime | python3 -m json.tool
```

### 设备离线

```bash
curl -s -H "Authorization: Bearer <Casdoor access token>" \
  https://ntu-shower.ryanliu.cn/api/v1/devices/runtime
```

注意 `online` 字段是**最后一次上报值**，与内存中的活动连接分开判断；
以日志中是否有该设备的 `WebSocket /gateway/device` 为准。

### 自动化报 `device.home_unreachable`

设备端 15 秒内没能回到浴室 App 首页，服务端记录该原因码。常见成因：
浴室 App 进程已被系统结束，而拉起仍走只读的主界面入口（`am start` 返回成功但界面不出现）。

0.8.23 起拉起前先探测主进程：进程不存在或免费名单待生效时走 LAUNCHER 完整入口。
仍有该原因码时，按以下顺序看：

```bash
# 进程是否存在（NAME 列严格等于包名才算主进程）
POST /api/v1/devices/<id>/exec  {"command": "/system/bin/ps"}

# 界面停在哪（节点树里有没有 gv_sprinkler）
POST /api/v1/devices/<id>/ui-dump

# 设备端是否记了退出与拉起
POST /api/v1/devices/<id>/exec  {"command": "/system/bin/logcat -d -s A11yService"}
```

### 调试通道（ADB 桥）

**按需开、到点自动关**：手动触发才开，空闲或到达寿命上限由服务端回收。

```bash
# 打开（设备侧会 root 开启 adbd）
curl -X POST -H "Authorization: Bearer <Casdoor access token>" \
  https://ntu-shower.ryanliu.cn/api/v1/devices/<id>/bridge/open
# 本地隧道 + adb
ssh -N -L 15555:127.0.0.1:15555 root@ryanliu.cn &
adb connect 127.0.0.1:15555 && adb devices

# 查看状态：含 expires_in_s（距寿命到点还有多久）
curl -s -H "Authorization: Bearer <Casdoor access token>" \
  https://ntu-shower.ryanliu.cn/api/v1/devices/<id>/bridge
# 用毕关闭
curl -X POST -H "Authorization: Bearer <Casdoor access token>" \
  https://ntu-shower.ryanliu.cn/api/v1/devices/<id>/bridge/close
```

两个上限都是服务端常量（`BRIDGE_PAIR_TIMEOUT_S`——点开桥后建隧道的最长时间，30 秒；
`BRIDGE_MAX_LIFETIME_S`——隧道总寿命，1 小时）。
**隧道本身没有空闲超时**，只由寿命上限保证关闭——
调试通道不该无限期开着。

## 安全事件响应

- 处置顺序：保护人身与设备安全 → 阻止影响扩大 → 恢复服务 → 保留证据 → 根因分析。
- 保留证据：日志、审计、网络记录、文件校验和与时间线。
- 评估影响范围：数据、身份、设备、密钥与外部系统。
- 通知相关方；通知内容准确、可核对，不作推断。
- 恢复后轮换受影响密钥与身份，并验证无残留访问。
- 复盘按下一节「复盘」执行。

## 复盘

- 每个 SEV1 与 SEV2 事件必须复盘。
- 每个发布必须复盘：目标是否达成、发现了什么、下个迭代改什么。
- 复盘针对系统与流程；改进项必须有责任人、期限与验证方式。
- 复盘结论写入事件记录或变更记录。

## 日常任务

### 发布新 APK

```powershell
.\deploy\publish_apk.ps1 -Token <Casdoor access token>
```

脚本从 `android/app/build.gradle.kts` 读取版本号，并执行质量检查、构建与上传（带 `-SkipBuild`
可使用已构建的 APK）。**版本号不得手工填写**：手工填写等同于复制当前值，而 OTA 覆盖安装要求新旧
版本可比，填写错误会表现为设备不升级或反复升级，且缺乏明显提示。版本号所在位置、无法合并的原因，
见 `docs/adr/`「OTA 与版本」。

响应里的 `notified_devices` 非空即表示在线设备已收到通知。设备会自行下载安装并重连，
无需人工介入——实测约 10 秒完成。

### 升级循环（设备反复断开重连、版本不动）

签名：`/ota/manifest` 请求暴增 + 同一台设备反复"接入→断开"、`ota_release_installs`
里同一版本出现多条记录。2026-10-24 全线发生过：发布登记 0.4.40、APK 字节里却是
0.4.39/83，设备 `pm install` Success 而版本不变，永远"有新版"。

处置顺序：**先下架止血**（`DELETE /api/v1/ota/releases/<version>`，设备停手回到当前
版本），再查原因。服务端发布接口会解析 APK 内容版本并拒绝不一致的发布——那条
链路验证通过说明发布本身正常；设备端同一版本重试 3 次后也会停在
`ota.attempts-exhausted`（device.log，设备页可见），恢复方式是修正发布后重推。

### 其他

| 任务 | 命令 |
|---|---|
| 服务状态 | `ssh root@ryanliu.cn 'docker ps --filter name=ntu-shower'` |
| 实时日志 | `ssh root@ryanliu.cn 'journalctl CONTAINER_NAME=ntu-shower-ntu-shower-1 -f'` |
| 备份状态 | `ssh root@ryanliu.cn 'systemctl status backup.timer --no-pager'` |
| 抓设备画面 | `POST /api/v1/devices/<id>/capture`（返回 `data.image_base64`） |
| 远程执行 shell | `POST /api/v1/devices/<id>/exec`，body `{"command": "..."}` |
| 修改设备端时间 | `POST /api/v1/devices/<id>/clock/set`，body `{"datetime": "YYYY-MM-DD HH:MM:SS"}`（设备本地墙钟） |
| 重启本程序 | `POST /api/v1/devices/<id>/app/restart`（不重启整机，也不动浴室 APP） |
| 重启浴室 App | `POST /api/v1/devices/<id>/bath/restart`（先强停再冷启动，会中断进行中的会话） |
| 重启整机 | `POST /api/v1/devices/<id>/reboot` |
