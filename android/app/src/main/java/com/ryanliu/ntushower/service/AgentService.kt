package com.ryanliu.ntushower.service

import android.app.AlarmManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.util.Log
import com.ryanliu.ntushower.BuildConfig
import com.ryanliu.ntushower.core.a11y.A11yRuntime
import com.ryanliu.ntushower.core.clock.Uptime
import com.ryanliu.ntushower.core.config.AppConfig
import com.ryanliu.ntushower.core.config.ConfigCache
import com.ryanliu.ntushower.core.config.RuntimeConfig
import com.ryanliu.ntushower.core.identity.DeviceIdentity
import com.ryanliu.ntushower.core.logging.DeviceLog
import com.ryanliu.ntushower.core.shell.RootShell
import com.ryanliu.ntushower.features.automation.CommandOutcome
import com.ryanliu.ntushower.features.automation.CommandScheduler
import com.ryanliu.ntushower.features.automation.CoverOverlay
import com.ryanliu.ntushower.features.bridge.AdbBridge
import com.ryanliu.ntushower.features.commands.CommandFactory
import com.ryanliu.ntushower.features.commands.CommandResultCache
import com.ryanliu.ntushower.features.doors.DoorMonitor
import com.ryanliu.ntushower.features.doors.DoorSnapshotSender
import com.ryanliu.ntushower.features.maintenance.A11yGuard
import com.ryanliu.ntushower.features.maintenance.BathAppFacts
import com.ryanliu.ntushower.features.maintenance.BathDbArchiver
import com.ryanliu.ntushower.features.maintenance.LogShipper
import com.ryanliu.ntushower.features.maintenance.OtaUpdater
import com.ryanliu.ntushower.receiver.WatchdogReceiver
import com.ryanliu.ntushower.transport.Envelope
import com.ryanliu.ntushower.transport.GatewayClient
import com.ryanliu.ntushower.transport.MessageTypes
import com.ryanliu.ntushower.transport.OutcomeStatus
import com.ryanliu.ntushower.transport.ReasonCodes
import org.json.JSONObject
import java.io.File
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledFuture
import java.util.concurrent.TimeUnit

/**
 * 设备主服务：无界面、后台常驻（START_STICKY）。
 *
 * 生命周期：开机拉起（本设备 = 无障碍重绑锚点；标准 ROM = BootReceiver）/
 * 覆盖安装自启（MY_PACKAGE_REPLACED）/ 看门狗定时启动 / 崩溃自愈（NtuShowerApplication）。
 * 多路径并发拉起经 onStartCommand 一次性初始化守卫收敛，无冲突。
 * 职责：网关长连接 + doors 采集 + 命令调度；后续功能在 features/ 中扩展并在此注册。
 */
// TooManyFunctions：拉起/配置/销毁三条生命周期路径合在一个类里是有意的——
// 它们操作同一组必须按序初始化与销毁的成员（连接、监视器、执行器、闹钟），
// 拆开反而要互相暴露状态。
@Suppress("TooManyFunctions")
class AgentService : Service() {

    private val worker = Executors.newSingleThreadExecutor()
    private val otaScheduler = Executors.newSingleThreadScheduledExecutor()

    /** 工作线程读盘完成后回到主线程刷新依赖配置的组件。 */
    private val mainHandler = Handler(Looper.getMainLooper())

    /**
     * 维护命令执行器。
     *
     * 独立于 [worker]：`device.exec` 会阻塞到命令结束（上限 25 秒），占用 [worker]
     * 会连带使喷头状态采集与上报停顿同样久；占用主线程更不可取——心跳、看门狗广播
     * 与无障碍事件都在该线程排队（见 [dispatchCommand]）。
     */
    private val maintenanceExecutor = Executors.newSingleThreadExecutor()

    /**
     * 终结类维护动作（重启本程序、重启整机）的执行器。
     *
     * 与 [maintenanceExecutor] 分开，理由见 [DeviceMaintenance.isTerminating]：这两个动作的作用
     * 就是终止本进程，排在别的维护命令后面没有意义。真机上出过——一串 `device.exec` 各自等满
     * 25 秒，随后发出的重启排在其后，服务端看到的仍为超时，而该次重启实际从未执行。
     */
    private val terminatingExecutor = Executors.newSingleThreadExecutor()
    private var otaCheckFuture: ScheduledFuture<*>? = null
    private var otaUpdater: OtaUpdater? = null
    private var logShipFuture: ScheduledFuture<*>? = null
    private var lastLogShipAt = 0L
    private var lastCriticalMark = 0L
    private var lastHealthSnapshotAt = 0L

