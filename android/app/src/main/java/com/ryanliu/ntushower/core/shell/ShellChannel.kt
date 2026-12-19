package com.ryanliu.ntushower.core.shell

import android.util.Log
import java.io.BufferedReader
import java.io.DataOutputStream
import java.io.InputStreamReader
import java.util.UUID
import java.util.concurrent.FutureTask
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException

/**
 * 单条常驻 root shell 通道。
 *
 * 进程仅启动一次，命令通过 stdin 持续下发，并以标记行分隔输出（该模式已在旧系统真机验证）。
 * 不采用"每条命令独立启动进程"的原因：测量结果表明进程启动成本占主导
 * （约 100ms/次）；改为常驻进程后，单条命令耗时降至毫秒级。
 *
 * ## 单通道对应串行队列
 *
 * 命令由 `@Synchronized` 串行化，**同一通道上的命令必然相互排队**。因此通道
 * 的划分依据为用途而非性能：若将数据库读取与界面注入放入同一通道，单条慢命令会
 * 导致喷头状态上报延迟相同时间。通道数量与划分方式见 [RootShell] 的类文档。
 *
 * 超时为必需项：命令未返回时 `readLine()` 会永久阻塞，而该通道为串行执行，一条
 * 阻塞命令（等待输入或阻塞于内核）会冻结本通道的全部调用，并进一步阻塞其调用方。
 *
 * ## 超时仅停止等待，不会终止命令
 *
 * 真机上曾出现占用 99% CPU 的孤儿进程：超时后 `process.destroy()` 仅终止 Java 直接启动的
 * 进程，实际执行命令的 `sh` 被 init 收养并继续执行至结束。取舍与实现见 [wrap] 与
 * [terminateRunningCommand]。
 */
class ShellChannel(private val name: String) {

    /**
     * 单条命令的最大累计输出（字节），**可在运行时调整**。
     *
     * 由 [RootShell.command] 的调用方设置（`AgentService.DEVICE_EXEC_MAX_OUTPUT_BYTES`，
     * 在配置同步时写入）。默认不限制，因为常驻通道执行的均为本程序定义的短命令；仅
     * 承载"内容长度不可预期"的通道需要设置该值。
     *
     * 该限制在**读取时**生效，而非读取后截断；单条 `dumpsys` 输出可一次性读入内存，足以导致
     * agent 进程被系统终止，设备随之离线。
     */
    @Volatile
    var maxOutputBytes: Int = Int.MAX_VALUE

    /**
     * 单次 shell 调用结果。
     *
     * 成功与否**仅依据 [exitCode]**，不另设布尔字段，避免两个字段表达同一事实而产生不一致。
     * 无法读取退出码时取值为 [ShellOutput.UNKNOWN_EXIT_CODE]，与真实退出码 0 区分。
     *
     * [timedOut] 与失败分别表示，是为了让上层能够上报协议中的 `timeout` 状态而非笼统的
     * `failed`；二者对客户端语义不同：超时表示结果未知，失败表示结果已确定且为未成功。
     */
    data class Result(
        val output: String,
        val exitCode: Int = ShellOutput.UNKNOWN_EXIT_CODE,
        val timedOut: Boolean = false,
    )

    private var process: Process? = null
    private var stdin: DataOutputStream? = null
    private var stdout: BufferedReader? = null

