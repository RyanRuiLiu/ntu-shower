package com.ryanliu.ntushower.features.automation

import android.util.Log
import com.ryanliu.ntushower.core.clock.Uptime
import com.ryanliu.ntushower.core.config.AppConfig
import com.ryanliu.ntushower.core.config.RuntimeConfig
import com.ryanliu.ntushower.core.logging.CappedLogFile
import java.io.File

/**
 * 自动化流程的分段耗时记录。
 *
 * 存在原因：仅通过阅读代码无法确定该流程的瓶颈——每个等待均为「事件驱动 + 上限」，
 * 实际耗时取决于浴室 App 何时产生界面变化，只能依靠真实运行记录进行定位。
 *
 * 输出到 `/sdcard/ntu-shower/automation.log`，用 `device.exec` 直接 `cat` 取回。现场没有
 * logcat，这是将设备时序数据回传至开发机的唯一通道（崩溃日志使用同一路径）。
 *
 * 时间基准用单调时钟（[Uptime]，开机以来的毫秒数）：设备没有 NTP，墙上时钟会被运维
 * 改动、掉电重启后跳变，用它算分段会算出负数。落盘的绝对时刻与 device.log 的
 * `uptime_ms` 同源，两份日志能按时间对上；协议时间的分工见 core/clock。
 *
 * 由 `automation_trace_enabled` 开关控制，默认关——每次记录都要开一次文件，持续开启
 * 是无谓的开销，而它的用途本就是"要量的时候量一轮"。
 */
object AutomationTrace {

    private const val TAG = "AutomationTrace"

    private const val FILE_NAME = "automation.log"

    /**
     * 页面重算统计的落盘间隔（次）。
     *
     * 逐条落盘等于每次重算都开关一次文件——记录本身成了被测对象，量出来的数也就不作数了。
     * 累计达到该次数后写入一行，写入量降低两个数量级，同时保留所需指标：重算频率、单次耗时、
     * 实际发生页面变化的次数。
     */
    private const val REFRESH_FLUSH_EVERY = 50

    private val refreshWindow = RefreshWindow(REFRESH_FLUSH_EVERY)

    /**
     * 开始记录一轮流程；开关关闭时返回 null。
     *
     * 调用方收到 null 时无需执行任何操作，各标记点写为 `trace?.mark(...)` 即可——不得为
     * 记录功能给流程增加分支，否则会使"关闭记录"与"开启记录"执行不同的代码路径。
     */
    fun begin(label: String): Trace? {
        if (!RuntimeConfig.automationTraceEnabled) return null
        return Trace(label)
    }

    /** 一轮流程的分段记录器。 */
    class Trace(private val label: String) {

        private val startedAt = Uptime.nowMs()
        private var lastAt = startedAt

        /** 记一个分段：输出距上一段的耗时与累计耗时。 */
        fun mark(step: String) {
            val now = Uptime.nowMs()
            append("$label $step +${now - lastAt}ms (累计 ${now - startedAt}ms)")
            lastAt = now
        }

        /** 收尾：输出总耗时。之后不应再调用 [mark]。 */
        fun end(outcome: String) {
            val now = Uptime.nowMs()
            append("$label end=$outcome total=${now - startedAt}ms")
        }
    }

    /**
     * 记一次页面状态重算。
     *
     * 这条记录回答三个问题：**重算频率**（`span/n`）、**单次耗时**（`avg` 与 `max`）、
     * 以及**其中实际发生页面变化的次数**（`changed`）。
     *
     * 第三项为过滤噪声事件后最关键的指标：事件总数与来源已由
     * [PageEventRules] 在入口过滤，无需在此重复记录。
     */
    fun recordRefresh(costMs: Long, state: String, changed: Boolean) {
        if (!RuntimeConfig.automationTraceEnabled) return
        val line = refreshWindow.add(costMs, state, changed, Uptime.nowMs()) ?: return
        append(line)
    }

    /**
     * 记一次"取页面特征"所花的时间（毫秒）。
     *
     * 一段识别的耗时里，取根节点与取特征是两笔来历完全不同的开销：前者是系统在活动窗口上
     * 取一次节点树，与树的大小无关（实测 35ms）；后者是将取回的树遍历一次、归约为资源 ID 到
     * 文本的表（实测约 6ms）。仅记录总耗时无法确定应优化哪一段——本次正是通过分开记录，才发现
     * "交给系统按 ID 查"看着更省、实则是另一次系统调用，每次多花 26ms。
     *
     * 仅累加在内存中，达到批次后随 [recordRefresh] 一并写入，因此调用频率较高不会产生额外开销。
     */
    fun recordQueryTime(ms: Long) {
        if (!RuntimeConfig.automationTraceEnabled) return
        refreshWindow.addQuery(ms)
    }

    private fun append(text: String) {
        Log.d(TAG, text)
        val dir = File(AppConfig.WORK_DIR).apply { mkdirs() }
        CappedLogFile.append(File(dir, FILE_NAME), "[${Uptime.nowMs()}] $text\n", CappedLogFile.DEFAULT_MAX_BYTES)
    }
}

/**
 * 页面重算的滑动统计：每累计一个批次写入一行。
 *
 * 为什么不逐条记流水，见 [AutomationTrace] 里 `REFRESH_FLUSH_EVERY` 的说明。这里只留能回答
 * 问题的几个数——总数、跨度、均值、峰值、查询那一段的均值与峰值、真换页的次数、以及最后
 * 停在哪一页。
 */
internal class RefreshWindow(private val flushEvery: Int) {

    private var count = 0
    private var changedCount = 0
    private var totalMs = 0L
    private var maxMs = 0L
    private var queryTotalMs = 0L
    private var queryMaxMs = 0L
    private var openedAtMs = 0L
    private var lastState = ""

    /** 累加一次按 ID 查询的耗时；由 [AutomationTrace.recordQueryTime] 转发。 */
    @Synchronized
    fun addQuery(ms: Long) {
        queryTotalMs += ms
        if (ms > queryMaxMs) queryMaxMs = ms
    }

    /** 记录一次重算；累计达到批次时返回待写入记录（可能为多行），否则返回 null。 */
    @Synchronized
    fun add(costMs: Long, state: String, changed: Boolean, nowMs: Long): String? {
        if (count == 0) openedAtMs = nowMs
        count++
        if (changed) changedCount++
        totalMs += costMs
        if (costMs > maxMs) maxMs = costMs
        lastState = state
        if (count < flushEvery) return null
        val line = "refresh n=$count span=${nowMs - openedAtMs}ms avg=${totalMs / count}ms " +
            "max=${maxMs}ms qavg=${queryTotalMs / count}ms qmax=${queryMaxMs}ms " +
            "changed=$changedCount last=$lastState"
        count = 0
        changedCount = 0
        totalMs = 0
        maxMs = 0
        queryTotalMs = 0
        queryMaxMs = 0
        return line
    }
}
