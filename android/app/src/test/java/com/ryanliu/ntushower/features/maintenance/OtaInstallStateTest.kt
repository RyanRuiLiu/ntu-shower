package com.ryanliu.ntushower.features.maintenance

import com.ryanliu.ntushower.BuildConfig
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File

class OtaInstallStateTest {

    @get:Rule
    val folder = TemporaryFolder()

    private fun lockText(vararg lines: String): String = buildString { lines.forEach(::appendLine) }

    @Test
    fun `reset clears only the requested version count lock and epoch marker`() {
        val state = OtaInstallState(folder.root)
        state.writeAttemptCount(7, 3)
        state.attemptLock(7).writeText("attempt")
        state.writeAttemptCount(8, 2)
        state.attemptLock(8).writeText("other")
        state.writeEpoch(7, 4)

        state.resetForEpoch(7, 5)

        assertFalse(state.attemptCountFile(7).exists())
        assertFalse(state.attemptLock(7).exists())
        assertEquals(5, state.readEpoch(7))
        assertEquals(2, state.attemptCount(8))
        assertEquals("other", state.attemptLock(8).readText())
    }

    @Test
    fun `equal or older epoch does not reset attempts`() {
        val state = OtaInstallState(folder.root)
        state.writeAttemptCount(7, 3)
        state.writeEpoch(7, 4)

        state.resetForEpoch(7, 4)
        state.resetForEpoch(7, 3)

        assertEquals(3, state.attemptCount(7))
        assertEquals(4, state.readEpoch(7))
    }

    @Test
    fun `missing or malformed state reads as zero`() {
        val state = OtaInstallState(folder.root)
        assertEquals(0, state.attemptCount(7))
        assertEquals(0, state.readEpoch(7))

        state.attemptCountFile(7).writeText("not-a-number")
        state.epochFile(7).writeText("not-a-number")

        assertEquals(0, state.attemptCount(7))
        assertEquals(0, state.readEpoch(7))
    }

    @Test
    fun `reset tolerates absent count and lock but rejects undeletable lock`() {
        val state = OtaInstallState(folder.root)
        state.resetForEpoch(7, 1)
        assertEquals(1, state.readEpoch(7))

        state.writeEpoch(7, 1)
        state.attemptLock(7).mkdirs()
        File(state.attemptLock(7), "unexpected-child").writeText("keep")
        val failed = runCatching { state.resetForEpoch(7, 2) }
        assertTrue(failed.isFailure)
        assertEquals(1, state.readEpoch(7))
    }

    @Test
    fun `cleanup removes only other versions attempt files`() {
        val state = OtaInstallState(folder.root)
        state.writeAttemptCount(7, 1)
        state.attemptLock(7).writeText("7")
        state.writeEpoch(7, 1)
        state.writeAttemptCount(8, 2)
        state.attemptLock(8).writeText("8")
        state.writeEpoch(8, 2)
        File(folder.root, "unrelated.log").writeText("keep")

        state.cleanupAttemptFiles(8)

        assertFalse(state.attemptCountFile(7).exists())
        assertFalse(state.attemptLock(7).exists())
        assertFalse(state.epochFile(7).exists())
        assertTrue(state.attemptCountFile(8).exists())
        assertTrue(state.attemptLock(8).exists())
        assertTrue(state.epochFile(8).exists())
        assertTrue(File(folder.root, "unrelated.log").exists())
    }

    @Test
    fun `reset failure does not advance processed epoch`() {
        val state = OtaInstallState(folder.root)
        state.attemptCountFile(7).mkdirs()
        File(state.attemptCountFile(7), "unexpected-child").writeText("keep")
        state.writeEpoch(7, 1)

        val failed = runCatching { state.resetForEpoch(7, 2) }

        assertTrue(failed.isFailure)
        assertEquals(1, state.readEpoch(7))
    }

