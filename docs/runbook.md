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
| 数据目录 | `/opt/ntu-shower/data`（`ntu-shower.db`、`voice/`、`ota_releases/`；属主 33:33） |
| 发布记录 | `/opt/infra/state/ntu-shower.json`（current/previous 的 SHA、镜像 digest 与时间） |
| 备份 | `infra` 的 `backup.timer` 每日 05:00 生成 SQLite 转储并写入 restic 仓库 |

应用不发布公网端口；只有调试桥段绑定在主机回环（`127.0.0.1:15555-15564`）。

## 部署资产

应用仓库只保留应用级资产；入口、TLS、主机与备份配置归 `infra`。

| 文件 | 服务器位置 | 生效方式 |
|---|---|---|
| 根目录 `compose.yaml` | `/opt/ntu-shower/compose.yaml` | 随发布 SHA 检出；`deploy.sh` 重建容器 |
| `deploy/publish_apk.ps1` | 不上服务器：本地工具 | `.\deploy\publish_apk.ps1 -Token <管理员的 API Bearer 凭据>` |

## 痕迹取回（出问题时按设备 + 时间段还原现场）

三层痕迹，以 `command_id` 与 `trace_id` 贯通（标准见 docs/adr/「可观测性」）：

```bash
# ① HTTP/网关审计（谁、何时、调了什么、结果）。管理面凭 Bearer 密钥
#    （管理台用户页签发，服务端只存哈希）
curl -s -H "Authorization: Bearer <ntushower_密钥>" \
  "https://ntu-shower.ryanliu.cn/api/v1/audit/calls?device_id=<设备>&limit=100"

# ② 命令级审计（trace_id 与 ① 互通）
curl -s -H "Authorization: Bearer <ntushower_密钥>" \
  "https://ntu-shower.ryanliu.cn/api/v1/audit/commands?device_id=<设备>"

# ③ 设备端命令痕迹（与 ② 同一 command_id 呼应）
#    经管理台设备页的命令执行，或 bridge shell：
tail -n 50 /sdcard/ntu-shower/device.log     # JSONL：受理/重复/结果/网关生命周期
tail -n 50 /sdcard/ntu-shower/automation.log # 自动化性能采样
tail -n 50 /sdcard/ntu-shower/crash.log      # 崩溃现场

# ④ 应用 stdout（journald，JSON 事件流，含 trace_id 可与 ① 对上）
ssh root@ryanliu.cn 'journalctl CONTAINER_NAME=ntu-shower-ntu-shower-1 --since "1 hour ago" --no-pager' \
  | grep '"trace_id":"<trace-id>"'
```

保留期：`api_calls` 表按 `audit_retention_days` 每日自动清理；OTA 发布按
`ota_release_keep` 裁旧。默认值都见 `server/app/core/config.py`。设备端各落盘文件全部有界，无需人工清理。

## 发布准备

发布准备在本地完成；生产部署见下一节。

1. 更新版本号：`server/app/core/version.py`、`server/pyproject.toml`、`android/app/build.gradle.kts`
   三处一致（由 `tests/test_version_consistency.py` 强制）。
2. 更新 `CHANGELOG.md`；破坏性变更单列并给出升级步骤。
3. 跑全量质量门 `sh scripts/check.sh`；设备端另跑
   `./gradlew detekt :app:lintDebug :app:testDebugUnitTest :app:jacocoUnitTestCoverageVerification`。
4. 构建发布物并校验校验和与签名。
5. 按「部署」执行部署与部署后验证。
6. 创建带注释的 `v<版本>` 标签并推送；用 `CHANGELOG.md` 对应章节创建 GitHub Release。

## 部署

**自动路径（默认）**：推送 `main` → CI 构建并推送镜像 → 签名调用 webhook → `deploy.sh`
校验配置、按提交 SHA 与镜像 digest 检出并重建容器 → 健康检查通过后写入发布记录；失败时
按上一份记录自动回退。

**手动路径（回滚、CD 不可用时）**：

