package com.ryanliu.ntushower.features.maintenance

import android.content.Context
import android.util.Log
import com.ryanliu.ntushower.BuildConfig
import com.ryanliu.ntushower.core.a11y.A11yRuntime
import com.ryanliu.ntushower.core.clock.Clock
import com.ryanliu.ntushower.core.config.AppConfig
import com.ryanliu.ntushower.core.identity.DeviceIdentity
import com.ryanliu.ntushower.core.logging.DeviceLog
import com.ryanliu.ntushower.core.net.HttpClientFactory
import com.ryanliu.ntushower.core.shell.RootShell
import com.ryanliu.ntushower.transport.OtaContract
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONObject
import java.io.File
import java.io.InputStream
import java.net.URLEncoder
import java.security.MessageDigest

/**
 * OTA 自更新：
 * 1. 轮询 /ota/manifest 对比 version_code（同一版本失败退避，不压秒级循环）；
 * 2. 下载新 APK 到 /sdcard/ntu-shower/ 并做 sha256 与长度校验；
 * 3. 先停进程再 root `pm install -r` 静默安装（进程存活时替换会被 ROM 静默丢弃）；
 *    原始输出落盘，以整行 `Success` 判定安装成败；无论成败都尝试恢复服务；
 * 4. 安装生效由重启后的 `link.hello` 确认。"新版本是否实际运行"的唯一确认是
 *    `version_code`（服务端据此标记 `ota_release_install`）；真未生效时发布保持
 *    待装，按调用侧退避重装收敛。无障碍重绑由 A11yGuard 看门狗负责。
 */