    @Test
    fun `detached launch failure returns false and reports failed progress`() {
        val apkBytes = "apk".toByteArray()
        val digest = java.security.MessageDigest.getInstance("SHA-256").digest(apkBytes)
        val sha256 = digest.joinToString("") { "%02x".format(it) }
        val progress = mutableListOf<String>()
        val updater = OtaUpdater(
            onProgress = { _, stage, _, _ -> progress.add(stage) },
            workDir = folder.root,
            launchDetached = { false },
            manifestSource = {
                JSONObject()
                    .put("up_to_date", false)
                    .put("version", "1.2.3")
                    .put("version_code", BuildConfig.VERSION_CODE)
                    .put("force", true)
                    .put("url", "/api/v1/ota/releases/1.2.3/download")
                    .put("sha256", sha256)
                    .put("size", apkBytes.size)
                    .put("rearm_epoch", 0)
            },
            downloadApk = { _, target, _ -> target.writeBytes(apkBytes) },
            identity = { "dev-test" },
            clientFactory = { throw AssertionError("HTTP client must not be initialized") },
        )

        val started = updater.checkAndInstall()

        assertFalse(started)
        assertEquals("failed", progress.last())
        val state = OtaInstallState(folder.root)
        assertEquals(1, state.attemptCount(BuildConfig.VERSION_CODE))
        assertTrue("脚本追加的第一个键必须独立成行", state.attemptLock(BuildConfig.VERSION_CODE).readText().endsWith("\n"))
    }

    @Test
    fun `completed installation classifies new version takeover old recovery and service failure`() {
        val state = OtaInstallState(folder.root)
        val outcomes = OtaInstallOutcomeStore(folder.root)
        val lock = state.attemptLock(140)
        lock.writeText(lockText("version=1.2.4", "pm_result=failed", "service_result=started", "install_complete=1"))

        val recovery = outcomes.completedOutcome(140, runningVersionCode = 139)
        assertEquals(OtaInstallOutcome.OLD_VERSION_RESTORED, recovery)
        assertEquals(OtaInstallOutcome.OLD_VERSION_RESTORED, outcomes.completedOutcome(140, 140))

        lock.writeText(lockText("version=1.2.4", "pm_result=success", "service_result=started", "install_complete=1"))
        val takeover = outcomes.completedOutcome(140, runningVersionCode = 140)
        assertEquals(OtaInstallOutcome.NEW_VERSION_RUNNING, takeover)

        lock.writeText(lockText("version=1.2.4", "pm_result=failed", "service_result=failed", "install_complete=1"))
        val failed = outcomes.completedOutcome(140, runningVersionCode = 139)
        assertEquals(OtaInstallOutcome.SERVICE_START_FAILED, failed)
    }

    @Test
    fun `incomplete or already reported lock has no outcome`() {
        val state = OtaInstallState(folder.root)
        val outcomes = OtaInstallOutcomeStore(folder.root)
        val lock = state.attemptLock(140)
        lock.writeText("pm_result=failed\nservice_result=failed\n")
        assertEquals(null, outcomes.completedOutcome(140, runningVersionCode = 139))

        lock.appendText("install_complete=1\noutcome_reported=1\n")
        assertEquals(null, outcomes.completedOutcome(140, runningVersionCode = 139))
    }

    @Test
    fun `reported outcome is marked without deleting backoff lock`() {
        val state = OtaInstallState(folder.root)
        val outcomes = OtaInstallOutcomeStore(folder.root)
        val lock = state.attemptLock(140)
        lock.writeText(lockText("pm_result=failed", "service_result=started", "install_complete=1"))

        outcomes.markOutcomeReported(140)

        assertTrue(lock.readText().contains("outcome_reported=1"))
        assertTrue(lock.exists())
    }

