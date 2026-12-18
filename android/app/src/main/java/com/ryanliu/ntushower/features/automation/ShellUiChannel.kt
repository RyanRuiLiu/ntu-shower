package com.ryanliu.ntushower.features.automation

import android.util.Log
import com.ryanliu.ntushower.core.shell.RootShell

/**
 * 界面操作的 root shell 实现：点击、滑动、按键。
 *
 * ## 什么时候走这一条
 *
 * 界面检视的这几样**只有这一条通道**：它们是坐标语义，而远程操作的人本来就是指着截图上的
 * 位置点下去的——坐标天然对应，不必绕到节点树上。无障碍那侧只保留文本输入
 * （[A11yUiChannel]），因为中文必须走剪贴板粘贴。分工见
 * `com.ryanliu.ntushower.features.automation.CommandScheduler` 的 `executeUiAction`。
 *
 * 真机上曾出现无障碍**整体**失效（总开关被系统设为 0 且拒绝写回，恢复方式见
 * `com.ryanliu.ntushower.features.maintenance.A11yGuard`）：此时以下操作仍可正常执行，是远程
 * 操作设备界面的唯一可用方式。
 *
 * ## 命令在本 ROM 上的实测结论
 *
 * DS83X / Android 4.4.4。下表第三列的"判据"指**当时的验证方式**——观察界面
 * 是否实际变化（截图或节点树前后比对），而非检查命令退出码。早期按退出码判断曾得出
 * "`input keyevent` 无效"的错误结论，原因是在不可滚动的界面上取证据，不是命令本身的问题。
 *
 * 这与 [run] 使用退出码判定成败属于不同机制：后者判定的是"命令是否执行"。
 *
 * | 命令 | 结论 | 判据 |
 * |---|---|---|
 * | `input tap` | 可用 | 设置界面节点树前后 DIFF |
 * | `input swipe` | 可用 | 同上 |
 * | `input keyevent` | 可用 | 前台 Activity 由设置变为桌面 |
 * | `input text` | 可用（仅 ASCII） | 拨号盘 `digits` 节点文本变为写入值 |
 *
 * `input text` 按字节处理，**非 ASCII 内容会损坏**——中文必须使用无障碍的剪贴板粘贴
 * （[A11yUiChannel]）。但粘贴在字段的**第二次**插入时会带出一个空格（本 ROM 的
 * widget 行为，两次发送之间必现；单次粘贴的自动化分配不受影响），而按键注入没有
 * 这个问题。因此文本输入在 [typeText]（仅 ASCII）与无障碍粘贴两条通道并存，由
 * 调用方按内容与需要选择，见 `executeUiAction`。
 */
object ShellUiChannel {

    private const val TAG = "ShellUiChannel"

    private val DURATION = Regex("""\d+""")

    /** 点击。 */
    fun tap(x: Int, y: Int): Boolean = run("input tap $x $y", "tap")

    /**
     * 从 `(fromX, fromY)` 滑到 `(toX, toY)`，`durationMs` 是按下到抬起的时长。
     *
     * 显式给时长：`input swipe` 不传时长时用一个很短的值，会被识别成快速抛掷
     * 而非拖动。
     */
    fun swipe(fromX: Int, fromY: Int, toX: Int, toY: Int, durationMs: Int): Boolean {
        // 时长必须是正整数：`input swipe` 收到非数字会整条命令失败，
        // 而失败信息只说明"用法错误"，不指出是哪个参数
        if (!isPositive(durationMs)) {
            Log.w(TAG, "invalid swipe duration: $durationMs")
            return false
        }
        return run("input swipe $fromX $fromY $toX $toY $durationMs", "swipe")
    }

    /** 系统按键。 */
    fun key(key: UiKey): Boolean = run("input keyevent ${key.keyCode}", "key ${key.name}")

    /**
     * 按键注入文本（仅 ASCII；非 ASCII 由调用方拦截，见 `executeUiAction` 的守卫）。
     *
     * 整串放入双引号内，并对 shell 元字符进行转义；与旧项目 bridge-server 的做法一致，
     * 该路径在本项目接手前已长期使用。包含空格的文本因此可完整传递。
     */
    fun typeText(text: String): Boolean {
        val escaped = text
            .replace("\\", "\\\\")
            .replace("\"", "\\\"")
            .replace("$", "\\$")
            .replace("`", "\\`")
        return run("""input text "$escaped"""", "text")
    }

    /**
     * 执行一条 input 命令。
     *
     * 判定依据为**命令是否执行成功**（shell 退出码），而非"界面是否随之改变"；后者需再执行
     * 一次节点树或截图比对，成本高一个量级，而调用方仅需确认命令已发送且未报错。
     * 两者不能使用同一判据的原因见类文档中的实测表。
     */
    private fun run(command: String, label: String): Boolean {
        val result = RootShell.control.exec(command)
        val ok = result.exitCode == 0
        if (!ok) Log.w(TAG, "$label failed: ${result.output.take(120)}")
        return ok
    }

    private fun isPositive(value: Int): Boolean = value > 0 && DURATION.matches(value.toString())
}