// TooManyFunctions：检查、退避、尝试计数、下载、脱手安装是同一条生命周期的五件事，
// 拆开只会让"一次 OTA 到底经过几步"更难一屏读完
@Suppress("TooManyFunctions")
class OtaUpdater(
    private val onProgress: (version: String, stage: String, detail: String, outcome: String) -> Unit,
    private val workDir: File = File(AppConfig.WORK_DIR),
    private val launchDetached: (String) -> Boolean = RootShell::execDetached,
    private val manifestSource: (() -> JSONObject?)? = null,
    private val downloadApk: ((String, File, Long) -> Unit)? = null,
    private val identity: () -> String,
    clientFactory: () -> OkHttpClient,
) {
    constructor(
        context: Context,
        onProgress: (version: String, stage: String, detail: String, outcome: String) -> Unit,
    ) : this(
        onProgress = onProgress,
        identity = { DeviceIdentity.deviceId(context.applicationContext) },
        clientFactory = { HttpClientFactory.create(context.applicationContext, readTimeoutSeconds = 60) },
    )

    private val installState = OtaInstallState(workDir)
    private val outcomeStore = OtaInstallOutcomeStore(workDir)

    /** APK 下载读超时 60 秒。客户端推迟到第一次检查再建：构造发生在主线程，不该读密钥库。 */
    private val client: OkHttpClient by lazy(clientFactory)

    /** OTA 的步骤落设备统一日志（device.log）：安装是脱手的，事后只有这里能查。 */
    private val deviceLog = DeviceLog(workDir)

    /**
     * 轮询/推送共用的检查入口。
     * force 发布无视版本号（调试期反复推送同一版本）；
     * 自动化执行期间不启动，避免打断分配/结算（推送方会重试或下轮轮询覆盖）；
     * 同一版本刚尝试过安装则按 [RETRY_BACKOFF_MS] 退避——安装结果只由脱手脚本
     * 落盘，靠"隔一段时间再试"收敛，避免把下载、安装、重启的循环压到秒级。
     *
     * 退避状态在**磁盘上**（`attemptLock` 的 mtime），不在内存：安装脚本会终止本
     * 进程，内存里的记忆随之清零——2026-10-07 4F 实测，安装失败 + 进程重启的循环
     * 把重试压到了每 20 秒一次。跨重启的退避才能真收敛。
     */
    fun checkAndInstall(): Boolean {
        if (A11yRuntime.automationInProgress) {
            Log.i(TAG, "automation in progress, ota deferred")
            return false
        }
        var version = ""
        return try {
            val manifest = manifestSource?.invoke() ?: fetchManifest() ?: return false
            version = manifest.optString("version")
            if (manifest.optBoolean("up_to_date", true)) return false
            val code = manifest.optInt("version_code", 0)
            val force = manifest.optBoolean("force", false)
            val newer = code > BuildConfig.VERSION_CODE
            if (!force && !newer) return false
            installState.resetForEpoch(code, manifest.optLong("rearm_epoch", 0L))
            val lock = installState.attemptLock(code)
            if (lock.exists() && System.currentTimeMillis() - lock.lastModified() < RETRY_BACKOFF_MS) {
                Log.i(TAG, "same version attempted recently, backing off")
                return false
            }
            // 尝试数到上限就停并留 ERROR（device.log 会送上服务端设备页）——"安装成功
            // 而版本未变"会让 manifest 永远视为有新版，没有这个上限就是无限重装循环
            // （2026-10-24 全线实测：发布字节声明 0.4.39 却登记为 0.4.40，六台设备
            // pm Success 而版本不动）。上限后的处置是**等待人工**，不自动清零
            val attempts = installState.attemptCount(code)
            if (attempts >= MAX_INSTALL_ATTEMPTS) {
                deviceLog.error(
                    "ota.attempts-exhausted",
                    "version=$code attempts=$attempts 已达上限，停止重试等待人工处理；" +
                        "查 ota-install.log 与服务端发布记录",
                )
                return false
            }
            installState.cleanupAttemptFiles(code)
            // 锁先持久化再执行后续操作：安装脚本终止本进程后，下一次启动读取到它才能确认"已尝试过"。
            // 锁写成功后才计为一次尝试，避免准备阶段的磁盘失败消耗安装上限。
            lock.writeText(versionStamp(manifest) + "\n")
            installState.writeAttemptCount(code, attempts + 1)
            applyUpdate(manifest)
            true
        } catch (e: Exception) {
            Log.e(TAG, "ota check failed: ${e.message}")
            deviceLog.error("ota.check-failed", e.message ?: "")
            onProgress(version, "failed", e.message ?: "", "")
            false
        }
    }

    private fun versionStamp(manifest: JSONObject): String =
        "${manifest.optString("version")} at ${Clock.wallClockRfc3339()}"

    private fun fetchManifest(): JSONObject? {
        val url = "https://${BuildConfig.SERVER_DOMAIN}/ota/manifest" +
            "?device_id=${URLEncoder.encode(deviceId(), "UTF-8")}" +
            "&version_code=${BuildConfig.VERSION_CODE}"
        val request = Request.Builder().url(url).build()
        client.newCall(request).execute().use { response ->
            if (!response.isSuccessful) {
                Log.w(TAG, "manifest http ${response.code()}")
                return null
            }
            val body = response.body() ?: return null
            return JSONObject(body.string())
        }
    }

    private fun applyUpdate(manifest: JSONObject) {
        val version = manifest.getString("version")
        val manifestPath = manifest.getString("url")
        val expectedPath = "/api/v1/ota/releases/$version/download"
        // 版本号参与文件名与下载路径构造；下载地址只接受服务端在同一版本下生成的固定路径。
        // 设备这一侧同时校验两者，不接受绝对 URL、userinfo、上级路径或版本格式漂移。
        if (!Regex(OtaContract.VERSION_PATTERN).matches(version) || manifestPath != expectedPath) {
            throw IllegalStateException("unexpected manifest: version=$version url=$manifestPath")
        }
        val url = "https://${BuildConfig.SERVER_DOMAIN}$expectedPath"
        val expectedSha256 = manifest.getString("sha256")
        val expectedSize = manifest.getLong("size")

        onProgress(version, "downloading", "", "")
        workDir.apply { mkdirs() }
        val target = File(workDir, "update-$version.apk")
        if (downloadApk != null) {
            downloadApk.invoke(url, target, expectedSize)
        } else {
            download(url, target, expectedSize)
        }

        onProgress(version, "verifying", "", "")
        val actualSha256 = sha256Of(target)
        if (!actualSha256.equals(expectedSha256, ignoreCase = true)) {
            target.delete()
            throw IllegalStateException("sha256 mismatch: $actualSha256")
        }

        onProgress(version, "installing", "", "")
        installDetached(target, version, manifest.getInt("version_code"))
    }

    /**
     * 脱手安装：杀进程 → 安装 → 拉起服务，日志只落命令的原始输出。
     *
     * 不能使用常驻通道，也不能使用一次性进程：`pm install -r` 会为了替换 APK 终止本
     * 进程，而该进程是本进程的子进程，会随之终止——脚本执行中断，结果也
     * 永远无法读回。独立进程会成为孤儿并被 init 收养，负责执行脚本至结束。
     *
     * **pm install 必须在进程确认死亡之后执行**：本 ROM 在应用进程存活时替换 APK，
     * `pm install` 返回 Success 但替换未生效——旧版本继续运行（2026-10-02 首次实测；
     * 2026-10-07 4F 再次确认，force-stop 之后进程也可能仍在运行，当天 0.4.32 的安装全部
     * 空转、设备陷入每 20 秒一轮的安装循环）。所以这里不用任何"停一下"的猜测：
     * agent 将**自身 PID** 写入脚本，先执行 `kill -9 <自身 PID>`，再执行
     * `am force-stop`——SIGKILL 即时生效，pm 运行时进程必然已终止。脚本自身的
     * PID 与 agent 不同，不会被这条 kill 终止；不使用 ps/awk 过滤进程。
     *
     * ## 安装结论只有一个来源：`pm install` 的原始输出
     *
     * 脚本不做二次验证（此前的 dumpsys 读 versionName 三轮重试已删）。真机实测
     * （2026-10-02，0.4.16 安装）：`pm` 已明确 Success，而 2/4/6 秒三轮读
     * `versionName` 全空、包实际已生效——本 ROM 强停换包走的路径重，安装提交后
     * `dumpsys package` 的落定窗口没有上界，轮询验证是在猜时机，只会产出假阴性
     * （那次它把成功的安装写成了 OTA_NOT_APPLIED，污染唯一的调查证据）。
     * "新版本是否实际运行"由此仅有唯一权威确认：重启后 `link.hello` 自报
     * `version_code`，服务端标记安装（`ota_release_install`）——它发生在全链路
     * 终点，不存在时机问题；真未生效时发布保持待装，按调用侧退避重装收敛。
     *
     * 末尾删除 APK 与临时输出，保留尝试锁：安装"成功而版本未变"时仍需跨重启
     * 退避并计入尝试数。pm 失败仍执行一次服务拉起，原始输出与 `OTA_INSTALL_FAILED`
     * 留在 `ota-install.log`；pm 与 am 的结论同时写入尝试锁，供重启后的进程补报。
     */
    private fun installDetached(apk: File, version: String, versionCode: Int) {
        val log = File(workDir, AppConfig.OTA_INSTALL_LOG_NAME).absolutePath
        val output = File(workDir, "pm-install-output.tmp").absolutePath
        val serviceOutput = File(workDir, "am-start-output.tmp").absolutePath
        val statePath = installState.attemptLock(versionCode).absolutePath
        val pkg = BuildConfig.APPLICATION_ID
        val myPid = android.os.Process.myPid()
        // 此处仅记录"已发起"，不将 root 进程创建成功视为安装成功。
        deviceLog.lifecycle("ota.install-started", "version=$version")
        val script = OtaInstallState.installScript(
            log,
            output,
            serviceOutput,
            statePath,
            apk.absolutePath,
            pkg,
            myPid,
        )
        if (!launchDetached(script)) {
            throw IllegalStateException("failed to launch detached install script")
        }
    }

    /** 服务重启或回连后补报上一轮安装结论；只处理已完成且尚未上报的锁。 */
    fun reportPendingOutcomes(canSendProgress: Boolean) {
        for (code in outcomeStore.pendingAttemptCodes()) {
            val outcome = outcomeStore.completedOutcome(code, BuildConfig.VERSION_CODE) ?: continue
            val pmResult = outcomeStore.lockValue(code, "pm_result")
            val serviceResult = outcomeStore.lockValue(code, "service_result")
            val detail = "pm_result=$pmResult service_result=$serviceResult " +
                "target_version_code=$code running_version_code=${BuildConfig.VERSION_CODE}"
            if (!outcomeStore.outcomeLogged(code)) {
                when (outcome) {
                    OtaInstallOutcome.NEW_VERSION_RUNNING -> deviceLog.lifecycle("ota.install-confirmed", detail)

                    OtaInstallOutcome.OLD_VERSION_RESTORED ->
                        deviceLog.warn("ota.install-failed-old-version-restored", detail)

                    OtaInstallOutcome.SERVICE_START_FAILED -> deviceLog.error("ota.service-start-failed", detail)
                }
                outcomeStore.markOutcomeLogged(code)
            }
            if (canSendProgress) {
                onProgress("", outcome.stage, detail, outcome.wireValue)
                outcomeStore.markOutcomeReported(code)
            }
        }
    }

    /**
     * 下载 APK，字节数由 `expectedSize` 严格限制。
     *
     * 无上限地 `copyTo` 会把"服务端给了个巨大的东西"直接变成"设备磁盘写满"，那时 OTA 与门
     * 状态发件箱一起失效，而现场没有任何人能看到原因。按服务端报的大小收，多一个字节就中止
     * ——那说明这条链路上来的不是那个包。
     *
     * sha256 校验的是"内容对不对"，在下载之后；这里管的是"别先把盘写满"。
     */
    private fun download(url: String, target: File, expectedSize: Long) {
        try {
            val request = Request.Builder().url(url).build()
            client.newCall(request).execute().use { response ->
                // HTTP 非成功与响应体为空归为同一条失败：设备端对两者的处置相同（这一轮放弃、
                // 下轮重来），而状态码留在消息里够定位用
                val body = response.body()
                if (!response.isSuccessful || body == null) {
                    throw IllegalStateException("download failed: http ${response.code()}")
                }
                copyExactly(body.byteStream(), target, expectedSize)
            }
        } catch (e: Exception) {
            // 不完整的文件没有任何用途，却已实际占用存储空间：下次重试本就需要重新下载，保留它只是积累无效文件
            target.delete()
            throw e
        }
    }

    /**
     * 读取输入流至末尾并写入文件，长度须与声明一致。
     *
     * 超了就中止：多出来的字节说明链路上来的不是那个包。少了也报错。返回时文件长度一定
     * 等于 `expectedSize`。
     */
    private fun copyExactly(input: InputStream, target: File, expectedSize: Long) {
        var written = 0L
        target.outputStream().use { out ->
            val buf = ByteArray(64 * 1024)
            var n: Int
            while (input.read(buf).also { n = it } >= 0) {
                written += n
                if (written > expectedSize) throw IllegalStateException("download longer than declared")
                out.write(buf, 0, n)
            }
        }
        if (written != expectedSize) {
            throw IllegalStateException("download truncated: $written != $expectedSize")
        }
    }

    private fun sha256Of(file: File): String {
        val digest = MessageDigest.getInstance("SHA-256")
        file.inputStream().use { input ->
            val buf = ByteArray(64 * 1024)
            var n: Int
            while (input.read(buf).also { n = it } >= 0) {
                digest.update(buf, 0, n)
            }
        }
        return digest.digest().joinToString("") { "%02x".format(it) }
    }

    private fun deviceId(): String = identity()

    companion object {
        private const val TAG = "OtaUpdater"

        /** 同一版本安装尝试的退避窗口：窗口内不重复下载与安装。 */
        private const val RETRY_BACKOFF_MS = 5 * 60_000L

        /** 同一版本的安装尝试上限：达到上限后停止并记录，等待人工处理，防止"Success 而版本未变"无限循环。 */
        private const val MAX_INSTALL_ATTEMPTS = 3
    }
}

