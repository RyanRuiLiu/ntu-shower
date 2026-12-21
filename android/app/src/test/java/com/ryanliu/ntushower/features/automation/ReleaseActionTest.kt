package com.ryanliu.ntushower.features.automation

import com.ryanliu.ntushower.core.shell.ShellChannel
import com.ryanliu.ntushower.features.doors.DoorRaw
import com.ryanliu.ntushower.features.maintenance.BathAppFacts
import com.ryanliu.ntushower.transport.ReasonCodes
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

class ReleaseActionTest {

    private val facts = BathAppFacts("23:58", "10:55", 480, 20, 5, 5)
    private val now = 1_800_000_000_000L
    private val paused = DoorRaw(
        doorNo = 7,
        cardno = 0,
        certno = "C'1",
        accno = "A1",
        openTime = "20261221120000",
        inTime = "",
        closeTime = "20261221120500",
        bathTime = 60,
        status = 0,
    )
    private val waiting = paused.copy(closeTime = "", bathTime = 0)
    private val free = DoorRaw(7, 0, "", "", "", "", "", 0, 0)

    private fun command(
        state: String = "paused",
        cert: String = "C'1",
        acc: String = "A1",
        bath: Int = 60,
        status: Int = 0,
    ) = CommandScheduler.Command.Release(
        id = "release-1",
        doorNo = 7,
        expectedState = state,
        expectedCertNo = cert,
        expectedAccNo = acc,
        expectedBathTimeS = bath,
        expectedStatusRaw = status,
    )

    private fun targetAt(moment: Long): String =
        SimpleDateFormat("yyyyMMddHHmmss", Locale.US).format(Date(moment - 301_000))

    private fun sequence(vararg items: List<DoorRaw>?): () -> List<DoorRaw>? {
        var index = 0
        return {
            val current = items[minOf(index, items.lastIndex)]
            index += 1
            current
        }
    }

    private fun action(
        rows: () -> List<DoorRaw>?,
        clock: () -> Long = { now },
        exec: (String) -> ShellChannel.Result = { ShellChannel.Result("1\n", exitCode = 0) },
        readFacts: () -> BathAppFacts? = { facts },
        sleep: (Long) -> Unit = {},
    ) = ReleaseAction(
        readDoors = rows,
        readFacts = readFacts,
        execControl = exec,
        nowMs = clock,
        wallMs = { now },
        sleepMs = sleep,
    )

    @Test
    fun `default constructor wires production dependencies`() {
        assertNotNull(ReleaseAction())
    }

    @Test
    fun `paused row writes target close time and returns ok after row is free`() {
        val commands = mutableListOf<String>()
        val subject = action(
            rows = sequence(listOf(paused), listOf(free)),
            exec = {
                commands += it
                ShellChannel.Result("1\n", exitCode = 0)
            },
        )

        val result = subject.run(command(), now + 10_000)

        assertEquals(ReleaseResult.Ok(7), result)
        assertEquals(1, commands.size)
        val cut = targetAt(now)
        assertTrue(commands.single().contains("PRAGMA busy_timeout=2000"))
        assertTrue(commands.single().contains(cut))
        val sql = ReleaseAction.updateSql(command(), paused, cut)
        assertTrue(sql.contains("closeTime='$cut'"))
        assertTrue(sql.contains("certno='C''1'"))
        assertTrue(sql.contains("accno='A1'"))
    }

    @Test
    fun `target uses wall clock while deadline uses monotonic clock`() {
        val uptime = 5_000L
        val wall = 1_800_000_000_000L
        val commands = mutableListOf<String>()
        val subject = ReleaseAction(
            readDoors = sequence(listOf(paused), listOf(free)),
            readFacts = { facts },
            execControl = {
                commands += it
                ShellChannel.Result("1\n", exitCode = 0)
            },
            nowMs = { uptime },
            wallMs = { wall },
            sleepMs = {},
        )

        val result = subject.run(command(), uptime + 10_000)

        assertEquals(ReleaseResult.Ok(7), result)
        assertTrue(commands.single().contains(targetAt(wall)))
    }

