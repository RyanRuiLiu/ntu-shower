package com.ryanliu.ntushower.features.maintenance

import com.ryanliu.ntushower.BuildConfig
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File

class OtaInstallStateTest {

    @get:Rule
    val folder = TemporaryFolder()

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
            onProgress = { _, stage, _ -> progress.add(stage) },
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
        assertEquals(1, OtaInstallState(folder.root).attemptCount(BuildConfig.VERSION_CODE))
    }

    @Test
    fun `install script gates service start on exact pm success output`() {
        val script = OtaInstallState.installScript(
            logPath = "/sdcard/ntu-shower/ota-install.log",
            outputPath = "/sdcard/ntu-shower/pm-output.tmp",
            apkPath = "/sdcard/ntu-shower/update-1.2.3.apk",
            packageName = "com.example",
            pid = 123,
        )

        assertTrue(script.contains("pm install -r /sdcard/ntu-shower/update-1.2.3.apk"))
        assertTrue(script.contains("grep -qx 'Success' /sdcard/ntu-shower/pm-output.tmp"))
        assertTrue(script.indexOf("kill -9 123") < script.indexOf("am force-stop com.example"))
        assertTrue(script.indexOf("am force-stop com.example") < script.indexOf("pm install -r"))
        assertTrue(script.contains("am startservice -n com.example/com.ryanliu.ntushower.service.AgentService"))
        assertTrue(script.indexOf("grep -qx 'Success'") < script.indexOf("am startservice"))
        assertTrue(script.contains("OTA_INSTALL_FAILED"))
        assertTrue(script.contains("OTA_END"))
    }
}