internal enum class OtaInstallOutcome(val wireValue: String, val stage: String) {
    NEW_VERSION_RUNNING("new_version_running", "done"),
    OLD_VERSION_RESTORED("old_version_restored", "failed"),
    SERVICE_START_FAILED("service_start_failed", "failed"),
}

/** 同一 version_code 的本地尝试状态与重推世代；文件格式只由 OTA 检查流程消费。 */
internal class OtaInstallState(private val workDir: File) {

    fun attemptLock(code: Int): File = File(workDir, "ota-attempt-$code.lock")

    fun attemptCountFile(code: Int): File = File(workDir, "ota-attempts-$code")

    fun epochFile(code: Int): File = File(workDir, "ota-rearm-epoch-$code")

    fun attemptCount(code: Int): Int {
        val file = attemptCountFile(code).takeIf { it.exists() } ?: return 0
        return file.readText().trim().toIntOrNull() ?: 0
    }

    fun writeAttemptCount(code: Int, count: Int) {
        attemptCountFile(code).writeText(count.toString())
    }

    fun readEpoch(code: Int): Long {
        val file = epochFile(code).takeIf { it.isFile } ?: return 0L
        return file.readText().trim().toLongOrNull() ?: 0L
    }

    /** 只有服务端世代严格增大时才清除该版本的计数与退避锁。 */
    fun resetForEpoch(code: Int, serverEpoch: Long) {
        val localEpoch = readEpoch(code)
        if (serverEpoch <= localEpoch) return
        val count = attemptCountFile(code)
        val lock = attemptLock(code)
        if (count.exists() && !count.delete()) throw IllegalStateException("cannot delete ${count.name}")
        if (lock.exists() && !lock.delete()) throw IllegalStateException("cannot delete ${lock.name}")
        writeEpoch(code, serverEpoch)
    }