    /**
     * 启动常驻进程；超过 [SHELL_START_TIMEOUT_MS] 未完成即视为失败。
     *
     * 启动上限不可省略：`Runtime.exec` 本身不可中断，ROM 的 `su` 若在启动阶段阻塞则不会
     * 返回。真机上曾出现该情况：本通道的 `@Synchronized` 被永不返回的调用持续持有，而调用它的
     * 执行器为单线程，排队在该执行器上的每条命令均无响应，服务端仅观测到连续超时，
     * 设备侧也无法上报超时（上报同样经过该执行器）。
     */
    @Synchronized
    private fun ensureShell(): Boolean {
        process?.let { p ->
            try {
                p.exitValue()
            } catch (e: IllegalThreadStateException) {
                return true // 仍存活
            }
            process = null
        }
        val task = FutureTask { startShell() }
        Thread(task, "root-shell-start").apply {
            isDaemon = true
            start()
        }
        return try {
            task.get(SHELL_START_TIMEOUT_MS, TimeUnit.MILLISECONDS)
        } catch (e: Exception) {
            // 超时表示启动线程可能仍阻塞于 exec，无法回收，会泄漏一个线程。这是有意的
            // 取舍：允许泄漏单个线程，避免本通道阻塞调用方执行器。
            Log.w(TAG, "[$name] su did not start within ${SHELL_START_TIMEOUT_MS}ms: ${e.message}")
            resetShell()
            false
        }
    }

    /** 实际启动进程；该调用位于 [ensureShell] 的带超时任务中，因此无需单独设置超时。 */
    private fun startShell(): Boolean = try {
        val started = Runtime.getRuntime().exec("su")
        process = started
        stdin = DataOutputStream(started.outputStream)
        // 两侧均显式指定 UTF-8。不得依赖平台默认编码：命令可能包含中文（远程命令由本程序
        // 下发，内容长度不可预期），而 su 链路上的字节按 UTF-8 交换。
        stdout = BufferedReader(InputStreamReader(started.inputStream, Charsets.UTF_8))
        Thread {
            try {
                started.errorStream.readBytes() // 丢弃 stderr，避免缓冲区被填满。
            } catch (_: Exception) {
                // stderr 读取失败不影响命令执行
            }
        }.start()
        true
    } catch (e: Exception) {
        Log.e(TAG, "[$name] failed to start su: ${e.message}")
        false
    }

    @Synchronized
    fun exec(command: String, timeoutMs: Long = DEFAULT_TIMEOUT_MS): Result {
        if (!ensureShell()) {
            return Result("root shell unavailable")
        }
        val stamp = System.nanoTime()
        val marker = "__DONE_${stamp}_${UUID.randomUUID().toString().take(8)}__"
        val pidFile = "/data/local/tmp/ntu-shower-$name-$stamp.pid"
        val input = requireNotNull(stdin) { "root shell stdin unavailable after ensureShell" }
        return try {
            // 使用 write(ByteArray) 而非 writeBytes(String)。
            //
            // `writeBytes` 的语义为"逐字符写出并**丢弃高 8 位**"，中文命令到达设备后会变为
            // 一串 ASCII 噪声。真机验证：`echo 测试` 实际执行 `echo K-`，原因在于
            // 「测」为 U+6D4B、「试」为 U+8BD5，低 8 位分别为 0x4B 与 0xD5。
            input.write(wrap(command, marker, pidFile).toByteArray(Charsets.UTF_8))
            input.flush()
            when (val captured = readUntil(marker, timeoutMs, pidFile)) {
                null -> Result("命令超过 ${timeoutMs}ms 未返回", timedOut = true)
                else -> Result(captured.output, captured.exitCode)
            }
        } catch (e: Exception) {
            // 管道断裂：销毁进程，下次调用重新拉起
            resetShell()
            Result(e.message ?: "shell broken")
        }
    }

    /**
     * 读取输出直到标记行；超时或读取异常时返回 null。
     *
     * 超时路径执行两项操作，缺一不可：**终止该命令**（[terminateRunningCommand]），因为
     * "停止等待"不等于"命令已终止"；**销毁进程**，因为读线程正阻塞于 readLine，只有关闭管道
     * 才能使其退出，否则每次超时都会泄漏一个阻塞线程。
     */
    private fun readUntil(marker: String, timeoutMs: Long, pidFile: String): ShellOutput.Captured? {
        val reader = stdout ?: return null
        val task = FutureTask {
            ShellOutput.collect(reader.lineSequence(), marker, maxOutputBytes)
        }
        Thread(task, "root-shell-read").apply {
            isDaemon = true
            start()
        }
        return try {
            task.get(timeoutMs, TimeUnit.MILLISECONDS)
        } catch (e: TimeoutException) {
            Log.w(TAG, "[$name] command timed out after ${timeoutMs}ms, terminating it and recycling shell")
            terminateRunningCommand(pidFile)
            resetShell()
            null
        } catch (e: Exception) {
            Log.w(TAG, "[$name] read failed: ${e.message}, recycling shell")
            resetShell()
            null
        }
    }

