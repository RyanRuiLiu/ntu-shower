# 运维手册

本册只写**已实际执行验证过**的步骤。每步标注验证方式；未验证的步骤不得写入。

## 拓扑

> 平台迁移（2026-12-13 完成）：新服务器由 `infra` 的 `deploy.sh` 部署到 `/opt/ntu-shower`，
> 镜像来自 ACR 单一 `main` 标签并按 digest 固定，配置由 SOPS 解密，入口由 Caddy 反代 8000，
> 备份由 `infra` 的主机任务上传 R2。以下旧服务器拓扑与部署步骤仅在过渡期保留，用于回溯核对。

| 项 | 值 |
|---|---|
| 入口 | `https://<public-domain>`（nginx 443 → 127.0.0.1:8110） |
| 服务器 | `<deploy-user>@<deploy-host>`（SSH 密钥 `<ssh-private-key>`） |
| 运行形态 | Docker Compose（2026-11-06 起）：镜像自 ACR 拉取，`docker compose -f /opt/ntu-shower/compose.yaml up -d` |
| 编排文件 | `/opt/ntu-shower/compose.yaml`（由仓库根 `compose.yaml` 同步；数据路径在 compose 的 `environment` 钉死） |
| 镜像 | `<registry>/<namespace>/ntu-shower:<tag>`（`docker.yml` 双推 GHCR/ACR；tag 双轨 `sha-<短哈希>` 与版本号） |
| 配置 | `/etc/ntu-shower/ntu-shower.env`（容器经 `env_file` 注入，不入库） |
| 数据目录 | `/var/lib/ntu-shower`（`ntu-shower.db`、`voice/`、`ota_releases/`；bind mount 进容器同路径，属主 `ntu-shower`=UID 997） |
| 备份目录 | `/var/backups/ntu-shower/litestream`（LiteStream WAL 实时副本，见「备份与恢复」） |

## 部署资产

部署脚本与配置的唯一事实来源是仓库的 `deploy/` 与顶层 `compose.yaml`；不在服务器上直接改。

| 文件 | 服务器位置 | 生效方式 |
|---|---|---|
| 根目录 `compose.yaml` | `/opt/ntu-shower/compose.yaml` | `NTU_SHOWER_TAG=<tag> docker compose -f /opt/ntu-shower/compose.yaml up -d` |
| `deploy/litestream.yml` | `/etc/ntu-shower/litestream.yml` | `docker compose restart litestream` |
| `deploy/nginx/ntu-shower.conf` | 仅旧服务器：`/etc/nginx/sites-enabled/<public-domain>.conf`（**独立文件，非软链**） | 见「nginx（旧服务器，切换后删除）」 |
| `deploy/publish_apk.ps1` | **不上服务器**：本地工具 | `.\deploy\publish_apk.ps1 -Token <管理员的 API Bearer 凭据>` |

新服务器的入口由 `infra` 仓库的 Caddy 管理，不使用本仓库的 nginx。nginx 内容仅用于旧服务器；
新旧服务器切换完成后删除「nginx（旧服务器，切换后删除）」一节与 `deploy/nginx/`。

## 痕迹取回（出问题时按设备 + 时间段还原现场）

三层痕迹，以 `command_id` 与 `trace_id` 贯通（标准见 docs/adr/「可观测性」）：

