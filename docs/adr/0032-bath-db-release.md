# ADR-0032: 浴室数据库受控写入——喷头释放动作

- 状态：Accepted
- 日期：2026-12-22
- 决策者：项目负责人
- 关系：补充 [ADR-0005](0005-architecture.md) 与 [ADR-0027](0027-device-automation-serial.md) 的设备只读边界。

## 背景

已暂停或等待开阀的喷头在缺少学号密码时只能等待浴室 App 自身的
`maxbathspacetime` 超时释放。改早 `t_doorlist.closeTime` 可让浴室 App 的
`DoorStatusConfirmThread` 在下一轮 1 秒扫描时命中其原有超时分支，由 App 完成关阀、
临时流水/阀事件与清库，无需绕过 App 的计费与验证逻辑。该方案要求设备端首次写入
浴室 App 的 `bath.db`，此前设备只读取该数据库。

## 决策

### 1. 动作与权限

- 新增设备动作 `session.release`，HTTP 接口 `POST /api/v1/devices/{device_id}/release`，
  请求体 `{door_no}`，返回 `CommandOutcome`。
- 新增独立权限 `session:release`（设备范围判定）；系统角色 `admin` 自动拥有，非系统
  角色不自动迁移，由管理员在「成员与权限」页显式授予。
- 服务端仅在喷头派生状态为 `paused` 或 `waiting`（且 `bath_time_s = 0`）时允许执行，
  并固化占用者、`bathTime`、原始状态等快照下发给设备；其他状态与不一致数据返回
  `door-not-releasable`。

### 2. 设备端写入

- 设备端经 `RootShell.control` 使用单条 SQLite `UPDATE`，通过 `PRAGMA busy_timeout=2000`
  等待短锁；读取与轮询走 `RootShell.data`，保持该通道仅用于数据库读取的用途。
- 设备端校验数据库行的 `status=0`、`cardno=0`、`certno`/`accno` 非空、`openTime` 合法、
  `inTime=''`、`bathTime` 与状态匹配、`closeTime` 结构合法且与请求快照一致；
  `paused` 要求 `bathTime>0` 且 `closeTime` 非空，`waiting` 要求 `bathTime=0`。
- 目标值使用设备本地时钟：`closeTime = 当前时间 − (maxBatchSpaceTimeMin×60 + 1 秒)`；
  阈值来自 `BathAppFacts`，缺失或非正数即拒绝。条件 `UPDATE` 同时在 `WHERE` 中复核
  全部快照与原始时间字段，`changes()` 必须为 1。
- 不修改 journal mode、不删除 `bath.db-journal`、不执行 VACUUM，不改文件属主与权限；
  不写 `t_recerrs`、不调用 V8、不直接控制水控板，全部由浴室 App 自身超时分支完成。

### 3. 成功、超时与失败边界

- 命令到期前设备读到目标行恢复为空闲默认值后才返回 `ok`；服务端按与结算相同的判定，
  接收 `ok` 即成功并触发 `SessionSettled`，不等待后续 `free` 帧、不新增在途租约。
- 命令开始前过期、队列已满或设备离线返回 `rejected`/`timeout`，不写数据库。
- 初始写入失败后重新读取：行仍为原快照则返回 `session.release_write_failed`；行已变为
  写入目标则继续轮询；行已空闲返回 `ok`；行被其他写入改变返回 `session.release_state_changed`。
- 命令到期仍未观察到清库时**不恢复 `closeTime`**，返回失败 `session.release_timeout` 并
  明确提示：提前的 `closeTime` 已保留，设备恢复后可能继续自动结算。服务端任务超时同样
  返回带该提示的 `timeout`。失败路径不触发 `SessionSettled`。
- 复用命令协议 `timeout_ms`（来自现有 `settle_timeout_s` 或调用预算），不新增专用超时
  配置键与额外固定等待窗口。

### 4. 版本与计费

- 生产三个浴室 App 版本（V1/V2/V3）均包含 `closediff >= maxbathspacetime` 分支；V3 的
  暂停分支有 `accno == certno` 免计费例外，V1/V2 没有。`waiting`（`bathTime=0`）在所有
  版本均为零费用、不写临时流水。本动作不改变任何版本的计费规则。

## 备选方案

- 直接清空 `t_doorlist` 行：未选择。绕过浴室 App 验证、计费、阀事件上传与关阀，且
  水控板授权位残留，语义不可控。
- 只支持 `paused`：未选择。`waiting` 在字段满足且 `bathTime=0` 时同样可安全触发，且
  无费用。
- 超时恢复原 `closeTime`：未选择。操作方明确选择失败后保留提前值，允许设备恢复后继续
  生效，避免失败后丢失触发意图。

## 后果

- 正面：无密码也能释放占用喷头；计费、临时流水、阀事件与水控板关阀仍由浴室 App 原生
  路径完成；未满足前置条件的状态全部显式拒绝。
- 负面：设备端首次获得对 `bath.db` 的受控写入能力；命令超时且设备暂不可用时，失败
  结果与后续状态变化可能不一致，管理台必须展示“失败但可能稍后生效”；物理现场在写入
  后、App 下一轮扫描前的亚秒级恢复用水无法从数据库提前观测。

## 依据

- SQLite 官方文档：`PRAGMA busy_timeout`、rollback journal 与单语句自动提交行为。
- 项目内真机核对：V1/V2/V3 `DoorStatusConfirmThread` 分支、`DateUtil.compareDate` smali
  正确交换、SQLite 3.7.11 锁等待测试与受控释放验证（见变更验证记录）。
