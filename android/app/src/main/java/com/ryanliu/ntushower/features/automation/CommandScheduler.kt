package com.ryanliu.ntushower.features.automation

import android.util.Log
import com.ryanliu.ntushower.core.a11y.A11yNodeSource
import com.ryanliu.ntushower.core.a11y.A11yRuntime
import com.ryanliu.ntushower.core.clock.Uptime
import com.ryanliu.ntushower.features.capture.PhotoCapture
import com.ryanliu.ntushower.features.capture.ScreenCapture
import com.ryanliu.ntushower.features.water.WaterHandler
import com.ryanliu.ntushower.transport.OutcomeStatus
import com.ryanliu.ntushower.transport.ReasonCodes
import org.json.JSONObject
import java.util.concurrent.Executor
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors

/** 命令执行队列的归属；与服务端 `ACTION_CHANNELS` 的通道划分一一对应。 */
enum class CommandChannel {
    AUTOMATION,
    CAPTURE,
    WATER,
}

/** 调度器产出的命令结果（与 device.command_result payload 对应）。 */
data class CommandOutcome(
    val commandId: String,
    // status 的合法取值唯一来源为 transport/OutcomeStatus（与服务端 outcomes.py 核对），
    // 此处不重复列举，避免产生偏差（此前记录的 blocked 取值已废弃）。
    val status: String,
    val reasonCode: String, // 结构化错误码；成功时为 ""。
    val terminalMessage: String, // 浴室 App 结果页面向用户显示的文本。
    val data: JSONObject? = null, // photo/screen.capture 携带 base64 图片。
)

/**
 * 命令调度器：自动化类命令（分配与结算）通过 [SerialCommandQueue] 串行执行。
 * 浴室 App 的界面操作必须串行，并发会导致节点定位错位；
 * 拍照与截图资源独立，使用独立执行器并行处理。
 *
 * 各通道保证一致：**结果仅回报一次**（回报后失败的收尾步骤不补发第二条），
 * 执行前判断过期（服务端已不再等待结果的命令不执行），队列已满时如实返回过载。
 * 维护类命令不经过本调度器，其执行与过期判定位于 [com.ryanliu.ntushower.service.DeviceMaintenance]。
 */
