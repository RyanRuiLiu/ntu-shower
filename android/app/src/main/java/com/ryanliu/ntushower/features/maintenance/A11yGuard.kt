package com.ryanliu.ntushower.features.maintenance

import android.util.Log
import com.ryanliu.ntushower.core.a11y.A11yRuntime
import com.ryanliu.ntushower.core.clock.Uptime
import com.ryanliu.ntushower.core.logging.DeviceLog
import com.ryanliu.ntushower.core.shell.RootShell

/**
 * 无障碍链路守护：核对总开关与服务清单，不对就修。
 *
 * ## 为什么不能只保证"清单里有本应用"
 *
 * 无障碍由**两个**设置共同决定：总开关 `accessibility_enabled` 与服务清单
 * `enabled_accessibility_services`。仅核对清单会遗漏总开关被关闭的情况；真机上
 * 曾发生：清单完整但总开关为 0，导致设备上**所有**无障碍服务同时失效；本应用
 * 失去无障碍这个自举锚点（`onServiceConnected` 里拉起主服务），同机的旧系统
 * 一并瘫痪。此前的实现只查清单，故障期间每次都判定"正常"而放行，一次都没修。
 *
 * 这两项之外还有**第三个**前提：系统手上那份"已安装无障碍服务"的表里得有本组件。
 * 那是 `AccessibilityManagerService` 从 `PackageManager` 查出来的结果，本模块**够不着**：
 * 它不在 `settings` 里，也不随这两项变化刷新。真机上见过它过期——OTA 换包后系统走了卸载
 * 路径（`Force stopping ... : uninstall pkg`），将本组件从该表中移除但未重新加入，导致清单与
 * 总开关均正确、服务仍未绑定，`dumpsys accessibility` 的服务清单中也不存在本应用。
 *
 * 那张表恢复正常的实例：**Android 运行时重启**（system_server 重启后会重新扫描）。试过用
 * 广播 `PACKAGE_CHANGED` 促使其重新扫描，代价是 system_server 直接崩溃（缺少 user handle，
 * `UsageStatsService` 的接收器抛未捕获异常），整个运行时跟着重启——比它要修的问题更重，
 * 已撤掉。所以这一项**不在本模块的能力范围内**，`ensureAvailable` 只如实回报失败，真遇到
 * 该情形由现场按"重启设备"处置。
 *
 * ## 总开关被回写时的可用路径
 *
 * 总开关为 0 时 `settings put secure accessibility_enabled 1` 会被系统**立即回写
 * 为 0**（紧接写入读取仍是 0，毫秒级），`content insert` 同样无效；对照组的自建
 * key 写入正常，说明写入路径本身没坏，是这个开关的变更被拒。
 *
 * 可用路径分两步：先**绕过变更通知直接写存储**，再制造一次 0→1 跳变。跳变不是
 * 多余的——直接写入仅修改存储，系统内存中的开关状态不会因此刷新，只有一次真实的
 * 0→1 变化才会让它重新加载配置并绑定服务。真机验证：按此顺序执行后总开关稳定为
 * 1，服务重新绑定，界面操作恢复。
 *
 * 旧系统的同类守护每 60 秒用 `settings put` 重试一次，同样写不进去——只重试
 * 标准接口不足以恢复。
 */
object A11yGuard {

    private const val TAG = "A11yGuard"

    /** 无障碍设置在系统数据库中的位置：标准接口被拒时的替代写入目标。 */
    private const val SETTINGS_DB = "/data/data/com.android.providers.settings/databases/settings.db"

    /** 将总开关写为开启的 SQL。`settings put` 被系统回写时，改用直接写入存储。 */
    private const val SQL_SET_ENABLED = "update secure set value='1' where name='accessibility_enabled'"

    /** 摘除与放回之间留的间隔（秒）：太短会被系统合并成同一次评估，重绑也就不会发生。 */
    private const val REBIND_GAP_S = 1

    private const val APP_PACKAGE = "com.ryanliu.ntushower"
    private const val COMPONENT = "$APP_PACKAGE/.service.A11yService"

    /** 修完之后等系统重绑的上限。 */
    private const val BIND_WAIT_MS = 10_000L

    /**
     * 换包/进程重启后先等系统自己重绑的窗口。
     *
     * 系统在包被替换后会调度 A11yService 重启（真机约 1–5 秒）。此时设置全对、只是还没
     * 绑定完成；立即移除清单会触发系统将总开关置 0，反而需等待下一个看门狗周期。应先等待其自行绑定。
     */
    private const val SYSTEM_REBIND_GRACE_MS = 6_000L

    /** 等待重绑时的轮询间隔。 */
    private const val BIND_POLL_MS = 250L