```bash
# ① HTTP/网关审计（谁、何时、调了什么、结果）：本机直连后端。
#    管理面凭 Bearer 密钥（管理台用户页签发，服务端只存哈希）
curl -s -H "Authorization: Bearer <ntushower_密钥>"   "http://127.0.0.1:8110/api/v1/audit/calls?device_id=<设备>&limit=100"

# ② 命令级审计（trace_id 与 ① 互通）
curl -s -H "Authorization: Bearer <ntushower_密钥>" "http://127.0.0.1:8110/api/v1/audit/commands?device_id=<设备>"

# ③ 设备端命令痕迹（与 ② 同一 command_id 呼应）
#    经管理台设备页的命令执行，或 bridge shell：
tail -n 50 /sdcard/ntu-shower/device.log     # JSONL：受理/重复/结果/网关生命周期
tail -n 50 /sdcard/ntu-shower/automation.log # 自动化性能采样
tail -n 50 /sdcard/ntu-shower/crash.log      # 崩溃现场

# ④ 应用 stdout（容器 json-file，JSON 事件流，含 trace_id 可与 ① 对上）
ssh <deploy-user>@<deploy-host> 'docker logs ntu-shower --since 1h' | grep '"trace_id":"<trace-id>"'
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

> 平台迁移（2026-12-13 完成）：新服务器由 `infra` 的 `deploy.sh` 部署到 `/opt/ntu-shower`，
> 镜像来自 ACR 单一 `main` 标签并按 digest 固定，配置由 SOPS 解密，入口由 Caddy 反代 8000。
> 本节及「nginx（旧服务器）」保留旧服务器步骤，供回溯核对。

2026-11-06 起服务以 Docker Compose 运行：镜像由 `docker.yml` 在 CI 构建并双推 GHCR/ACR，
服务器只做拉取与拉起。tag 双轨：`sha-<短哈希>`（每个 main 提交各一个）与版本号（每个 `v*` 标签）。
compose 的 `environment` 已把数据路径钉死到挂载点（`/var/lib/ntu-shower/...`），根文件系统只读。

**自动路径（默认）**：main 合并 → `docker` workflow 构建推送镜像 → `deploy` job 以专用部署密钥
（GitHub secrets `DEPLOY_SSH_KEY`/`DEPLOY_HOST`/`DEPLOY_USER`）执行 pull → `up -d` → healthz 探测
（最长 60 秒，失败即 CI 红）。部署序列与下方手动步骤一致，只是由 CI 代为执行。

**手动路径（回滚、CD 不可用时）**：

```bash
# ① 本地：门禁必须全绿（命令见 README.md 的「质量门」，与 CI 逐条对应，此处不复述）；
#    合并进 main 后 CI 自动构建镜像，docker/build job 日志里查本次 tag（形如 sha-1ed250f）。

# ② 服务器：预拉镜像——在停旧服务之前做，拉取期间旧服务照常运行，零停机窗口被压到切换那一步
ssh <deploy-user>@<deploy-host> 'docker pull <registry>/<namespace>/ntu-shower:<tag>'

# ③ 本地：同步编排文件（deploy 资产唯一事实源；协议 schema 随镜像走，不再单独同步）
scp compose.yaml <deploy-host>:/opt/ntu-shower/compose.yaml

# ④ 服务器：切换。停旧容器与拉起新容器之间是唯一的停机窗口（秒级）。
#    NTU_SHOWER_TAG 必填（compose 拒绝空值）。
ssh <deploy-user>@<deploy-host> 'cd /opt/ntu-shower && NTU_SHOWER_TAG=<tag> docker compose up -d'