    @Test
    fun `waiting rows clear and succeed with empty or valid existing close time`() {
        val emptyClock = action(rows = sequence(listOf(waiting), listOf(free)))
        val existingClock = action(
            rows = sequence(listOf(waiting.copy(closeTime = "20261221120500")), listOf(free)),
        )

        assertEquals(ReleaseResult.Ok(7), emptyClock.run(command(state = "waiting", bath = 0), now + 10_000))
        assertEquals(ReleaseResult.Ok(7), existingClock.run(command(state = "waiting", bath = 0), now + 10_000))
    }

    @Test
    fun `expired before write is rejected without touching database`() {
        var writes = 0
        val subject = action(
            rows = { listOf(paused) },
            exec = {
                writes += 1
                ShellChannel.Result("1\n", exitCode = 0)
            },
        )

        assertEquals(
            ReleaseResult.Rejected(ReasonCodes.COMMAND_DEADLINE_EXCEEDED, "命令已过期，未执行"),
            subject.run(command(), 0),
        )
        assertEquals(
            ReleaseResult.Rejected(ReasonCodes.COMMAND_DEADLINE_EXCEEDED, "命令已过期，未执行"),
            subject.run(command(), now),
        )
        assertEquals(0, writes)
    }

    @Test
    fun `timeout leaves closeTime intact and reports delayed effect`() {
        var current = now
        val commands = mutableListOf<String>()
        val subject = action(
            rows = { listOf(paused.copy(closeTime = targetAt(now))) },
            clock = { current },
            exec = {
                commands += it
                ShellChannel.Result("1\n", exitCode = 0)
            },
            sleep = { current += it },
        )

        val result = subject.run(command(), now + 500)

        assertTrue(result is ReleaseResult.Failed)
        val failed = result as ReleaseResult.Failed
        assertEquals(ReasonCodes.SESSION_RELEASE_TIMEOUT, failed.reasonCode)
        assertTrue(failed.message.contains("不恢复"))
        assertEquals(1, commands.count { it.contains("UPDATE t_doorlist") })
    }

    @Test
    fun `facts missing or invalid threshold prevents write`() {
        var writes = 0
        val recorder: (String) -> ShellChannel.Result = {
            writes += 1
            ShellChannel.Result("1\n", exitCode = 0)
        }
        val missing = action(rows = { listOf(paused) }, exec = recorder, readFacts = { null })
        val invalid = action(
            rows = { listOf(paused) },
            exec = recorder,
            readFacts = { facts.copy(maxBatchSpaceTimeMin = 0) },
        )

        assertEquals(
            ReasonCodes.SESSION_RELEASE_INVALID_STATE,
            (missing.run(command(), now + 10_000) as ReleaseResult.Failed).reasonCode,
        )
        assertEquals(
            ReasonCodes.SESSION_RELEASE_INVALID_STATE,
            (invalid.run(command(), now + 10_000) as ReleaseResult.Failed).reasonCode,
        )
        assertEquals(0, writes)
    }

    @Test
    fun `initial read failure or malformed rows fail without write`() {
        var writes = 0
        val unreadable = action(
            rows = { null },
            exec = {
                writes += 1
                ShellChannel.Result("1\n", exitCode = 0)
            },
        )
        val missing = action(rows = { emptyList() })
        val duplicate = action(rows = { listOf(paused, paused) })

        assertEquals(
            ReasonCodes.SESSION_RELEASE_WRITE_FAILED,
            (unreadable.run(command(), now + 10_000) as ReleaseResult.Failed).reasonCode,
        )
        assertEquals(
            ReasonCodes.SESSION_RELEASE_INVALID_STATE,
            (missing.run(command(), now + 10_000) as ReleaseResult.Failed).reasonCode,
        )
        assertEquals(
            ReasonCodes.SESSION_RELEASE_INVALID_STATE,
            (duplicate.run(command(), now + 10_000) as ReleaseResult.Failed).reasonCode,
        )
        assertEquals(0, writes)
    }