    fun writeEpoch(code: Int, epoch: Long) {
        epochFile(code).writeText(epoch.toString())
    }

    /** 切换新版本时清除其他版本的锁、计数与世代；保留当前版本相关文件。 */
    fun cleanupAttemptFiles(currentCode: Int) {
        val prefixes = listOf("ota-attempt-", "ota-attempts-", "ota-rearm-epoch-")
        val keep = setOf(
            "ota-attempt-$currentCode.lock",
            "ota-attempts-$currentCode",
            "ota-rearm-epoch-$currentCode",
        )
        workDir.listFiles { file ->
            file.isFile && prefixes.any { file.name.startsWith(it) } && file.name !in keep
        }?.forEach { it.delete() }
    }

    companion object {
        /**
         * `pm` 在 Android 4.4 上即使安装失败也不保证非零退出码，因此必须判定其输出。
         * 无论安装成败都尝试一次恢复服务；启动命令本身不重试。结论追加到尝试锁，
         * 由重启后的 AgentService 读取并上报。
         */
        fun installScript(
            logPath: String,
            outputPath: String,
            serviceOutputPath: String,
            statePath: String,
            apkPath: String,
            packageName: String,
            pid: Int,
        ): String = "echo OTA_START > $logPath; " +
            "kill -9 $pid >> $logPath 2>&1; " +
            "am force-stop $packageName >> $logPath 2>&1; " +
            "pm install -r $apkPath > $outputPath 2>&1; " +
            "cat $outputPath >> $logPath; " +
            "if grep -qx 'Success' $outputPath; then " +
            "echo pm_result=success >> $statePath; " +
            "else echo pm_result=failed >> $statePath; echo OTA_INSTALL_FAILED >> $logPath; fi; " +
            "am startservice -n $packageName/com.ryanliu.ntushower.service.AgentService " +
            "> $serviceOutputPath 2>&1; serviceRc=${'$'}?; " +
            "cat $serviceOutputPath >> $logPath; " +
            "if [ ${'$'}serviceRc -eq 0 ] && ! grep -q '^Error:' $serviceOutputPath; then " +
            "echo service_result=started >> $statePath; " +
            "else echo service_result=failed >> $statePath; fi; " +
            "echo install_complete=1 >> $statePath; " +
            "echo OTA_END >> $logPath; rm -f $apkPath $outputPath $serviceOutputPath"
    }
}