# ⑤ 服务器：验证。healthz 的 version 字段证明目标版本生效（不止在运行）；
#    设备重连看容器日志的 "WebSocket /gateway/device [accepted]"——设备断电时段切机器的，
#    次日 10:55 上电后自行回连，以日志出现 accepted 为准补一次部署后验证。
ssh <deploy-user>@<deploy-host> 'curl -fsS http://127.0.0.1:8110/healthz; echo; docker ps --filter name=ntu-shower --format "{{.Status}}"'
ssh <deploy-user>@<deploy-host> 'docker logs ntu-shower 2>&1 | tail -20'
```

### nginx（旧服务器，切换后删除）

新服务器的入口由 `infra` 仓库的 Caddy 管理，不使用本仓库的 nginx。以下步骤仅用于旧服务器。

```bash
# 1. 仓库事实源 → 真实值（占位符 <public-domain>/<deploy-host> 填服务器实值），scp 到 /tmp
# 2. 备份现网配置——必须落在 sites-enabled 之外（include 通配会把备份一并加载）
ssh <deploy-user>@<deploy-host> "mkdir -p /var/backups/manual/nginx && cp /etc/nginx/sites-enabled/<public-domain>.conf /var/backups/manual/nginx/conf.bak-$(date +%Y%m%d)"
# 3. 替换 + 语法测试 + 重载
ssh <deploy-user>@<deploy-host> "cp /tmp/ntu-conf-new.conf /etc/nginx/sites-enabled/<public-domain>.conf && nginx -t && (systemctl reload nginx || systemctl restart nginx)"
```

**生效必须用行为探针证明**，`nginx -t` 通过与 reload 退出码都不构成证据——本机曾出现
reload 与直接 HUP 均返回成功、worker 进程却未更换的静默失效（2026-11-17 实证，改
`systemctl restart` 解决，原因未明）：

```bash
ssh <deploy-user>@<deploy-host> "ps -o pid,lstart -C nginx --no-headers"   # worker 启动时间应为刚才
# 限速变更：洪泛探针对照 burst 数字（如登录 1r/s burst=5 + 12 并发 = 6 放行 6 拒绝）
```

失败回滚：把备份 `cp` 回原位并 `systemctl restart nginx`。

部署要点：

- 镜像 tag 由 `NTU_SHOWER_TAG` 注入，**禁止写死 latest**；回滚 = 重新 `up -d` 指向上一个 sha tag。
- `location /` 与 `location /gateway/` 都必须带 WebSocket 升级头；`proxy_read_timeout 3600s`——
  设备网关与实时推送是长连接。
- `limit_req_zone` 的 zone 名 `api` 与其它站点共用 http 上下文，不得与其它站点重名。
- `.env`（生产配置）只在服务器上（`/etc/ntu-shower/ntu-shower.env`，600），不入仓库。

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
  （ADR-0003 后记）。更早的历史在 backups 的旧系统原始库里；v1→v2 切换期的重放与
  核对工具已随旧持久化层一并移除（git 历史可查）。
- **验证记录**：2026-11-09 实测空库 `alembic upgrade head` 建出全部表、`alembic check` 无差异；
  2026-10-04 历史导入演练 36168 帧 → 会话 5625 / 段 9676，越界检查全 0。两条由
  `test_migrations.py` 常驻看守。

生产排障（migrate 失败、业务容器未启动时）：`docker logs ntu-shower-migrate-1` 看失败
原因；修复后重新 `NTU_SHOWER_TAG=<tag> docker compose up -d`。回滚 = 换回旧镜像 tag +
恢复备份库（见「备份与恢复」）；迁移不设旧库兼容脚本——零兼容策略下回滚即恢复备份。

**回滚**（部署后发现问题时，回滚到上一个镜像 tag——一条命令，秒级）：

```bash
ssh <deploy-user>@<deploy-host> 'cd /opt/ntu-shower && NTU_SHOWER_TAG=<上一个tag> docker compose up -d'
```

### 应急回滚（venv+systemd 旧形态）

该形态已退役（2026-11-12）：`ntu-shower.service` 单元与 `/opt/ntu-shower/server` 旧 venv
已删除，回滚只有「指回上一个 sha tag」一条路（见上节）。若 ACR 与 GHCR 同时不可达，
等待镜像源恢复，不再保留本地旧形态后路。

### 注意事项

- 运行时由镜像锁定（`python:3.15.3-slim-bookworm`），CI 测的就是同一份依赖集；"本地通过不代表生产通过"
  的旧预检教训由镜像同一性天然解决（历史教训：3.10 时代 `typing.TypedDict` 被
  pydantic 拒绝，本地全绿线上即崩——那正是当年的 `deploy.sh` 预检存在的理由）。
- 打包与依赖安装不再存在：依赖变更走 pyproject.toml + uv.lock → CI 镜像 → pull。
- 配置（nginx / compose / backup）的唯一事实来源是 `deploy/` 与顶层 `compose.yaml`，
  **不要在服务器上直接改**；改法与同步命令见本文「部署资产」与「nginx（旧服务器，切换后删除）」。
- 数据库备份由 compose 的 `litestream` sidecar 实时复制 WAL（读 `/var/lib/ntu-shower`，与业务容器同宿主路径）。

### v2 切换后的运行形态（已落地）

这台机器由 nginx 反代 8110（顶层单服务 `compose.yaml`），切换不动 nginx。v2 数据层已是唯一通路：

- 凭据校验在 `accept()` 之后，无效凭据以 RFC 6455 1008 关闭帧拒绝；设备端收到 1008 清凭据后走 claim 自注册换真凭据（决策见 `docs/adr/`）
- `DEVICE_ENROLL_TOKEN` 在 `/etc/ntu-shower/ntu-shower.env`，值与 APK 构建期的 `deviceEnrollToken` 一致；留空即注册通道关闭，装了 APK 的设备会收到 401
- 管理台以账号口令认证（`POST /api/v1/auth/login` 下发签名会话 Cookie）或 Bearer 密钥访问 API；密钥在管理台用户页签发（`ntushower_` 前缀），服务端只存哈希，明文不入库不入档
- OTA 只保留稳定回滚点与当前版本；带缺陷的过渡版按 `DELETE /api/v1/ota/releases/{version}` 下架，发布记录与 APK 文件一起删

### 应急回滚到 v1（切换窗口留存的资产）

资产齐备：v1 镜像 tag `sha-c023aeb`（切换前最后构建，2026-11-09 02:09）、v1 库一致性备份（`/var/backups/manual/ntu-shower/cutover-*/`）、切换前的 `.env` 副本（`/var/backups/manual/ntu-shower/ntu-shower.env.pre-cutover`）。回滚顺序：

1. `NTU_SHOWER_TAG=<v1-tag> docker compose down`
2. 用 v1 库备份覆盖 `/var/lib/ntu-shower/ntu-shower.db`，清掉 `-wal` / `-shm` 残留
3. 恢复 `ntu-shower.env.pre-cutover`
4. `NTU_SHOWER_TAG=<v1-tag> docker compose up -d`，以 `healthz` 的 version 字段确认目标版本生效

回滚等于接受 v1 行为，恢复 v2 后应尽快切回。

### 语音播报前置（voice，启用时一次性）

服务端不再合成语音：规则只是一串固定音频、数字变量与停顿。素材只接受 **44.1kHz
单声道 MP3**（设备端拼流的硬性要求，服务端不转码——ffmpeg 已移出镜像，转码收敛到
上传方）：

```bash
# 本机把任意音频转成合格素材（服务端会校验采样率/声道/时长/体积）
ffmpeg -i in.wav -ac 1 -ar 44100 -b:a 128k out.mp3
# 就绪状态与数字素材齐备性走接口看
ssh <deploy-user>@<deploy-host> 'curl -sS -H "Authorization: Bearer <ntushower_密钥>" http://127.0.0.1:8110/api/v1/voice/status'
```

`digits` 列出已标记的 0–9 数字素材，含数字变量的规则要求 0–9 齐全。素材文件在
`data/voice/assets/`，按内容哈希命名，随 `data/` 保留；历史音效源文件在
`data/voice/effects/`。
规则保存返回 `invalid-voice-rule` 时，先看返回的缺失素材或缺失数字，不要在页面上反复重试。

## 备份与恢复

> 当前生产备份由 `infra` 的 `backup.timer` 统一生成 SQLite 快照并上传 R2；以下 LiteStream
> 小节仅适用于旧服务器，过渡期保留。

### 数据库备份（LiteStream）

compose 的 `litestream` sidecar 实时复制 WAL 到 `/var/backups/ntu-shower/litestream`
（配置 `deploy/litestream.yml`），持续提供可恢复副本。副本文件含学号、凭证与审计原文，
目录权限 700；加密取舍见 ADR-0018。

查看与恢复：

```bash
ssh <deploy-user>@<deploy-host> "docker exec ntu-shower-litestream litestream replicas -config /etc/ntu-shower/litestream.yml"
ssh <deploy-user>@<deploy-host> "docker run --rm -v /var/lib/ntu-shower:/var/lib/ntu-shower -v /var/backups/ntu-shower/litestream:/var/backups/ntu-shower/litestream litestream/litestream:0.3 restore -o /var/lib/ntu-shower/ntu-shower.db file:///var/backups/ntu-shower/litestream"
```

### keystore（不做自动滚动）

keystore 是**全系统唯一长期绑定物件**：丢失意味着所有在网设备都必须物理接触、卸载重装。
它体积小且不变，因此采用人工副本 + 指纹校验，而不是自动滚动（滚动反而增加误删风险）。

```bash
# 备份到服务器（异地于开发机）
scp android/ntu-shower.keystore <deploy-host>:/var/backups/manual/ntu-shower/
ssh <deploy-user>@<deploy-host> 'chmod 600 /var/backups/manual/ntu-shower/ntu-shower.keystore'

