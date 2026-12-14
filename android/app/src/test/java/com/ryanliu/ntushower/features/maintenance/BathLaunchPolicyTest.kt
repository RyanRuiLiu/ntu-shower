package com.ryanliu.ntushower.features.maintenance

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** 浴室 App 启动入口选择：冷启动与名单待生效必须走完整通路。 */
class BathLaunchPolicyTest {

    @Test
    fun `a dead process uses the full launcher even without a freelist update`() {
        assertTrue(BathLaunchPolicy.useFullLaunch(processAlive = false, fullLaunchPending = false))
    }

    @Test
    fun `a freelist update uses the full launcher while the process is alive`() {
        assertTrue(BathLaunchPolicy.useFullLaunch(processAlive = true, fullLaunchPending = true))
    }

    @Test
    fun `a live process without pending work uses the fast main activity`() {
        assertFalse(BathLaunchPolicy.useFullLaunch(processAlive = true, fullLaunchPending = false))
    }

    @Test
    fun `ps output with the package as the main process command line is alive`() {
        val output = """
            USER PID PPID VSIZE RSS WCHAN PC NAME
            u0_a53 1201 318 602132 48216 00000000 00000000 S com.datalook.bath
        """.trimIndent()

        assertTrue(BathLaunchPolicy.isMainProcessRunning(output, PACKAGE))
    }

    @Test
    fun `a grep command containing the package is not the bath app process`() {
        val output = """
            root 1440 1432 4684 892 00000000 00000000 S grep com.datalook.bath
        """.trimIndent()

        assertFalse(BathLaunchPolicy.isMainProcessRunning(output, PACKAGE))
    }

    @Test
    fun `a bath app subprocess does not count as the main process`() {
        val output = """
            u0_a53 1502 318 590000 30120 00000000 00000000 S com.datalook.bath:push
        """.trimIndent()

        assertFalse(BathLaunchPolicy.isMainProcessRunning(output, PACKAGE))
    }

    @Test
    fun `empty ps output means the main process is absent`() {
        assertFalse(BathLaunchPolicy.isMainProcessRunning("", PACKAGE))
    }

    private companion object {
        const val PACKAGE = "com.datalook.bath"
    }
}