    /**
     * 将单条命令包装为可终止的形式。
     *
     * 若不包装，超时后该命令**仍在设备上执行**：[resetShell] 的 `process.destroy()`
     * 仅作用于 Java 直接启动的进程，而设备上的实际进程链为 `su → su → su → sh`
     * （真机 `ps` 实测），该方法仅终止最上层进程，执行命令的 `sh` 被 init 收养后继续执行至结束。
     * 真机上曾出现占用 99% CPU 的孤儿进程，而对应请求早已上报超时。
     *
     * 包装用于获取该命令的 pid：命令在子 shell 中后台执行，pid 写入本次命令专用
     * 文件，超时后由 [terminateRunningCommand] 根据该文件终止命令。
     *
     * `< /dev/null` 为必需项：后台任务默认继承常驻 shell 的 stdin，读取 stdin 的命令
     * 会读取**后续命令**的输入，导致后续每条命令均需等待完整超时。
     *
     * 退出码与标记由同一次 echo 输出，二者必然位于同一行。`$?` 必须紧跟对应命令
     * （此处中间包含一步 `rm`，因此先存入 `__ntu_shower_rc`），附加至标记后，"读取标记"与
     * "获取退出码"成为同一操作。曾采用分两行输出的实现，真机上被 `head -c` 截断：该命令
     * 输出不含结尾换行，标记与内容拼接，退出码行随之错位，无法判断成功与否。
     */
    internal fun wrap(command: String, marker: String, pidFile: String): String =
        "( $command ) < /dev/null & __ntu_shower_pid=\$!; echo \$__ntu_shower_pid > $pidFile; " +
            "wait \$__ntu_shower_pid; __ntu_shower_rc=\$?; rm -f $pidFile; echo $marker\$__ntu_shower_rc\n"

    /**
     * 终止超时命令。
     *
     * 通过 [RootShell.execDetached] 执行：此时本通道已不可信，只能使用不经过该通道的独立进程。
     *
     * 依据为**本次命令专用**的 pid 文件，无法读取时不执行任何操作；命令尚未执行到写入 pid
     * 的步骤时，终止上一条命令残留的 pid 会产生更严重的后果。
     */
    private fun terminateRunningCommand(pidFile: String) {
        RootShell.execDetached("kill -9 \$(cat $pidFile 2>/dev/null) 2>/dev/null; rm -f $pidFile")
    }

    /** 销毁本通道的进程。下次 exec 会重新拉起。 */
    @Synchronized
    fun destroy() {
        resetShell()
    }

    private fun resetShell() {
        try {
            process?.destroy()
        } catch (_: Exception) {
            // 进程可能已退出
        }
        process = null
        stdin = null
        stdout = null
    }

    companion object {
        /**
         * 单条常驻命令的默认等待上限；长命令由调用方显式放宽，或改走脱手执行。
         *
         * 必须是 public：默认参数在**调用方**求值，引用私有成员编译不过。
         */
        const val DEFAULT_TIMEOUT_MS = 20_000L

        /**
         * 拉起常驻进程的上限。
         *
         * `su` 正常启动不到一秒，给到 10 秒是留给设备过载的余量——真机上 loadavg 长期在 7~8
         * 之间（八核），而该应用的每次界面识别还需额外增加数十毫秒。
         */
        private const val SHELL_START_TIMEOUT_MS = 10_000L

        private const val TAG = "ShellChannel"
    }
}