    /** 核对并按需修复；返回修复后链路是否完整。链路本已完整时是只读操作。 */
    fun ensureAvailable(deviceLog: DeviceLog): Boolean {
        var switch = readSwitch()
        var list = readServiceList()
        val bound = A11yRuntime.source != null
        if (!A11yState.needsRepair(switch, list, COMPONENT, bound)) return true

        Log.w(TAG, "accessibility degraded: bound=$bound enabled=$switch, repairing")
        deviceLog.lifecycle("a11y.repair-started", "bound=$bound enabled=$switch list=$list")
        if (!bound && !A11yState.needsRepair(switch, list, COMPONENT, bound = true)) {
            // 设置全对却没绑上：先给系统一个自然重绑窗口。换包后它已经调度了 A11yService
            // 重启；立即清除列表会将 accessibility_enabled 置为 0（实测），反而延后至下一个
            // 看门狗。窗口结束后仍未绑定，才说明系统侧绑定确实失效，执行强制重新绑定。
            if (waitForBind(SYSTEM_REBIND_GRACE_MS)) {
                Log.i(TAG, "accessibility restored by system rebind")
                deviceLog.lifecycle("a11y.restored", "by=system-rebind")
                return true
            }
            Log.w(TAG, "accessibility still unbound after grace, forcing rebind")
            deviceLog.lifecycle("a11y.rebind", "reason=unbound-after-grace")
            rebind()
            // **必须重新读**：rebind 把清单摘空会让系统把总开关置 0，修复前的 switch
            // 已是过期读数；沿用该读数会跳过 enableSwitch，链路需等待下一个看门狗周期才能恢复。
            switch = readSwitch()
            list = readServiceList()
        }
        // **先补清单，再开总开关**：重装换包会把 enabled_accessibility_services 清空，
        // 清单为空时开总开关会被系统立即回写为 0（2026-10-25 2F 实测）。顺序反过来
        // 为本次故障的另一部分：清单恢复时总开关已被拒绝，仍需等待下一个看门狗周期。
        if (!A11ySettingsMerge.contains(list, COMPONENT)) appendToServiceList()
        if (!A11yState.isSwitchOn(switch)) enableSwitch()

        val stillBound = waitForBind()
        if (stillBound) {
            Log.i(TAG, "accessibility restored")
            deviceLog.lifecycle("a11y.restored", "by=guard")
        } else {
            Log.e(TAG, "accessibility repair failed")
            deviceLog.error("a11y.repair-failed", "enabled=${readSwitch()} list=${readServiceList()}")
        }
        return stillBound
    }

    /**
     * 等系统把服务绑回来，最多 [BIND_WAIT_MS]。
     *
     * `settings put` 之后系统的重绑是**异步**的，几百毫秒到数秒不等。写完就立刻读
     * `A11yRuntime.source` 多半还是 null，于是刚刚修好的那一次被记成
     * `accessibility repair failed`——排障时把人往完全相反的方向带。
     *
     * 仅执行一轮等待，不设计多层重试循环：看门狗本身即重试入口，60 秒后会再次触发。
     * 这个方法只在修复路径上调用（链路本来就完整时提前返回了），正常运行时不会走到。
     */
    private fun waitForBind(timeoutMs: Long = BIND_WAIT_MS): Boolean {
        val deadline = Uptime.nowMs() + timeoutMs
        while (Uptime.nowMs() < deadline) {
            if (A11yRuntime.source != null) return true
            Thread.sleep(BIND_POLL_MS)
        }
        return A11yRuntime.source != null
    }

    /**
     * 将本组件从服务清单中移除后重新写入，以触发系统重新绑定。
     *
     * 只对"设置正确但服务没绑上"这一种故障有用——那种状态下改任何值都不触发重新评估，
     * 因为值本来就没变。真机上靠这条把整片失效的界面能力救了回来。
     */
    private fun rebind() {
        val full = readServiceList()
        val without = full.split(':').filter { it.isNotBlank() && !it.contains(APP_PACKAGE) }.joinToString(":")
        RootShell.control.exec("settings put secure enabled_accessibility_services \"$without\"")
        // 给系统一点时间处理上一次变更，否则两次写入可能被合并成同一次评估
        RootShell.control.exec("sleep $REBIND_GAP_S; settings put secure enabled_accessibility_services \"$full\"")
    }

    private fun readSwitch(): String = RootShell.control.exec("settings get secure accessibility_enabled").output.trim()

    private fun readServiceList(): String =
        RootShell.control.exec("settings get secure enabled_accessibility_services").output.trim()

    /** 把本应用并入服务清单（append 语义，不覆盖设备上已有的其他无障碍服务）。 */
    private fun appendToServiceList() {
        val merged = A11ySettingsMerge.mergeSettingsValue(readServiceList(), COMPONENT)
        RootShell.control.exec("settings put secure enabled_accessibility_services \"$merged\"")
    }

    /** 打开总开关：先调用标准接口，被回写时改用直接写入存储并附加一次跳变（理由见类注释）。 */
    private fun enableSwitch() {
        RootShell.control.exec("settings put secure accessibility_enabled 1")
        if (A11yState.isSwitchOn(readSwitch())) return

        RootShell.control.exec("sqlite3 $SETTINGS_DB \"$SQL_SET_ENABLED\"")
        RootShell.control.exec("settings put secure accessibility_enabled 0")
        RootShell.control.exec("settings put secure accessibility_enabled 1")
    }
}
