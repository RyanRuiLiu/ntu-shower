package com.ryanliu.ntushower.features.commands

import com.ryanliu.ntushower.features.automation.CommandScheduler
import com.ryanliu.ntushower.transport.SupportedActions
import org.json.JSONObject

/**
 * action + params → [CommandScheduler.Command] 的映射。
 *
 * 独立于 [com.ryanliu.ntushower.service.AgentService]：那是传输层的宿主，
 * 负责收帧、去重、回报；"某个 action 对应哪条命令、参数怎么取"是纯粹的数据
 * 转换，放在一起会让传输层承担它不需要知道的协议细节。
 *
 * 只处理入队执行的命令。设备维护类（重启/执行）即时执行，见
 * [com.ryanliu.ntushower.service.DeviceMaintenance]。
 */
object CommandFactory {

    /**
     * 解析一条入队执行的命令；不属于此类返回 null。
     *
     * 必填参数通过 `optInt` 读取：在服务端请求模型中为必填，缺失时服务端不会下发，设备端
     * 重复校验会形成第二处相同结论。可空参数（`to_x` 与 `to_y`）必须使用 `has()` 判断：`optInt`
     * 默认值为 0，而 0 为合法坐标，无法与"未提供"区分。
     */
    fun create(action: String, params: JSONObject, commandId: String): CommandScheduler.Command? = when (action) {
        SupportedActions.SESSION_ASSIGN -> CommandScheduler.Command.Assign(
            id = commandId,
            doorNo = params.optInt("door_no"),
            certNo = params.optString("cert_no"),
            password = params.optString("password"),
        )

        SupportedActions.SESSION_SETTLE -> CommandScheduler.Command.Settle(
            id = commandId,
            certNo = params.optString("cert_no"),
            password = params.optString("password"),
        )

        SupportedActions.SESSION_RELEASE -> CommandScheduler.Command.Release(
            id = commandId,
            doorNo = params.optInt("door_no"),
            expectedState = params.optString("expected_state"),
            expectedCertNo = params.optString("expected_cert_no"),
            expectedAccNo = params.optString("expected_acc_no"),
            expectedBathTimeS = params.optInt("expected_bath_time_s"),
            expectedStatusRaw = params.optInt("expected_status_raw"),
        )

        SupportedActions.CAMERA_CAPTURE -> CommandScheduler.Command.Photo(commandId)

        SupportedActions.SCREEN_CAPTURE -> CommandScheduler.Command.Screen(commandId)

        SupportedActions.UI_DUMP -> CommandScheduler.Command.UiDump(commandId)

        SupportedActions.UI_TOUCH -> CommandScheduler.Command.UiTouch(
            id = commandId,
            x = params.optInt("x"),
            y = params.optInt("y"),
            toX = params.optIntOrNull("to_x"),
            toY = params.optIntOrNull("to_y"),
            durationMs = params.optInt("duration_ms", DEFAULT_SWIPE_MS),
        )

        SupportedActions.UI_KEY -> CommandScheduler.Command.UiKey(commandId, params.optString("key"))

        // 通道是必填项：缺了或值不认识，命令在 executeUiAction 里被明确拒绝，不做静默回落
        SupportedActions.UI_INPUT ->
            CommandScheduler.Command.UiInput(commandId, params.optString("text"), params.optString("channel"))

        else -> waterCommand(action, params, commandId)
    }

    /**
     * 水控板动作单独成组：服务端仅提供逻辑喷头编号；板卡与板内喷头编号由设备端 waterList 解析。
     * 从主 `when` 里拆出来只为让每个函数的复杂度保持在阈值内，分支本身没有变化。
     */
    private fun waterCommand(action: String, params: JSONObject, commandId: String): CommandScheduler.Command? =
        when (action) {
            SupportedActions.WATER_OPEN -> CommandScheduler.Command.WaterOpen(commandId, params.optInt("door_no"))
            SupportedActions.WATER_CLOSE -> CommandScheduler.Command.WaterClose(commandId, params.optInt("door_no"))
            SupportedActions.WATER_STATUS -> CommandScheduler.Command.WaterStatus(commandId)
            else -> null
        }

    /** 取一个可空整数：键不存在返回 null，存在则返回值（含 0）。 */
    private fun JSONObject.optIntOrNull(key: String): Int? = if (has(key)) optInt(key) else null

    /** 滑动默认时长（毫秒）。太短会被识别成快速抛掷而非拖动。 */
    private const val DEFAULT_SWIPE_MS = 300
}