    @Test
    fun `pending outcome stays unsent until progress channel is ready`() {
        val reportedOutcomes = mutableListOf<String>()
        val outcomeStore = OtaInstallOutcomeStore(folder.root)
        val updater = OtaUpdater(
            onProgress = { _, _, _, outcome -> reportedOutcomes.add(outcome) },
            workDir = folder.root,
            identity = { "dev-test" },
            clientFactory = { throw AssertionError("HTTP client must not be initialized") },
        )
        val state = OtaInstallState(folder.root)
        val targetCode = BuildConfig.VERSION_CODE + 1
        state.attemptLock(targetCode).writeText(
            lockText("pm_result=failed", "service_result=started", "install_complete=1"),
        )

        updater.reportPendingOutcomes(canSendProgress = false)
        assertTrue(reportedOutcomes.isEmpty())
        assertNotNull(outcomeStore.completedOutcome(targetCode, BuildConfig.VERSION_CODE))

        updater.reportPendingOutcomes(canSendProgress = true)
        assertEquals(listOf("old_version_restored"), reportedOutcomes)
        assertEquals(null, outcomeStore.completedOutcome(targetCode, BuildConfig.VERSION_CODE))
    }

    @Test
    fun `failed service start is reported as failed outcome`() {
        val reports = mutableListOf<Pair<String, String>>()
        val updater = OtaUpdater(
            onProgress = { _, stage, _, outcome -> reports.add(stage to outcome) },
            workDir = folder.root,
            identity = { "dev-test" },
            clientFactory = { throw AssertionError("HTTP client must not be initialized") },
        )
        val targetCode = BuildConfig.VERSION_CODE + 1
        OtaInstallState(folder.root).attemptLock(targetCode).writeText(
            lockText("pm_result=failed", "service_result=failed", "install_complete=1"),
        )

        updater.reportPendingOutcomes(canSendProgress = true)

        assertEquals(listOf("failed" to "service_start_failed"), reports)
    }

    @Test
    fun `install script always starts service and records pm and recovery results`() {
        val script = OtaInstallState.installScript(
            logPath = "/sdcard/ntu-shower/ota-install.log",
            outputPath = "/sdcard/ntu-shower/pm-output.tmp",
            serviceOutputPath = "/sdcard/ntu-shower/am-output.tmp",
            statePath = "/sdcard/ntu-shower/ota-attempt-139.lock",
            apkPath = "/sdcard/ntu-shower/update-1.2.3.apk",
            packageName = "com.example",
            pid = 123,
        )

        assertTrue(script.contains("pm install -r /sdcard/ntu-shower/update-1.2.3.apk"))
        assertTrue(script.contains("grep -qx 'Success' /sdcard/ntu-shower/pm-output.tmp"))
        assertTrue(script.contains("echo pm_result=success >> /sdcard/ntu-shower/ota-attempt-139.lock"))
        assertTrue(script.contains("echo pm_result=failed >> /sdcard/ntu-shower/ota-attempt-139.lock"))
        assertTrue(script.indexOf("kill -9 123") < script.indexOf("am force-stop com.example"))
        assertTrue(script.indexOf("am force-stop com.example") < script.indexOf("pm install -r"))

        val start = script.indexOf("am startservice")
        assertTrue(start >= 0)
        assertTrue(script.indexOf("pm_result=failed") < start)
        assertTrue(
            script.contains(
                "am startservice -n com.example/com.ryanliu.ntushower.service.AgentService " +
                    "> /sdcard/ntu-shower/am-output.tmp 2>&1",
            ),
        )
        assertTrue(script.contains("serviceRc=$?"))
        assertTrue(script.contains("! grep -q '^Error:' /sdcard/ntu-shower/am-output.tmp"))
        assertTrue(script.contains("service_result=started >> /sdcard/ntu-shower/ota-attempt-139.lock"))
        assertTrue(script.contains("service_result=failed >> /sdcard/ntu-shower/ota-attempt-139.lock"))
        assertTrue(script.contains("echo install_complete=1 >> /sdcard/ntu-shower/ota-attempt-139.lock"))
        assertTrue(script.contains("OTA_END"))
    }
}