@Suppress("TooManyFunctions")
class CommandScheduler(
    private val overlay: CoverOverlay,
    private val onOutcome: (CommandOutcome) -> Unit,
    private val automationExecutor: Executor = Executors.newSingleThreadExecutor(),
    private val captureExecutor: Executor = Executors.newSingleThreadExecutor(),
    private val waterExecutor: Executor = Executors.newSingleThreadExecutor(),
    private val releaseAction: ReleaseAction = ReleaseAction(),
) {

    sealed class Command(val id: String) {
        /** 入队时由 [dispatch] 写入的本机单调时钟截止时刻；执行前过期判定与需要时限的命令共用。 */
        var expireAtMs: Long = 0L

        class Assign(id: String, val doorNo: Int, val certNo: String, val password: String) : Command(id)
        class Settle(id: String, val certNo: String, val password: String) : Command(id)

        class Release(
            id: String,
            val doorNo: Int,
            val expectedState: String,
            val expectedCertNo: String,
            val expectedAccNo: String,
            val expectedBathTimeS: Int,
            val expectedStatusRaw: Int,
        ) : Command(id)

        class Photo(id: String) : Command(id)

        /** 全屏截图（远程调试验收能力，screenrecord+MediaCodec 方案）。 */
        class Screen(id: String) : Command(id)

        /**
         * 触摸：点击或滑动，使用屏幕坐标。
         *
         * 元素定位应通过选择器（`resource-id`、`text`、`class`）完成，不应使用坐标或
         * 遍历序号，后者会随界面变化错位。选择器尚未实现，因此当前仅支持坐标。
         *
         * 提供 `toX` 与 `toY` 时为滑动，否则为点击。
         */
        class UiTouch(id: String, val x: Int, val y: Int, val toX: Int?, val toY: Int?, val durationMs: Int) :
            Command(id)

        /** 系统按键（返回/主页/最近任务/通知栏）。 */
        class UiKey(id: String, val key: String) : Command(id)

        /**
         * 向获得焦点的控件输入文本。
         *
         * [channel] 为**两条并列通路**，并非主备关系，调用方必须显式传值：
         * - `clipboard`：通过无障碍服务粘贴，支持中文；本 ROM 在同一字段第二次插入时
         *   会产生一个空格（ROM widget 行为）；
         * - `keys`：通过 shell `input text` 输入（仅支持 ASCII），不存在空格问题。
         * 网页端向用户提供开关进行选择。值缺失或无法识别时命令被拒绝，不执行静默回退。
         */
        class UiInput(id: String, val text: String, val channel: String) : Command(id)

        /** 导出界面节点树。 */
        class UiDump(id: String) : Command(id)

        /**
         * 水控板直接控制：开启或关闭指定逻辑喷头。
         *
         * 目标板卡与板内喷头编号在设备端由 waterList 解析，服务端仅提供逻辑喷头编号。该路径
         * 不创建会话，不访问浴室 App 的界面与数据库，与 session.* 为并列通路。
         */
        class WaterOpen(id: String, val doorNo: Int) : Command(id)
        class WaterClose(id: String, val doorNo: Int) : Command(id)

        /** 读设备 waterList 里每块板的配置与状态（F4 B1 + F4 B3）。 */
        class WaterStatus(id: String) : Command(id)
    }

    /** 停止全部执行器；在 Service 销毁时调用。注入的执行器若非 ExecutorService，由调用方负责。 */
    fun shutdown() {
        listOf(automationExecutor, captureExecutor, waterExecutor)
            .forEach { (it as? ExecutorService)?.shutdownNow() }
    }

    private val automationQueue = SerialCommandQueue<Command>()

    // 采集与自动化分别排队：图像采集不访问浴室 App 界面，单次较慢的截图不应阻塞操作序列。
    // 服务端同样将其划分为两个通道，允许并发执行。
    private val captureQueue = SerialCommandQueue<Command>()

    // 水控板 TCP 为独立执行路径：板卡请求与响应耗时短，但会与应用轮询共用串行线；
    // 因此单独排队，避免开阀或关阀排在截图、界面操作之后。
    private val waterQueue = SerialCommandQueue<Command>()

    fun enqueue(command: Command, expireAtMs: Long) {
        when (channelOf(command)) {
            // 图像采集资源独立，不占用自动化队列；否则单次慢速截图会阻塞
            // 浴室 App 的操作序列。
            CommandChannel.CAPTURE -> dispatch(command, captureQueue, expireAtMs) { runCapture(it) }

            // 板卡 TCP 使用独立执行器：授权出水、断水与读取状态不与界面操作、截图互相阻塞。
            CommandChannel.WATER -> dispatch(command, waterQueue, expireAtMs) {
                runWater(it)
            }

            // 读取节点树归入自动化队列：其读取的即为当前 UI 节点树，与 ui.touch、ui.key
            // 并行会读取操作中间状态的界面。其与截图无关；此前归入采集队列有误，
            // 会导致界面查看与界面读取相互排队，服务端并发请求二者时必有一个被拒绝
            // （同通道互斥）。
            CommandChannel.AUTOMATION -> dispatch(command, automationQueue, expireAtMs) { runAutomation(it) }
        }
    }

    /**
     * 根据队列判定结果决定立即执行、排队或拒绝。
     *
     * 本方法处理两项判定：
     *
     * **过期**：[expireAtMs] 为本机单调时钟上的时间点，超过后无需执行。此时服务端
     * 已不再等待结果，而命令具有实际副作用（分配会写入浴室 App 数据库，界面注入会
     * 影响其他用户正在使用的会话）。在启动执行前判定而非接收命令时判定，原因是排队等待正是需要覆盖的场景。
     *
     * **队列已满**：如实返回"过载"。该情况主要出现在服务端多次超时之后：每次超时
     * 都会释放锁并放行下一条，而设备侧可能仍在执行上一条命令，队列长度会随超时次数增加。
     * 此时拒绝优于继续堆积，堆积的命令最终也会超时。
     */
    private fun dispatch(
        command: Command,
        queue: SerialCommandQueue<Command>,
        expireAtMs: Long,
        run: (Command) -> Unit,
    ) {
        if (expireAtMs > 0 && Uptime.nowMs() > expireAtMs) {
            Log.w(TAG, "command expired before start, rejecting: ${command.id}")
            onOutcome(
                CommandOutcome(
                    command.id,
                    OutcomeStatus.REJECTED,
                    ReasonCodes.COMMAND_DEADLINE_EXCEEDED,
                    "命令已过期，未执行",
                ),
            )
            return
        }
        command.expireAtMs = expireAtMs
        when (val result = queue.enqueue(command)) {
            is SerialCommandQueue.EnqueueResult.Run -> {
                Log.i(TAG, "enqueued: ${command.id} (${command::class.java.simpleName})")
                run(result.item)
            }

            SerialCommandQueue.EnqueueResult.Queued -> Log.i(TAG, "queued: ${command.id}")

            SerialCommandQueue.EnqueueResult.Rejected -> {
                Log.w(TAG, "queue full, rejecting: ${command.id}")
                onOutcome(
                    CommandOutcome(
                        command.id,
                        OutcomeStatus.REJECTED,
                        ReasonCodes.SERVER_OVERLOADED,
                        "设备端待处理命令过多，请稍后再试",
                    ),
                )
            }
        }
    }

    /** 执行一条采集命令，完成后放行采集队列中的下一条。 */
    private fun runCapture(command: Command) {
        captureExecutor.execute {
            var reported = false
            try {
                onOutcome(captureImage(command))
                reported = true
            } catch (e: Throwable) {
                if (reported) {
                    Log.w(TAG, "结果已回报，收尾步骤失败：${e.message}", e)
                } else {
                    Log.e(TAG, "capture crashed: ${e.message}", e)
                    onOutcome(
                        CommandOutcome(
                            command.id,
                            OutcomeStatus.FAILED,
                            ReasonCodes.DEVICE_INTERNAL_ERROR,
                            "设备端内部错误",
                        ),
                    )
                }
            } finally {
                captureQueue.complete()?.let { runCapture(it) }
            }
        }
    }

    /**
     * 执行一条水控板命令，完成后放行队列中的下一条。
     *
     * 与采集命令结构相同：结果仅上报一次；失败原因由 [WaterHandler] 映射为
     * `water.*` 原因码。此处不重试，不自动补发关阀命令，每次操作对应一个结果。
     */
    private fun runWater(command: Command) {
        waterExecutor.execute {
            var reported = false
            try {
                onOutcome(WaterHandler.execute(command))
                reported = true
            } catch (e: Throwable) {
                if (reported) {
                    Log.w(TAG, "水控板结果已回报，收尾失败：${e.message}", e)
                } else {
                    Log.e(TAG, "water crashed: ${e.message}", e)
                    onOutcome(
                        CommandOutcome(
                            command.id,
                            OutcomeStatus.FAILED,
                            ReasonCodes.DEVICE_INTERNAL_ERROR,
                            "设备端内部错误",
                        ),
                    )
                }
            } finally {
                waterQueue.complete()?.let { runWater(it) }
            }
        }
    }

    /**
     * 执行一条自动化命令，完成后放行队列中的下一条。
     *
     * **结果仅上报一次**（`reported` 标记，与 [com.ryanliu.ntushower.service.DeviceMaintenance]
     * 结构相同）：上报后仍包含较慢的收尾操作（返回首页、撤除遮盖、清除选中状态），该步骤失败不得补发第二条结果。
     * 服务端按 command_id 关联结果，收到第二条会产生相互矛盾的结论，而第一条才表示真实原因。
     */
    private fun runAutomation(command: Command) {
        automationExecutor.execute {
            var needsFinish = false
            var reported = false
            try {
                val outcome = execute(command) { needsFinish = it }
                onOutcome(outcome) // 先上报结果。
                reported = true
                if (needsFinish) { // 执行较慢的收尾操作。
                    // 分配与结算均会留下网格选中状态，收尾时统一通过 tap 清除。
                    A11yRuntime.source?.let { AutomationFlow.finish(it, overlay) }
                }
            } catch (e: Throwable) {
                if (reported) {
                    Log.w(TAG, "结果已回报，收尾步骤失败：${e.message}", e)
                } else {
                    Log.e(TAG, "command crashed: ${e.message}", e)
                    onOutcome(
                        CommandOutcome(
                            command.id,
                            OutcomeStatus.FAILED,
                            ReasonCodes.DEVICE_INTERNAL_ERROR,
                            "设备端内部错误",
                        ),
                    )
                }
            } finally {
                automationQueue.complete()?.let { runAutomation(it) }
            }
        }
    }

    private fun execute(command: Command, onNeedsFinish: (Boolean) -> Unit): CommandOutcome {
        val action: AutomationFlow.Action = when (command) {
            is Command.Assign -> AssignAction(command.certNo, command.password, command.doorNo)

            is Command.Settle -> SettleAction(command.certNo, command.password)

            is Command.Release -> return executeRelease(command)

            // 界面操作不经过浴室 APP 的固定流程，直接作用于当前界面
            else -> return executeUiAction(command)
        }
        // 会话流程完全由无障碍驱动浴室 APP 的界面，没有第二条通道
        val a11y = A11yRuntime.source
            ?: return CommandOutcome(command.id, OutcomeStatus.FAILED, ReasonCodes.DEVICE_A11Y_UNAVAILABLE, "无障碍服务不可用")
        A11yRuntime.automationInProgress = true
        try {
            val result = AutomationFlow.run(a11y, action, overlay)
            if (result.error != null) {
                return CommandOutcome(command.id, OutcomeStatus.FAILED, result.error.reasonCode, result.error.message)
            }
            onNeedsFinish(true)
            return CommandOutcome(command.id, OutcomeStatus.OK, "", result.terminalMessage)
        } finally {
            A11yRuntime.automationInProgress = false
        }
    }

    /** 执行释放动作：不经过无障碍界面流程，但仍与界面操作共用自动化串行队列。 */
    private fun executeRelease(command: Command.Release): CommandOutcome {
        A11yRuntime.automationInProgress = true
        return try {
            when (val result = releaseAction.run(command, command.expireAtMs)) {
                is ReleaseResult.Ok -> CommandOutcome(
                    command.id,
                    OutcomeStatus.OK,
                    "",
                    "已释放 ${result.doorNo} 号喷头",
                )

                is ReleaseResult.Failed -> CommandOutcome(
                    command.id,
                    OutcomeStatus.FAILED,
                    result.reasonCode,
                    result.message,
                )

                is ReleaseResult.Rejected -> CommandOutcome(
                    command.id,
                    OutcomeStatus.REJECTED,
                    result.reasonCode,
                    result.message,
                )
            }
        } finally {
            A11yRuntime.automationInProgress = false
        }
    }

    /**
     * 执行界面检视的手动操作：触摸、滑动、滚动、按键、输入与读取节点树。
     *
     * **多数操作不要求无障碍服务可用**：点击、滑动、滚动与按键均通过 root shell 的
     * `input` 命令执行（见 [ShellUiChannel]）。无障碍服务整体不可用时（总开关被系统设为 0
     * 且拒绝写回，恢复方式见 `A11yGuard`），上述操作仍可执行，是此时远程操作设备界面的唯一可用方式。
     *
     * 两项操作与无障碍服务相关：**读取节点树**无第二条通道（原因见 [UiTreeCodec]）；
     * **输入**的粘贴通道使用无障碍服务（[A11yUiChannel]），另一条 `keys` 通道通过 shell 执行。
     * 无障碍服务整体不可用时（恢复方式见 `A11yGuard`），输入切换至按键通道，与本组其余
     * shell 操作共同构成远程操作设备界面的可用方式。
     *
     * 同样设置 `automationInProgress`：这些操作会改变界面，若与崩溃守护的自动拉起
     * 并发，会干扰用户正在使用的界面。
     */
    private fun executeUiAction(command: Command): CommandOutcome {
        val a11y = A11yRuntime.source
        A11yRuntime.automationInProgress = true
        try {
            return when (command) {
                is Command.UiTouch -> {
                    val ok = if (command.toX != null && command.toY != null) {
                        ShellUiChannel.swipe(command.x, command.y, command.toX, command.toY, command.durationMs)
                    } else {
                        ShellUiChannel.tap(command.x, command.y)
                    }
                    outcome(command.id, ok, ReasonCodes.UI_NO_TARGET_AT_POINT, "该位置没有可点击的节点")
                }

                is Command.UiKey -> {
                    val key = UiKey.parse(command.key)
                        ?: return CommandOutcome(
                            command.id,
                            OutcomeStatus.FAILED,
                            ReasonCodes.UI_UNKNOWN_KEY,
                            "不支持的按键：${command.key}",
                        )
                    outcome(command.id, ShellUiChannel.key(key), ReasonCodes.UI_KEY_REJECTED, "系统拒绝了该按键")
                }

                is Command.UiInput -> executeInput(command, a11y)

                is Command.UiDump -> exportTree(command)

                else -> CommandOutcome(command.id, OutcomeStatus.FAILED, ReasonCodes.UI_UNSUPPORTED_ACTION, "不支持的操作")
            }
        } finally {
            A11yRuntime.automationInProgress = false
        }
    }

    private fun outcome(id: String, ok: Boolean, failCode: String, failMessage: String): CommandOutcome = if (ok) {
        CommandOutcome(id, OutcomeStatus.OK, "", "")
    } else {
        CommandOutcome(id, OutcomeStatus.FAILED, failCode, failMessage)
    }

    /**
     * 输入有两条并列通道：剪贴板粘贴支持中文，但本 ROM 的粘贴在第二次插入时会带出
     * 空格；按键注入没有空格问题却只走得通 ASCII——所以按键通道在这里再守一次
     * ASCII，无法保证时明确拒绝，不将损坏内容静默写入输入框。路径选择由网页端的
     * 使用者定；通道值缺失或不认识直接拒绝，不做静默回落。
     */
    private fun executeInput(command: Command.UiInput, a11y: A11yNodeSource?): CommandOutcome {
        when (command.channel) {
            "keys" -> {
                if (!command.text.all { it.code in 32..126 }) {
                    return CommandOutcome(
                        command.id,
                        OutcomeStatus.FAILED,
                        ReasonCodes.UI_KEYS_ASCII_ONLY,
                        "按键通道仅支持英文、数字与符号，中文请用粘贴通道",
                    )
                }
                val ok = ShellUiChannel.typeText(command.text)
                return outcome(command.id, ok, ReasonCodes.UI_TEXT_REJECTED, "系统拒绝了文本注入")
            }

            "clipboard" -> {
                val ok = a11y != null && A11yUiChannel.typeIntoFocus(a11y, command.text)
                return outcome(command.id, ok, ReasonCodes.UI_NO_EDITABLE_FIELD, "没有可输入的控件，或无障碍服务不可用")
            }

            else -> return CommandOutcome(
                command.id,
                OutcomeStatus.FAILED,
                ReasonCodes.UI_UNKNOWN_CHANNEL,
                "未知的输入通道：${command.channel}",
            )
        }
    }

    private fun captureImage(command: Command): CommandOutcome {
        // photo=摄像头（Camera1）；screen=全屏（screenrecord+MediaCodec）
        val imageBase64 = if (command is Command.Photo) {
            PhotoCapture.takePhoto()
        } else {
            ScreenCapture.captureJpegBase64()
        }
        val (failedCode, failedMessage) = if (command is Command.Photo) {
            ReasonCodes.CAMERA_CAPTURE_FAILED to "拍照失败"
        } else {
            ReasonCodes.SCREEN_CAPTURE_FAILED to "截屏失败"
        }
        return if (imageBase64 != null) {
            CommandOutcome(command.id, OutcomeStatus.OK, "", "", JSONObject().put("image_base64", imageBase64))
        } else {
            CommandOutcome(command.id, OutcomeStatus.FAILED, failedCode, failedMessage)
        }
    }

    /**
     * 导出界面节点树，数据放在 `data.xml`——格式与 `uiautomator dump` 一致。
     *
     * 节点树没有第二条通道：shell 侧的 `uiautomator dump` 会经 `UiAutomation` 接管
     * 系统无障碍会话，真机上出现过用它取几次节点后整机无障碍失效（因果未坐实，
     * 但风险远大于便利）。无障碍不在时如实失败，不给一个更差的替代。
     */
    private fun exportTree(command: Command): CommandOutcome {
        val tree = A11yRuntime.source?.let { UiTreeCodec.export(it, UI_DUMP_MAX_NODES.toInt()) }
            ?: return CommandOutcome(command.id, OutcomeStatus.FAILED, ReasonCodes.UI_NO_WINDOW, "无障碍服务不可用或未能读取窗口")
        return CommandOutcome(command.id, OutcomeStatus.OK, "", "", JSONObject().put("xml", tree))
    }

    companion object {
        private const val UI_DUMP_MAX_NODES = 2_000L
        private const val TAG = "CommandScheduler"

        /**
         * 命令落哪条队列。这是服务端 `ACTION_CHANNELS` 通道划分在设备端的镜像，
         * 由 [CommandSchedulerChannelTest] 与服务端逐动作对账——改任一侧都要两同步。
         */
        fun channelOf(command: Command): CommandChannel = when (command) {
            is Command.Photo, is Command.Screen -> CommandChannel.CAPTURE
            is Command.WaterOpen, is Command.WaterClose, is Command.WaterStatus -> CommandChannel.WATER
            else -> CommandChannel.AUTOMATION
        }
    }
}