    @Test
    fun `invalid expected state or row fields are rejected`() {
        val subject = action(rows = { listOf(paused) })
        val repair = action(rows = { listOf(paused.copy(status = 1)) })
        val badOpen = action(rows = { listOf(paused.copy(openTime = "bad")) })
        val inTime = action(rows = { listOf(paused.copy(inTime = "20261221120005")) })
        val noOccupant = action(rows = { listOf(paused.copy(accno = "0")) })

        assertEquals(
            ReasonCodes.SESSION_RELEASE_INVALID_STATE,
            (subject.run(command(state = "bathing"), now + 10_000) as ReleaseResult.Failed).reasonCode,
        )
        assertEquals(
            ReasonCodes.SESSION_RELEASE_INVALID_STATE,
            (repair.run(command(status = 1), now + 10_000) as ReleaseResult.Failed).reasonCode,
        )
        assertEquals(
            ReasonCodes.SESSION_RELEASE_INVALID_STATE,
            (badOpen.run(command(), now + 10_000) as ReleaseResult.Failed).reasonCode,
        )
        assertEquals(
            ReasonCodes.SESSION_RELEASE_INVALID_STATE,
            (inTime.run(command(), now + 10_000) as ReleaseResult.Failed).reasonCode,
        )
        assertEquals(
            ReasonCodes.SESSION_RELEASE_INVALID_STATE,
            (noOccupant.run(command(acc = "0"), now + 10_000) as ReleaseResult.Failed).reasonCode,
        )
    }

    @Test
    fun `snapshot mismatch is rejected without writing`() {
        var writes = 0
        val subject = action(
            rows = { listOf(paused) },
            exec = {
                writes += 1
                ShellChannel.Result("1\n", exitCode = 0)
            },
        )

        val result = subject.run(command(cert = "OTHER"), now + 10_000)

        assertEquals(ReasonCodes.SESSION_RELEASE_STATE_CHANGED, (result as ReleaseResult.Failed).reasonCode)
        assertEquals(0, writes)
    }

    @Test
    fun `paused and waiting inconsistent fields are rejected`() {
        val badPaused = action(rows = { listOf(paused.copy(closeTime = "")) })
        val badPausedDate = action(rows = { listOf(paused.copy(closeTime = "20261399999999")) })
        val badWaiting = action(rows = { listOf(waiting.copy(bathTime = 10)) })
        val badWaitingDate = action(rows = { listOf(waiting.copy(closeTime = "bad")) })

        assertEquals(
            ReasonCodes.SESSION_RELEASE_INVALID_STATE,
            (badPaused.run(command(), now + 10_000) as ReleaseResult.Failed).reasonCode,
        )
        assertEquals(
            ReasonCodes.SESSION_RELEASE_INVALID_STATE,
            (badPausedDate.run(command(), now + 10_000) as ReleaseResult.Failed).reasonCode,
        )
        assertEquals(
            ReasonCodes.SESSION_RELEASE_INVALID_STATE,
            (badWaiting.run(command(state = "waiting", bath = 10), now + 10_000) as ReleaseResult.Failed)
                .reasonCode,
        )
        assertEquals(
            ReasonCodes.SESSION_RELEASE_INVALID_STATE,
            (badWaitingDate.run(command(state = "waiting", bath = 0), now + 10_000) as ReleaseResult.Failed)
                .reasonCode,
        )
    }

    @Test
    fun `write failure with unchanged row returns write failed`() {
        val subject = action(
            rows = { listOf(paused) },
            exec = { ShellChannel.Result("0\n", exitCode = 0) },
        )

        val result = subject.run(command(), now + 10_000)

        assertEquals(ReasonCodes.SESSION_RELEASE_WRITE_FAILED, (result as ReleaseResult.Failed).reasonCode)
    }