```bash
# 回滚到上一发布；再次执行回到回滚前的版本
ssh root@ryanliu.cn '/usr/local/bin/deploy.sh ntu-shower rollback'

# 按当前发布重建容器（env 变更后）
ssh root@ryanliu.cn '/usr/local/bin/deploy.sh ntu-shower redeploy'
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

迁移由编排内置：compose 里的 `migrate` 服务在业务容器启动**之前**跑
`alembic upgrade head`（`depends_on: service_completed_successfully`——迁移失败业务容器
不会拉起，日志在 `ntu-shower-migrate-1` 容器里单独可查）。日常部署不需要任何手动迁移
步骤；库已是 head 时 migrate 为 no-op（Exited 0）。

### 表结构变更（单基线）

表结构的唯一事实来源是 `server/migrations/versions/` 的基线迁移，不是模型定义本身。
模型改了而迁移没改，`tests/test_migrations.py` 当场红（`alembic check` 检测模型与迁移库的差异）。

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
- **历史重算**：原始帧不落库，派生层是唯一记录——规则口径变更无法对既有历史重算
  （ADR-0003 后记）。更早的历史在备份的旧系统原始库里；v1→v2 切换期的重放与
  核对工具已随旧持久化层一并移除（git 历史可查）。
- **验证记录**：2026-11-09 实测空库 `alembic upgrade head` 建出全部表、`alembic check` 无差异；
  2026-10-04 历史导入演练 36168 帧 → 会话 5625 / 段 9676，越界检查全 0。两条由
  `test_migrations.py` 常驻看守。

生产排障（migrate 失败、业务容器未启动时）：`docker logs ntu-shower-migrate-1` 看失败
原因；修复后重新发布。回滚 = `deploy.sh ntu-shower rollback` 并恢复备份库（见「备份与恢复」）；
迁移不设旧库兼容脚本——零兼容策略下回滚即恢复备份。

### 注意事项

- 运行时由镜像锁定（`python:3.15.3-slim-bookworm`），CI 测的就是同一份依赖集；"本地通过不代表生产通过"
  的旧预检教训由镜像同一性天然解决（历史教训：3.10 时代 `typing.TypedDict` 被
  pydantic 拒绝，本地全绿线上即崩——那正是当年的 `deploy.sh` 预检存在的理由）。
- 打包与依赖安装不再存在：依赖变更走 pyproject.toml + uv.lock → CI 镜像 → 发布。
- 配置的唯一事实来源是仓库的 `compose.yaml` 与 `infra` 的加密配置；**不要在服务器上直接改**。
- 数据库备份由 `infra` 的主机任务生成快照并上传 R2，应用容器不参与备份。

### v2 运行形态

- 凭据校验在 `accept()` 之后，无效凭据以 RFC 6455 1008 关闭帧拒绝；设备端收到 1008 清凭据后走 claim 自注册换真凭据（决策见 `docs/adr/`）
- `DEVICE_ENROLL_TOKEN` 在 `/opt/ntu-shower/.env`，值与 APK 构建期的 `deviceEnrollToken` 一致；留空即注册通道关闭，装了 APK 的设备会收到 401
- 管理台以账号口令认证（`POST /api/v1/auth/login` 下发签名会话 Cookie）或 Bearer 密钥访问 API；密钥在管理台用户页签发（`ntushower_` 前缀），服务端只存哈希，明文不入库不入档
- OTA 只保留稳定回滚点与当前版本；带缺陷的过渡版按 `DELETE /api/v1/ota/releases/{version}` 下架，发布记录与 APK 文件一起删

### 语音播报前置（voice，启用时一次性）

服务端不再合成语音：规则只是一串固定音频、数字变量与停顿。素材只接受 **44.1kHz
单声道 MP3**（设备端拼流的硬性要求，服务端不转码——ffmpeg 已移出镜像，转码收敛到
上传方）：

```bash
# 本机把任意音频转成合格素材（服务端会校验采样率/声道/时长/体积）
ffmpeg -i in.wav -ac 1 -ar 44100 -b:a 128k out.mp3
# 就绪状态与数字素材齐备性走接口看
curl -sS -H "Authorization: Bearer <ntushower_密钥>" \
  https://ntu-shower.ryanliu.cn/api/v1/voice/status