    @Volatile private var configRevision = 0

    private lateinit var client: GatewayClient
    private lateinit var sender: DoorSnapshotSender
    private lateinit var overlay: CoverOverlay
    private lateinit var scheduler: CommandScheduler
    private var monitor: DoorMonitor? = null

    /** 已处理命令的结果缓存（幂等接收者，见 CommandResultCache）。 */
    private val recentOutcomes = CommandResultCache(COMMAND_DEDUP_MAX_COUNT)

    /** 设备统一日志（见 core.logging.DeviceLog）：与服务端审计同事件族。 */
    private val deviceLog = DeviceLog(File(AppConfig.WORK_DIR))
    private var adbBridge: AdbBridge? = null

    @Volatile private var trusted = false

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        // onDestroy 之后同一实例再次收到 onStartCommand 属于异常生命周期：执行器已关闭，
        // 继续走初始化会抛 RejectedExecutionException。停止自身，让系统重建实例。
        if (worker.isShutdown) {
            Log.e(TAG, "onStartCommand after destroy; stopping service")
            stopSelf()
            return START_NOT_STICKY
        }
        // 每次拉起都核对无障碍链路：看门狗周期（WATCHDOG_INTERVAL_S）就是
        // 巡检周期。总开关被系统置 0 时本服务会失去无障碍这一自启动依赖点，看门狗的启动
        // 是它仅剩的恢复机会——只在首次初始化时核对，这种情况下一次都不会执行。
        worker.execute {
            A11yGuard.ensureAvailable(deviceLog)
            // 修复过程本身会写 a11y.* 事件；通道已就绪就立刻送一份，不等周期
            if (::client.isInitialized && client.isReady()) {
                LogShipper.shipChanged(client)
            }
        }

        // 清除上一进程残留的命令 pid 文件。正常路径由 shell 包装脚本自行删除（见
        // ShellChannel.wrap），仅在命令被异常中断（进程终止、断电）时残留；
        // 该时刻无其他执行者完成收尾。启动时清理是安全的：此时无命令正在执行，
        // /data/local/tmp 中属于本程序的 pid 文件均对应已终止进程。文件归 root 所有，
        // 走 root 通道删；不影响任何别的程序的同名空间。
        worker.execute { RootShell.cleanupAbandonedPidFiles() }