# 校验两侧一致（指纹必须相同）
Get-FileHash android/ntu-shower.keystore -Algorithm SHA256    # 本地
ssh <deploy-user>@<deploy-host> 'sha256sum /var/backups/manual/ntu-shower/ntu-shower.keystore'
```

keystore 的可用性验证：从备份副本执行 `gradlew assembleRelease` 能签名成功
即证明副本可用（签名不匹配的 APK 无法覆盖安装在网设备）。

### 恢复演练

脚本时代（VACUUM INTO + gzip）演练记录：2026-09-30 执行，`integrity_check` 返回 `ok`。

LiteStream 副本演练（**本地 Docker** 恢复，不碰生产机——副本目录只读拉回本地）：

```bash
# ① 副本拉回本地；Git Bash 下 docker 参数里的容器路径需 MSYS_NO_PATHCONV=1
scp -r <deploy-host>:/var/backups/ntu-shower/litestream <本地临时目录>/litestream
# ② 本地 litestream.yml：dbs[].path 与生产同形，replica path 指向挂载点 /replica
docker run --rm \
  -v <本地临时目录>/litestream:/replica:ro \
  -v <本地临时目录>/out:/out \
  -v <本地临时目录>/litestream.yml:/etc/litestream.yml:ro \
  litestream/litestream@sha256:c5a1e1b01916b3a110f6600820ef176d048d9b9c2411ef0a680de0caa68934a5 \
  restore -config /etc/litestream.yml -o /out/ntu-shower.db /var/lib/ntu-shower/ntu-shower.db