```

`digits` 列出已标记的 0–9 数字素材，含数字变量的规则要求 0–9 齐全。素材文件在
`data/voice/assets/`，按内容哈希命名，随 `data/` 保留；历史音效源文件在
`data/voice/effects/`。
规则保存返回 `invalid-voice-rule` 时，先看返回的缺失素材或缺失数字，不要在页面上反复重试。

## 备份与恢复

备份由 `infra` 统一管理，运行在主机层；应用仓库不包含备份配置。

- `backup.timer` 每日 05:00 用 SQLite 在线备份 API 生成一致性副本，`PRAGMA integrity_check` 通过后写入
  restic 仓库 `s3:<endpoint>/ryanliu-backup/restic/ntu-shower`（每项目一个仓库）。
- 保留由 restic 策略执行：日备 7、周备 5、月备 12；每次运行 `forget`，周日 `prune`；每次 `check`，
  周日 `check --read-data-subset=5%`。
- 最近一次实测（2026-12-14）：转储 171 MiB，有父快照时备份 15 秒；恢复 37 秒，`PRAGMA integrity_check` 为 ok。
- 恢复：取出最新快照并校验，替换 `/opt/ntu-shower/data/ntu-shower.db` 与其 `-wal`/`-shm`，再执行
  `deploy.sh ntu-shower redeploy`，以 `/healthz` 的 version 与业务读数确认。保留期与凭证见 `infra`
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
  restore latest --target /tmp/restore; \
  sqlite3 /tmp/restore/var/lib/backup/ntu-shower.db "PRAGMA integrity_check;"'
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

备份与恢复链路按季度演练；演练在本地副本或临时目录进行，不在生产机上跑。任一次失败都说明
备份链路已坏，须在下一轮之前修好。

## 故障处置

### OTA 反复下载同一个版本

**症状**：日志每数秒一轮 `WebSocket accepted → GET /ota/manifest → GET /api/v1/ota/releases/<版本>/download`，
设备被反复重装。

**根因**：`force` 发布 + `ota_release_installs` 表无该设备的安装确认 →
每次握手都判定"未安装"→ 永远推送。

```bash
# 诊断：发布记录与安装确认
curl -s -H "Authorization: Bearer <ntushower_密钥>" \
  "https://ntu-shower.ryanliu.cn/api/v1/ota/installs?limit=50"

# 止损：下架该发布（最直接）
curl -X DELETE -H "Authorization: Bearer <ntushower_密钥>" \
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

规则（设备怎么声明、服务端怎么比对、空数组为什么放行）见 `docs/adr/`「协议与契约」。
**排查**：若某命令被拒且 `reason_code=device.unsupported_action`，先看设备声明里有没有它：

```bash
curl -s -H "Authorization: Bearer <ntushower_密钥>" \
  https://ntu-shower.ryanliu.cn/api/v1/devices/runtime | python3 -m json.tool
```

### 设备离线