        if (!::client.isInitialized) {
            // 浴室 App 数据库累计达到阈值即归档（见 BathDbArchiver）：开机是唯一确定没有
            // 会话进行的窗口，每晚断电重启给了它一天一次的机会
            worker.execute { BathDbArchiver.runIfNeeded() }

            // 先用上次落盘的那份配置：设备重启后要过 DNS、TLS 与首帧往返才拿得到新配置，
            // 中间那几秒（网络不通时则是一直）该用上次的值，而不是编译进 APK 的默认值。
            // 没有缓存（首次安装、或读不出来）时保持默认值，随后被 hello_ack 覆盖。
            //
            // 读盘不在主线程；网关也等它读完再连接——否则 hello_ack 可能先到，
            // 随后被这份旧缓存盖回去。
            worker.execute {
                ConfigCache.load(this@AgentService)?.let { RuntimeConfig.apply(it) }
                // TLS 上下文要读密钥库：在这里建客户端，连接本身仍回主线程发起
                client.warmUp()
                mainHandler.post {
                    if (worker.isShutdown) return@post
                    syncConfigDependents()
                    client.connect()
                }
            }
            overlay = CoverOverlay(this)
            sender = DoorSnapshotSender(this)
            scheduler = CommandScheduler(overlay, onOutcome = { outcome -> sendOutcome(outcome) })
            client = GatewayClient(this, callback)
            // 连接由上面的缓存读取完成后发起：先拿到上次的配置，再接受 hello_ack
            startDoorMonitor()
            startWatchdog()
            scheduleOtaCheck()
            startLogShipping()
            deviceLog.lifecycle("service.started", "action=${intent?.action ?: "startService"}")
            Log.i(TAG, "service started")
        }
        // 每次拉起都同步一次：看门狗 tick 也走这里，组件可能已被系统回收过
        syncConfigDependents()
        return START_STICKY
    }

    /** 上次上报的电源计划事实指纹；变化才重发（连上即报：初始为 null 时必发一次）。 */
    private var lastFactsHash: Int? = null

    private val callback = object : GatewayClient.Callback {
        override fun onConnected(trusted: Boolean, config: JSONObject, upgrade: JSONObject?, serverTime: String) {
            this@AgentService.trusted = trusted
            deviceLog.gateway(connected = true, detail = "trusted=$trusted")
            Log.i(TAG, "gateway connected, trusted=$trusted")
            // hello_ack 中的配置已由 GatewayClient 写入 RuntimeConfig，此处执行两件事：
            // 分发至依赖配置的组件，并保存一份供下次启动使用。
            worker.execute { ConfigCache.save(this@AgentService, config) }
            syncConfigDependents()
            if (trusted) {
                // 日志上送（见 LogShipper）：离线期间的故障现场随回连自动到服务端
                worker.execute { LogShipper.ship(client) }
                worker.execute { otaUpdater?.reportPendingOutcomes(client.isReady()) }
                worker.execute { reportFactsIfChanged() }
                worker.execute {
                    // 服务端的喷头现态可能已经被清空重建（开发期"删了重建"是常规操作），
                    // 而设备侧状态可能一直没变。先忘掉指纹，这次采集才会无条件入队，
                    // 把那批门重新推一遍；只补发积压是不够的，那时发件箱多半是空的。
                    //
                    // 标记 startup：它是"当前全貌"而非一次状态迁移，服务端据此仅刷新
                    // 当前状态，不将其派生为事件与会话——网络抖动引起的重连不会污染统计。
                    //
                    // 积压的重发不在这里单独触发：captureAndEnqueue 末尾发的是发件箱里
                    // 最旧的一条，积压在前、这次采集在后，顺序天然是对的。
                    sender.forgetLastState()
                    sender.captureAndEnqueue(client, DoorSnapshotSender.SOURCE_STARTUP)
                }
            }
            if (upgrade != null) {
                Log.i(TAG, "upgrade available: ${upgrade.optString("version")}")
                worker.execute { otaUpdater?.checkAndInstall() }
            }
        }

        override fun onDisconnected(reason: String) {
            trusted = false
            deviceLog.gateway(connected = false, detail = reason)
            Log.w(TAG, "gateway disconnected: $reason")
        }

        override fun onMessage(envelope: Envelope) {
            when (envelope.type) {
                MessageTypes.DOOR_SNAPSHOT_ACK -> worker.execute {
                    sender.onAcked(envelope.payload.optString("snapshot_id"), client)
                }

                MessageTypes.DEVICE_COMMAND -> dispatchCommand(envelope)

                MessageTypes.CONFIG_UPDATE -> applyConfig(envelope)

                // 调试桥同样须离开主线程：openAdbBridge 中的 setprop、stop adbd、start adbd
                // 为同步 shell 调用，closeAdbBridge 的关闭回调中另有一条，两次调用都会阻塞
                // 主线程，连带阻塞心跳与无障碍事件排队。这两类调用与 device.exec 共用执行器。
                //
                // 与 app.restart/device.reboot 不再互斥（那两个走 terminatingExecutor）：
                // 重启会打断正在进行的调试桥字节流，而重启的用途本就是"设备已经不通了"，
                // 那时打断一条调试桥不是代价。
                MessageTypes.BRIDGE_OPEN -> maintenanceExecutor.execute {
                    // 这两条不产生命令结果（服务端发出即返回，不等待答复），但发生异常必须记录：
                    // 静默失败会让服务端一直等一个永远连不上来的设备，而日志里什么都没有
                    try {
                        openAdbBridge(envelope)
                    } catch (e: Throwable) {
                        Log.e(TAG, "bridge.open 失败：${e.message}", e)
                    }
                }

                MessageTypes.BRIDGE_CLOSE -> maintenanceExecutor.execute {
                    try {
                        closeAdbBridge("server requested")
                    } catch (e: Throwable) {
                        Log.e(TAG, "bridge.close 失败：${e.message}", e)
                    }
                }

                MessageTypes.OTA_UPDATE_AVAILABLE -> {
                    // 实时推送：立即触发一次检查（自动化期间 OtaUpdater 自行推迟）
                    worker.execute { otaUpdater?.checkAndInstall() }
                }
            }
        }
    }

    private fun dispatchCommand(envelope: Envelope) {
        val commandId = envelope.id
        // 幂等接收：发送方只发一次，接收方仍可能收到多次（重连重发、网络抖动）。
        // 分配/结算会真实操作硬件，重复执行必须在这里拦下；且重发结果而非静默忽略——
        // 服务端可能正是因为没收到结果才重发。
        recentOutcomes.recall(commandId)?.let { cached ->
            deviceLog.received(commandId, "(重复接收，重发既有结果)", duplicate = true)
            Log.i(TAG, "duplicate command, resending result: $commandId")
            sendOutcome(cached)
            return
        }
        val payload = envelope.payload
        val action = payload.optString("action", "")
        deviceLog.received(commandId, action)
        val params = payload.optJSONObject("params") ?: JSONObject()

        Log.i(TAG, "command: $action ($commandId)")
        // 按类别分发。三类互斥，顺序无副作用。
        //
        // 维护类必须挪出主线程：[dispatchCommand] 由 GatewayClient 投递到 main looper
        // （`handler.post { callback.onMessage(env) }`），而 execShell 会一直阻塞到命令
        // 结束。该时间段内心跳、看门狗广播与无障碍事件均排队，设备在服务端表现为
        // 离线；一条 `sleep 20` 的远程命令即可产生该效果。
        // 过期判定交给调度器，用**相对时长**而不是绝对时刻。
        //
        // 设备没有 NTP，与服务器墙上时钟可能相差数分钟；使用本机时钟比较对端提供的
        // 时刻，会将"设备时钟较快"误判为所有命令均已过期，而该偏差与命令是否仍
        // 值得执行无关。此处将剩余等待时间换算为本机单调时钟上的时间点传入，
        // 由调度器在真正开始执行前判：排队等待正是这条限制要管的场景。
        //
        // 用 rejected 而不是 failed：被拒的命令**没有产生任何副作用**，服务端据此可以
        // 安全重试；failed 意味着可能已经改了一半。
        val checkpoint = Uptime.nowMs()
        val timeoutMs = payload.optLong("timeout_ms", 0L)
        CommandFactory.create(action, params, commandId)?.let {
            scheduler.enqueue(it, checkpoint + timeoutMs)
            return
        }
        if (DeviceMaintenance.handles(action)) {
            val executor = if (DeviceMaintenance.isTerminating(action)) terminatingExecutor else maintenanceExecutor
            executor.execute {
                DeviceMaintenance.handle(action, params, commandId, checkpoint + timeoutMs, ::sendOutcome)
            }
            return
        }
        sendOutcome(
            CommandOutcome(commandId, OutcomeStatus.FAILED, ReasonCodes.PROTO_UNKNOWN_ACTION, "设备不认识这个操作：$action"),
        )
    }

    /**
     * 上报设备本地事实（device.status）：平台开关机时刻、出水与占用阈值、本机时区。连上即报、变化才报
     * （指纹比对，与 LogShipper 同一手法）——服务端的 hold 对账按其中的时区换算，
     * 服务端不定任何时刻。读不到（App 从未启动）不发：服务端按"计划未知"处理。
     *
     * **只在连接建立时读**（含重连与服务重启后的首次连接）：平台计划一天至多变一次，
     * 不随 60 秒看门狗周期轮询——该周期仅执行幂等启动，读取一份几乎不变的文件
     * 每天 1440 次没有收益。计划若在连接存续期间变更，下一次重连或次日开机即刷新。
     */
    private fun reportFactsIfChanged() {
        if (!::client.isInitialized || !client.isReady()) return
        val facts = BathAppFacts.read() ?: return
        if (facts.fingerprint() == lastFactsHash) return
        lastFactsHash = facts.fingerprint()
        client.send(MessageTypes.DEVICE_STATUS, org.json.JSONObject(facts.toPayload()))
        deviceLog.lifecycle(
            "power.facts-reported",
            "close=${facts.autoCloseTime} open=${facts.autoOpenTime} tz=${facts.zoneOffsetMinutes} " +
                "batch=${facts.maxBatchTimeMin} inSpace=${facts.maxInSpaceTimeMin} " +
                "batchSpace=${facts.maxBatchSpaceTimeMin}",
        )
    }

    /**
     * 把 [RuntimeConfig] 的当前值同步到依赖配置的组件上。
     *
     * 三个入口均须调用：启动时（此时为登记表默认值）、[onConnected]（hello_ack 携带的首份
     * 配置）与 [applyConfig]（后续变更）。遗漏 [onConnected] 会导致服务端配置的值需等待下一次推送
     * 才能生效，而该推送可能整轮运行均不会发生。
     */
    private fun syncConfigDependents() {
        // 输出上限要在命令下发之前同步到通道上，之后设就晚了：读超了的部分已经在内存里
        RootShell.command.maxOutputBytes = DEVICE_EXEC_MAX_OUTPUT_BYTES
        recentOutcomes.setCapacity(COMMAND_DEDUP_MAX_COUNT)
    }

    private fun applyConfig(envelope: Envelope) {
        val config = envelope.payload.optJSONObject("config") ?: JSONObject()
        val revision = envelope.payload.optInt("revision", 0)
        // 修订号单调守卫（AWS Shadow version 同型）：乱序的旧配置直接回执不应用——
        // 跨连接无序（新连接 hello_ack 与在途 push 竞争）时，后到的旧值会覆盖新值
        if (revision <= configRevision && revision > 0) {
            client.send(MessageTypes.CONFIG_UPDATE_ACK, JSONObject().put("revision", revision), replyTo = envelope.id)
            deviceLog.lifecycle("config.stale", "revision=$revision 已应用 $configRevision，回执不应用")
            return
        }
        // 配置统一入口：全部键回写 RuntimeConfig，随后刷新依赖配置的组件并保存一份供下次启动使用
        RuntimeConfig.apply(config)
        worker.execute { ConfigCache.save(this, config) }
        configRevision = revision
        syncConfigDependents()
        scheduleOtaCheck()
        // 看门狗间隔变更：重建监视器与看门狗
        startWatchdog()
        restartDoorMonitor()
        client.send(MessageTypes.CONFIG_UPDATE_ACK, JSONObject().put("revision", revision), replyTo = envelope.id)
        deviceLog.lifecycle("config.applied", "revision=$revision")
        Log.i(TAG, "config applied revision=$revision")
    }

    /**
     * 日志上送与健康记录的周期任务。
     *
     * 60 秒一跳：关键事件（warn/error）当跳就发；普通变化最多 5 分钟发一次；
     * 每 30 分钟写一条 health.snapshot，让"设备一直安静"与"上送链路坏了"可区分。
     * 文件没变时 LogShipper 不发，周期任务本身不产生流量。
     */
    private fun startLogShipping() {
        if (logShipFuture != null) return
        logShipFuture = otaScheduler.scheduleWithFixedDelay(
            { worker.execute { shipLogs() } },
            LOG_SHIP_TICK_S,
            LOG_SHIP_TICK_S,
            TimeUnit.SECONDS,
        )
    }

    private fun shipLogs() {
        if (!::client.isInitialized || !client.isReady()) return
        val now = Uptime.nowMs()
        val critical = DeviceLog.criticalMark()
        val criticalChanged = critical != lastCriticalMark
        if (!criticalChanged && now - lastLogShipAt < LOG_SHIP_PERIOD_MS) return
        if (now - lastHealthSnapshotAt >= LOG_HEALTH_SNAPSHOT_MS) {
            lastHealthSnapshotAt = now
            deviceLog.lifecycle(
                "health.snapshot",
                "a11y=${A11yRuntime.source != null} gateway=true version=${BuildConfig.APP_VERSION} " +
                    "config_revision=$configRevision",
            )
        }
        LogShipper.shipChanged(client, force = criticalChanged)
        lastLogShipAt = now
        lastCriticalMark = critical
    }

    /** 定时检查 OTA：间隔来自服务端配置，变更后重新调度（复用同一 updater 与 HTTP 客户端）。 */
    private fun scheduleOtaCheck() {
        otaCheckFuture?.cancel(false)
        if (otaUpdater == null) {
            otaUpdater = OtaUpdater(
                this,
                onProgress = { version, stage, detail, outcome ->
                    Log.i(TAG, "ota $version $stage $outcome $detail")
                    if (client.isReady()) {
                        val payload = JSONObject().put("version", version)
                            .put("stage", stage).put("detail", detail)
                        if (outcome.isNotEmpty()) payload.put("outcome", outcome)
                        client.send(MessageTypes.OTA_PROGRESS, payload)
                    }
                },
            )
        }
        // 先于首次 OTA 检查处理旧锁：后续版本清理会删除其他版本的结论状态。
        worker.execute { otaUpdater?.reportPendingOutcomes(client.isReady()) }
        // 首次检查在服务启动后 30 秒（覆盖安装后尽快对齐版本），之后按 OTA_CHECK_INTERVAL_S 周期
        otaCheckFuture = otaScheduler.scheduleWithFixedDelay(
            { worker.execute { otaUpdater?.checkAndInstall() } },
            FIRST_OTA_CHECK_DELAY_S,
            OTA_CHECK_INTERVAL_S,
            TimeUnit.SECONDS,
        )
    }

    /**
     * ADB 桥接：root 开启 adbd TCP 后经 443 网关透传真实 adb 字节流。
     *
     * 校验条件为"是否存在实例"而非"实例是否就绪"。若仅检查 `ready`，服务端在第一条命令
     * 尚未连接时再次下发命令（adbd 启动存在重试窗口，WSS 握手在其后），会创建第二个实例：
     * 该次 `stop adbd; start adbd` 会中断第一个刚建立的字节流，字段被覆盖后第一个实例
     * 永远没人 close（线程与 socket 泄漏），而它的关闭回调仍会执行 `adbBridge = null`
     * 与关闭 adbd——同时清除新会话。现象是远程 adb 反复掉线，之后无法再关闭桥接。
     */
    private fun openAdbBridge(envelope: Envelope) {
        val existing = adbBridge
        if (existing != null) {
            Log.i(TAG, "adb bridge already open (ready=${existing.ready})")
            return
        }
        val nonce = envelope.payload.optString("nonce")
        if (nonce.isEmpty()) {
            Log.w(TAG, "bridge.open missing nonce")
            return
        }
        val adb = RootShell.control.exec(
            "setprop service.adb.tcp.port ${AdbBridge.LOCAL_ADB_PORT}; " +
                "stop adbd; start adbd",
        )
        Log.i(TAG, "adbd tcp: exit=${adb.exitCode}")
        adbBridge = AdbBridge(
            BuildConfig.SERVER_DOMAIN,
            DeviceIdentity.deviceId(this),
            nonce,
            this,
        ) { reason ->
            Log.i(TAG, "adb bridge closed: $reason")
            adbBridge = null
            RootShell.control.exec(
                "setprop service.adb.tcp.port -1; stop adbd; start adbd",
            )
        }.also { it.start() }
    }

    private fun closeAdbBridge(reason: String) {
        adbBridge?.close(reason)
        adbBridge = null
    }

    /**
     * 启动喷头状态监视器。**回调只有这一份**：onStartCommand 与 applyConfig（配置变更
     * 重建监视器）都用它——那是同一种职责（"数据库变了就采集并上报"），写两份迟早分叉。
     */
    private fun startDoorMonitor() {
        monitor?.shutdown()
        monitor = DoorMonitor {
            worker.execute {
                // 喷头状态变化是客观事实，无论是否已连接都要采集入队。发件箱是本地
                // SQLite 持久化：未连接时 flush 的 send 会失败而自然留队，重连后
                // onConnected 中的 flush 按序补传，断网不丢数据。此前的实现将
                // "记录"错误地绑在 `trusted` 上，断网期间的变化在入队前就被丢弃，
                // 恢复后 seq 看似连续实则缺了整段（2026-11-03 TLS 故障暴露）。
                sender.captureAndEnqueue(client, DoorSnapshotSender.SOURCE_DB_WATCH)
            }
        }.also { it.startWatching() }
    }

    /** 配置变更后重建监视器（防抖窗口等值可能已变），拉起逻辑与首次启动完全一致。 */
    private fun restartDoorMonitor() {
        monitor?.shutdown()
        startDoorMonitor()
    }

    private fun sendOutcome(outcome: CommandOutcome) {
        recentOutcomes.remember(outcome)
        deviceLog.result(outcome.commandId, outcome.status, outcome.reasonCode)
        val payload = JSONObject()
            .put("status", outcome.status)
            .put("reason_code", outcome.reasonCode)
            .put("terminal_message", outcome.terminalMessage)
        if (outcome.data != null) {
            payload.put("data", outcome.data)
        }
        // 与下发日志用同一个 command_id 对齐：两端日志能按 id 串成一条链路
        Log.i(
            TAG,
            "command result: id=${outcome.commandId} status=${outcome.status} reason=${outcome.reasonCode}",
        )
        client.send(MessageTypes.DEVICE_COMMAND_RESULT, payload, replyTo = outcome.commandId)
    }

    /**
     * 看门狗：按固定间隔启动服务（对已运行服务为幂等 onStartCommand）。收到 tick 后由
     * onStartCommand 重排下一次——逐次排精确闹钟而不是 [AlarmManager.setRepeating]：
     * 后者受系统闹钟批处理影响会有分钟级漂移且不可纠正，逐次排是官方推荐的连续告警
     * 形态，漂移不累积。
     *
     * 走 [AlarmManager.setExact]（ELAPSED_REALTIME_WAKEUP）：间隔的语义是"距上次
     * tick 过了这么久"，而不是"到了某个墙上时刻"。目标设备没有 NTP，系统时间会被
     * 运维改动、掉电重启后也会跳变——用 RTC 的话，时钟被往回调只会让 tick 静默
     * 推迟，自恢复链路整体延后，而日志中无任何可见异常。
     * `setExactAndAllowWhileIdle` 要 API 23，本设备是 19——`setExact` 是 19 上
     * 可用的精确形式。
     */
    private fun startWatchdog() {
        val alarm = getSystemService(ALARM_SERVICE) as AlarmManager
        val pending = PendingIntent.getBroadcast(
            this,
            0,
            Intent(this, WatchdogReceiver::class.java),
            PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val intervalMs = WATCHDOG_INTERVAL_S * 1000
        alarm.setExact(
            AlarmManager.ELAPSED_REALTIME_WAKEUP,
            Uptime.nowMs() + intervalMs,
            pending,
        )
    }

    override fun onDestroy() {
        deviceLog.lifecycle("service.destroyed", "")
        // 先停掉一切会继续调度工作的东西，再拆连接：
        // 只断连接不关线程池，会让定时任务与服务线程在 Service 销毁后继续存活
        otaCheckFuture?.cancel(false)
        logShipFuture?.cancel(false)
        otaScheduler.shutdownNow()
        mainHandler.removeCallbacksAndMessages(null)
        worker.shutdownNow()
        maintenanceExecutor.shutdownNow()
        terminatingExecutor.shutdownNow()
        if (::scheduler.isInitialized) scheduler.shutdown()
        if (::overlay.isInitialized) overlay.destroy()
        closeAdbBridge("service destroyed")
        client.disconnect()
        monitor?.shutdown()
        RootShell.destroy()
        super.onDestroy()
    }

    companion object {
        private const val TAG = "AgentService"

        private const val WATCHDOG_INTERVAL_S = 60L
        private const val COMMAND_DEDUP_MAX_COUNT = 1_024
        private const val DEVICE_EXEC_MAX_OUTPUT_BYTES = 32_768

        /** 首次 OTA 检查的延迟：覆盖安装后尽快对齐版本，之后按 OTA_CHECK_INTERVAL_S 周期。 */
        // 6 小时：升级触达的主通道是发布推送（在线设备）与 hello_ack 的 upgrade 字段
        // （重连设备），轮询只覆盖「推送静默失败且设备持续在线不重连」的罕见场景——
        // 业主裁定降频到 6 小时。
        private const val OTA_CHECK_INTERVAL_S = 21_600L
        private const val FIRST_OTA_CHECK_DELAY_S = 30L

        /** 日志上送检查周期。 */
        private const val LOG_SHIP_TICK_S = 60L

        /** 非关键变化的普通上送间隔；关键事件不受它限制。 */
        private const val LOG_SHIP_PERIOD_MS = 5 * 60_000L

        /** 健康记录间隔：保证上送内容即使没有业务事件也在缓慢更新。 */
        private const val LOG_HEALTH_SNAPSHOT_MS = 30 * 60_000L
    }
}
