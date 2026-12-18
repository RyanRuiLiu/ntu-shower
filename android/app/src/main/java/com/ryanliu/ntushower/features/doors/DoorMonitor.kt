// 设备 ROM 冻结在 Android 4.4（API 19）：FileObserver(String, Int) 构造函数在新版 SDK
// 中废弃（改用 File 参数的重载，要求 API 29+），在 19 上是唯一可用路径。
@file:Suppress("DEPRECATION")

package com.ryanliu.ntushower.features.doors

import android.os.FileObserver
import android.util.Log
import com.ryanliu.ntushower.core.config.AppConfig
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

/**
 * 事件驱动采集：监听浴室 App 数据库目录，bath.db 发生写入后触发采集回调。
 * 1 秒防抖——sqlite3 事务期间会产生多条事件，合并为一次读取。
 *
 * 掩码必须含 MODIFY：浴室 App 长持数据库 fd，事务写入只触发 MODIFY 不触发
 * CLOSE_WRITE（真机实测漏报教训，见 docs/architecture.md）。
 *
 * ## 采集期间来的事件不能丢
 *
 * 一次采集从防抖等待开始、经读取与入队、到 [onChange] 返回为止，占住闸门几百毫秒。
 * 这期间到达的事件**必须记录一次并在处理完成后补执行一次**，不得丢弃：该数百毫秒内到达的
 * 很可能正是某位用户「释放／清零」的那一帧。丢了它，这个喷头在网页端会整夜显示"淋浴中"，
 * 服务端那条会话也一直不结束、时长持续累加——直到任意一个喷头下次写库才被纠正。
 */
class DoorMonitor(private val onChange: () -> Unit) :
    FileObserver(AppConfig.BATH_DB_DIR, CLOSE_WRITE or MODIFY or DELETE or MOVED_TO) {

    /** 当前是否有一轮采集正在执行（从防抖等待开始，至 [onChange] 返回为止）。 */
    private val running = AtomicBoolean(false)

    /** 执行期间再次到达事件：记录一次，并在收尾时补执行。 */
    private val pending = AtomicBoolean(false)

    /** 单线程执行器：防抖等待与采集不占主线程；销毁时可中断。 */
    private val executor: ExecutorService = Executors.newSingleThreadExecutor { runnable ->
        Thread(runnable, "door-monitor").apply { isDaemon = true }
    }

    override fun onEvent(event: Int, path: String?) {
        if (!DoorEventFilter.isRelevant(path, AppConfig.BATH_DB_FILE)) return
        if (executor.isShutdown) return
        if (!running.compareAndSet(false, true)) {
            pending.set(true)
            return
        }
        Log.d(TAG, "db event 0x${event.toString(16)}, capture scheduled")
        executor.execute {
            try {
                Thread.sleep(REPORT_DEBOUNCE_MS)
                // 防抖等待期间累积的事件在此处一次性处理
                do {
                    pending.set(false)
                    onChange()
                } while (pending.get())
            } catch (e: InterruptedException) {
                Thread.currentThread().interrupt()
            } finally {
                running.set(false)
                // 循环退出与释放限制之间存在更窄的窗口：此时事件已置位 pending，
                // 但无后续处理。此处额外执行一轮并提交该事件。
                if (pending.getAndSet(false) && !executor.isShutdown) onEvent(0, AppConfig.BATH_DB_FILE)
            }
        }
    }

    /** 停掉文件监听与执行器；Service 销毁时调用。 */
    fun shutdown() {
        stopWatching()
        executor.shutdownNow()
    }

    companion object {
        private const val REPORT_DEBOUNCE_MS = 1_000L
        private const val TAG = "DoorMonitor"
    }
}