# ③ 校验：integrity_check、行数与生产只读比对、alembic upgrade head 幂等
# ④ 终验：0.7.0 真镜像以生产同款姿势（user 997 / read_only / cap_drop ALL）起服打 healthz。
#    注意：Windows bind mount 上 SQLite WAL 无法建 -shm，须先把库拷入 named volume 再起服。
```

**验证记录**：

- 2026-11-12：restore + `integrity_check` ok（25 张表）。
- 2026-11-14：全链路——restore 至 WAL index 2186，`integrity_check` ok，22 张业务表行数
  与生产只读参照**逐表一致**（零丢失），`alembic upgrade head` 幂等通过，
  0.7.0 镜像在生产安全约束下起服 `healthz` ok。

**该步骤此后按季度重复**；任一次失败都说明备份链路已坏，须在下一轮之前修好。

## 故障处置

### OTA 反复下载同一个版本

**症状**：日志每数秒一轮 `WebSocket accepted → GET /ota/manifest → GET /api/v1/ota/releases/<版本>/download`，
设备被反复重装。

**根因**：`force` 发布 + `ota_release_installs` 表无该设备的安装确认 →
每次握手都判定"未安装"→ 永远推送。

```bash
# 诊断：发布记录与安装确认
ssh <deploy-user>@<deploy-host> 'docker exec ntu-shower python - <<PY
import sqlite3
con = sqlite3.connect("/var/lib/ntu-shower/ntu-shower.db")
print("release:", con.execute("SELECT version, version_code, force, target FROM ota_releases").fetchall())
print("install:", con.execute("SELECT * FROM ota_release_installs").fetchall())
PY'