/** 读取并标记脱手脚本写入尝试锁的一次性安装结论。 */
internal class OtaInstallOutcomeStore(private val workDir: File) {

    private fun lockFile(code: Int) = File(workDir, "ota-attempt-$code.lock")

    private fun values(code: Int): Map<String, String> = lockFile(code).takeIf { it.isFile }?.readLines()
        ?.mapNotNull { line ->
            val separator = line.indexOf('=')
            if (separator <= 0) null else line.substring(0, separator) to line.substring(separator + 1)
        }
        ?.toMap().orEmpty()

    fun lockValue(code: Int, key: String): String = values(code)[key].orEmpty()

    /** 脚本已完成且尚未通过进度信道上报时返回结论。 */
    fun completedOutcome(code: Int, runningVersionCode: Int): OtaInstallOutcome? {
        val values = values(code)
        if (values["install_complete"] != "1" || values["outcome_reported"] == "1") return null
        if (values["pm_result"] == "success" && runningVersionCode == code) {
            return OtaInstallOutcome.NEW_VERSION_RUNNING
        }
        return if (values["service_result"] == "failed") {
            OtaInstallOutcome.SERVICE_START_FAILED
        } else {
            OtaInstallOutcome.OLD_VERSION_RESTORED
        }
    }

    fun outcomeLogged(code: Int): Boolean = lockValue(code, "outcome_logged") == "1"

    fun markOutcomeLogged(code: Int) {
        lockFile(code).appendText("outcome_logged=1\n")
    }

    fun markOutcomeReported(code: Int) {
        lockFile(code).appendText("outcome_reported=1\n")
    }

    fun pendingAttemptCodes(): List<Int> = workDir.listFiles { file ->
        file.isFile && file.name.startsWith("ota-attempt-") && file.name.endsWith(".lock")
    }?.mapNotNull { file ->
        file.name.removePrefix("ota-attempt-").removeSuffix(".lock").toIntOrNull()
    }.orEmpty()
}