    @Test
    fun `changed row after failed write returns state changed`() {
        val subject = action(
            rows = sequence(listOf(paused), listOf(paused.copy(bathTime = 61))),
            exec = { ShellChannel.Result("0\n", exitCode = 0) },
        )

        val result = subject.run(command(), now + 10_000)

        assertEquals(ReasonCodes.SESSION_RELEASE_STATE_CHANGED, (result as ReleaseResult.Failed).reasonCode)
    }

    @Test
    fun `ambiguous write result reports warning when reread fails`() {
        val subject = action(
            rows = sequence(listOf(paused), null),
            exec = { ShellChannel.Result("oops", exitCode = 1, timedOut = true) },
        )

        val result = subject.run(command(), now + 10_000)

        val failed = result as ReleaseResult.Failed
        assertEquals(ReasonCodes.SESSION_RELEASE_WRITE_FAILED, failed.reasonCode)
        assertTrue(failed.message.contains("无法确认"))
    }

    @Test
    fun `ambiguous write output continues as applied when reread matches target`() {
        var current = now
        val target = targetAt(now)
        val subject = action(
            rows = sequence(listOf(paused), listOf(paused.copy(closeTime = target))),
            clock = { current },
            exec = { ShellChannel.Result("bad", exitCode = 0) },
            sleep = { current += it },
        )

        val result = subject.run(command(), now + 500)

        assertEquals(ReasonCodes.SESSION_RELEASE_TIMEOUT, (result as ReleaseResult.Failed).reasonCode)
    }

    @Test
    fun `row cleared concurrently during write counts as success`() {
        val subject = action(
            rows = sequence(listOf(paused), listOf(free)),
            exec = { ShellChannel.Result("0\n", exitCode = 0) },
        )

        assertEquals(ReleaseResult.Ok(7), subject.run(command(), now + 10_000))
    }

    @Test
    fun `state changed while polling returns state changed`() {
        var current = now
        val subject = action(
            rows = sequence(listOf(paused), listOf(paused.copy(inTime = "20261221120005"))),
            clock = { current },
            sleep = { current += it },
        )

        val result = subject.run(command(), now + 10_000)

        assertEquals(ReasonCodes.SESSION_RELEASE_STATE_CHANGED, (result as ReleaseResult.Failed).reasonCode)
    }

    @Test
    fun `deadline final read handles free changed and unreadable rows`() {
        var current = now
        val target = targetAt(now)
        val written = paused.copy(closeTime = target)
        val sleep: (Long) -> Unit = { current += it }

        val freeSubject = action(
            rows = sequence(listOf(paused), listOf(written), listOf(free)),
            clock = { current },
            sleep = sleep,
        )
        assertEquals(ReleaseResult.Ok(7), freeSubject.run(command(), now + 100))

        current = now
        val changedSubject = action(
            rows = sequence(listOf(paused), listOf(written), listOf(written.copy(bathTime = 61))),
            clock = { current },
            sleep = sleep,
        )
        assertEquals(
            ReasonCodes.SESSION_RELEASE_STATE_CHANGED,
            (changedSubject.run(command(), now + 100) as ReleaseResult.Failed).reasonCode,
        )

        current = now
        val unreadableSubject = action(
            rows = sequence(listOf(paused), listOf(written), null),
            clock = { current },
            sleep = sleep,
        )
        assertEquals(
            ReasonCodes.SESSION_RELEASE_TIMEOUT,
            (unreadableSubject.run(command(), now + 100) as ReleaseResult.Failed).reasonCode,
        )
    }

    @Test
    fun `polling retries read failure and rejects row count change`() {
        val retry = action(rows = sequence(listOf(paused), null, listOf(free)))
        val missingDuringPoll = action(rows = sequence(listOf(paused), emptyList()))

        assertEquals(ReleaseResult.Ok(7), retry.run(command(), now + 10_000))
        assertEquals(
            ReasonCodes.SESSION_RELEASE_STATE_CHANGED,
            (missingDuringPoll.run(command(), now + 10_000) as ReleaseResult.Failed).reasonCode,
        )
    }
}