# 止损：下架该发布（最直接）
curl -X DELETE -H "Authorization: Bearer <ntushower_密钥>" http://127.0.0.1:8110/api/v1/ota/releases/<版本>
```

**预防**：`mark_installed_upto` 已在设备 hello 时调用（且早于 `latest_for`），
并有回归测试 `test_force_release_not_repushed_after_install_confirmation` 锁定。

### 服务起不来

```bash
ssh <deploy-user>@<deploy-host> 'docker ps -a --filter name=ntu-shower --format "{{.Status}}"; docker logs ntu-shower --tail 40'
```

- 容器反复重启（Restarting）→ 看日志首屏的异常栈；启动即崩的代码问题按部署章节回滚到
  上一镜像 tag。镜像与 CI 测的是同一份依赖集，`PydanticUserError` / `ImportError` 这类
  解释器版本错配在当前形态下应已绝迹——真出现说明镜像构建与 CI 不一致，先查 tag 推错没有。

### 设备能力集（capabilities）

规则（设备怎么声明、服务端怎么比对、空数组为什么放行）见 `docs/adr/`「协议与契约」。
**排查**：若某命令被拒且 `reason_code=device.unsupported_action`，先看设备声明里有没有它：

```bash
ssh <deploy-user>@<deploy-host> 'curl -s -H "Authorization: Bearer <ntushower_密钥>" http://127.0.0.1:8110/api/v1/devices/runtime | python3 -m json.tool'
```

### 设备离线

```bash
ssh <deploy-user>@<deploy-host> 'curl -s -H "Authorization: Bearer <ntushower_密钥>" http://127.0.0.1:8110/api/v1/devices/runtime'
```

注意 `online` 字段是**最后一次上报值**，与内存中的活动连接分开判断；
以日志中是否有该设备的 `WebSocket /gateway/device [accepted]` 为准。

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
curl -X POST -H "Authorization: Bearer <ntushower_密钥>" http://127.0.0.1:8110/api/v1/devices/<id>/bridge/open
# 本地隧道 + adb
ssh -N -L 15555:127.0.0.1:15555 <deploy-user>@<deploy-host> &
adb connect 127.0.0.1:15555 && adb devices

# 查看状态：含 expires_in_s（距寿命到点还有多久）
curl -s -H "Authorization: Bearer <ntushower_密钥>" http://127.0.0.1:8110/api/v1/devices/<id>/bridge
# 用毕关闭
curl -X POST -H "Authorization: Bearer <ntushower_密钥>" http://127.0.0.1:8110/api/v1/devices/<id>/bridge/close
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
| 服务状态 | `ssh <deploy-user>@<deploy-host> 'docker ps --filter name=ntu-shower'` |
| 实时日志 | `ssh <deploy-user>@<deploy-host> 'docker logs -f ntu-shower'` |
| 备份列表 | `ls -lh /var/backups/ntu-shower/` |
| 抓设备画面 | `POST /api/v1/devices/<id>/capture`（返回 `data.image_base64`） |
| 远程执行 shell | `POST /api/v1/devices/<id>/exec`，body `{"command": "..."}` |
| 修改设备端时间 | `POST /api/v1/devices/<id>/clock/set`，body `{"datetime": "YYYY-MM-DD HH:MM:SS"}`（设备本地墙钟） |
| 重启本程序 | `POST /api/v1/devices/<id>/app/restart`（不重启整机，也不动浴室 APP） |
| 重启浴室 App | `POST /api/v1/devices/<id>/bath/restart`（先强停再冷启动，会中断进行中的会话） |
| 重启整机 | `POST /api/v1/devices/<id>/reboot` |