```bash
curl -s -H "Authorization: Bearer <ntushower_密钥>" \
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

### 语音播报不响

1. **规则是否匹配**：设备、学号两个维度各自具体或「全部」（`*`），具体压过通配
   （先设备、后学号维度），同档内设备集合更小者优先、再比学号集合；「全部学号」的规则若把这个学号
   放进了排除名单；规则停用或没有规则就不会下发。看 `/api/v1/voice/deliveries`
   有没有对应记录。
2. **事件是否过期**：超过 60 秒（服务端常量 `VOICE_EVENT_MAX_AGE_S`）的事件会被跳过，
   离线积压导致过期会跳过；
   规则保存后的预下载失败只让首次播放现场下载；设备日志看 `audio.prepared` /
   `audio.prefetch-failed`，页面「最近推送」的 `downloaded` 表示本次播放是否走了下载。
3. **命令是否到达设备**：审计页看 `voice.play` / `voice.prepare` 的 status 与
   reason_code；离线是 `device.offline`，旧 APK 是 `device.unsupported_action`。
4. **素材是否就绪**：`/api/v1/voice/status` 看 `digits`；含数字
   变量的规则要求 0–9 齐全。
5. **规则引用是否完整**：被规则引用的素材删不掉；若库被外部动过，事件解析会失败并在
   服务端日志记 `voice.rule-invalid`，页面「最近推送」不会有该事件的成功记录。
6. **设备是否真的在播**：设备 `device.log` 看 `audio.played` / `audio.play-failed` /
   `audio.volume-restored`；音量恢复失败会保留待恢复标记，下次启动或播放前再试。
   规则行的「推送」按钮可不等事件、立即在指定设备上真播一遍，用于现场验证。
   `voice.clip_download_failed` 多出现在规则刚保存、预下载还没完成时——播放自身只有
   60 秒下载预算；等后台预下载完成后重试，或减少单条规则引用的素材。
7. **和浴室 App 的提示音重叠**：设备播放前会自动检测 `STREAM_MUSIC` 上的浴室提示音，
   等它结束再播，不需要逐条配延迟。看设备日志 `audio.bath-wait` 的 `waited_ms`；
   出现 `audio.bath-wait-timeout` 说明等待超过 15 秒（设备端常量
   `VOICE_BATH_WAIT_MAX_MS`），检查浴室 App 是否卡在循环播放。网页「最近推送」的下发/完成时刻、分段与
   `downloaded` 用于区分链路慢、现场下载还是设备播放慢。

### 调试通道（ADB 桥）

**按需开、到点自动关**：手动触发才开，空闲或到达寿命上限由服务端回收。

```bash
# 打开（设备侧会 root 开启 adbd）
curl -X POST -H "Authorization: Bearer <ntushower_密钥>" \
  https://ntu-shower.ryanliu.cn/api/v1/devices/<id>/bridge/open
# 本地隧道 + adb
ssh -N -L 15555:127.0.0.1:15555 root@ryanliu.cn &
adb connect 127.0.0.1:15555 && adb devices

# 查看状态：含 expires_in_s（距寿命到点还有多久）
curl -s -H "Authorization: Bearer <ntushower_密钥>" \
  https://ntu-shower.ryanliu.cn/api/v1/devices/<id>/bridge
# 用毕关闭
curl -X POST -H "Authorization: Bearer <ntushower_密钥>" \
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
.\deploy\publish_apk.ps1 -Token <ntushower_密钥>
```

脚本自己从 `android/app/build.gradle.kts` 读版本号、跑门禁、构建、上传（带 `-SkipBuild`
可用已构建的 APK）。**版本号不手填**：手填等于把手里的值复制一次，而 OTA 覆盖安装要求新旧
版本可比，填错的表现是设备不升级或反复升级，偏静默。版本号在哪几处、为什么合并不了，
见 `docs/adr/`「OTA 与版本」。

响应里的 `notified_devices` 非空即表示在线设备已收到通知。设备会自行下载安装并重连，
无需人工介入——实测约 10 秒完成。

### 升级循环（设备反复断开重连、版本不动）

签名：`/ota/manifest` 请求暴增 + 同一台设备反复"接入→断开"、`ota_release_installs`
里同一版本出现多条记录。2026-10-24 全线发生过：发布登记 0.4.40、APK 字节里却是
0.4.39/83，设备 `pm install` Success 而版本不变，永远"有新版"。

处置顺序：**先下架止血**（`DELETE /api/v1/ota/releases/<version>`，设备停手回到当前
版本），再查原因。服务端发布接口会解析 APK 内容版本并拒绝不一致的发布——那条
路走通了说明发布本身没问题；设备端同一版本重试 3 次后也会停在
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
