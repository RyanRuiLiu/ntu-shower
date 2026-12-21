package com.ryanliu.ntushower.features.automation

import com.ryanliu.ntushower.core.clock.Uptime
import com.ryanliu.ntushower.core.config.AppConfig
import com.ryanliu.ntushower.core.shell.RootShell
import com.ryanliu.ntushower.core.shell.ShellChannel
import com.ryanliu.ntushower.features.doors.DoorRaw
import com.ryanliu.ntushower.features.doors.DoorSnapshotReader
import com.ryanliu.ntushower.features.maintenance.BathAppFacts
import com.ryanliu.ntushower.transport.ReasonCodes
import java.text.ParsePosition
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/** 释放动作的结果：成功、失败或被拒（未执行、无副作用）。 */
sealed interface ReleaseResult {
    data class Ok(val doorNo: Int) : ReleaseResult
    data class Failed(val reasonCode: String, val message: String) : ReleaseResult
    data class Rejected(val reasonCode: String, val message: String) : ReleaseResult
}

/**
 * 设备端释放动作：把目标行 `closeTime` 写早，等待浴室 App 下一次扫描超时清库。
 *
 * 仅在读到行恢复空闲默认值后返回成功；命令到期仍未清库时不恢复 `closeTime`，
 * 返回失败并明确说明提前的 `closeTime` 已保留、后续可能继续生效。
 */
@Suppress("TooManyFunctions")
class ReleaseAction(
    private val readDoors: () -> List<DoorRaw>? = DoorSnapshotReader::readAllOrNull,
    private val readFacts: () -> BathAppFacts? = { BathAppFacts.read() },
    private val execControl: (String) -> ShellChannel.Result = RootShell.control::exec,
    private val nowMs: () -> Long = Uptime::nowMs,
    private val wallMs: () -> Long = System::currentTimeMillis,
    private val sleepMs: (Long) -> Unit = { Thread.sleep(it) },
) {
    fun run(command: CommandScheduler.Command.Release, expireAtMs: Long): ReleaseResult {
        if (expireAtMs <= 0) {
            return ReleaseResult.Rejected(ReasonCodes.COMMAND_DEADLINE_EXCEEDED, "命令已过期，未执行")
        }
        val facts = readFacts() ?: return failed(ReasonCodes.SESSION_RELEASE_INVALID_STATE, "无法读取浴室 App 阈值配置")
        if (facts.maxBatchSpaceTimeMin <= 0) {
            return failed(ReasonCodes.SESSION_RELEASE_INVALID_STATE, "浴室 App 无水释放阈值无效")
        }
        val doors = readDoors() ?: return failed(ReasonCodes.SESSION_RELEASE_WRITE_FAILED, "读取浴室数据库失败")
        val rows = doors.filter { it.doorNo == command.doorNo }
        if (rows.size != 1) {
            return failed(ReasonCodes.SESSION_RELEASE_INVALID_STATE, "${command.doorNo} 号喷头数据库记录不存在或不唯一")
        }
        val row = rows.single()
        validateRow(command, row)?.let { return it }
        if (nowMs() >= expireAtMs) {
            return ReleaseResult.Rejected(ReasonCodes.COMMAND_DEADLINE_EXCEEDED, "命令已过期，未执行")
        }
        // 目标 closeTime 与浴室 App 同用设备墙上钟；命令截止与轮询使用单调钟。
        val target = formatTimestamp(wallMs() - (facts.maxBatchSpaceTimeMin * 60_000L + MARGIN_MS))
        when (writeCloseTime(command, row, target)) {
            WriteResult.AlreadyFree -> return ReleaseResult.Ok(command.doorNo)

            WriteResult.NotApplied ->
                return failed(ReasonCodes.SESSION_RELEASE_WRITE_FAILED, "写入浴室数据库失败（行未修改）")

            WriteResult.Changed ->
                return failed(ReasonCodes.SESSION_RELEASE_STATE_CHANGED, "${command.doorNo} 号喷头释放前状态已变化")

            WriteResult.Ambiguous ->
                return failed(
                    ReasonCodes.SESSION_RELEASE_WRITE_FAILED,
                    "写入结果无法确认；若已写入，提前写入的关阀时间将保留并可能继续生效",
                )

            WriteResult.Applied -> Unit
        }
        return awaitCleared(command, target, expireAtMs)
    }

    private fun validateRow(command: CommandScheduler.Command.Release, row: DoorRaw): ReleaseResult.Failed? {
        if (command.expectedState != STATE_PAUSED && command.expectedState != STATE_WAITING) {
            return failed(ReasonCodes.SESSION_RELEASE_INVALID_STATE, "未知的释放状态：${command.expectedState}")
        }
        validateBaseFields(command, row)?.let { return it }
        if (!matchesExpectedSnapshot(row, command)) {
            return failed(ReasonCodes.SESSION_RELEASE_STATE_CHANGED, "${command.doorNo} 号喷头释放前状态已变化")
        }
        return validateStateFields(command, row)
    }

    private fun validateBaseFields(command: CommandScheduler.Command.Release, row: DoorRaw): ReleaseResult.Failed? {
        if (row.status != 0 || row.cardno != 0L) {
            return failed(ReasonCodes.SESSION_RELEASE_INVALID_STATE, "${command.doorNo} 号喷头不是无卡正常状态")
        }
        if (row.certno.isEmpty() || row.accno.isEmpty() || row.accno == "0") {
            return failed(ReasonCodes.SESSION_RELEASE_INVALID_STATE, "${command.doorNo} 号喷头缺少占用者信息")
        }
        if (!isValidTimestamp(row.openTime) || row.inTime.isNotEmpty()) {
            return failed(
                ReasonCodes.SESSION_RELEASE_INVALID_STATE,
                "${command.doorNo} 号喷头的分配或开阀字段不满足释放条件",
            )
        }
        return null
    }

    private fun validateStateFields(command: CommandScheduler.Command.Release, row: DoorRaw): ReleaseResult.Failed? {
        if (command.expectedState == STATE_PAUSED) {
            if (row.bathTime <= 0 || row.closeTime.isEmpty() || !isValidTimestamp(row.closeTime)) {
                return failed(ReasonCodes.SESSION_RELEASE_INVALID_STATE, "${command.doorNo} 号喷头的暂停字段不完整")
            }
            return null
        }
        if (row.bathTime != 0 || (row.closeTime.isNotEmpty() && !isValidTimestamp(row.closeTime))) {
            return failed(ReasonCodes.SESSION_RELEASE_INVALID_STATE, "${command.doorNo} 号喷头的等待字段不一致")
        }
        return null
    }

    private fun writeCloseTime(command: CommandScheduler.Command.Release, row: DoorRaw, target: String): WriteResult {
        val sql = updateSql(command, row, target)
        val cmd = "sqlite3 -separator '|' ${shellQuote(AppConfig.BATH_DB_PATH)} ${shellQuote(sql)}"
        val result = execControl(cmd)
        val changes = if (result.exitCode == 0 && !result.timedOut) {
            result.output.lines().map { it.trim() }.lastOrNull { it.isNotEmpty() }?.toIntOrNull()
        } else {
            null
        }
        if (changes == 1) return WriteResult.Applied
        val after = readDoors()?.singleOrNull { it.doorNo == command.doorNo } ?: return WriteResult.Ambiguous
        if (isFree(after)) return WriteResult.AlreadyFree
        if (matchesWritten(after, command, target)) return WriteResult.Applied
        if (matchesExpected(after, command, row)) return WriteResult.NotApplied
        return WriteResult.Changed
    }

    private fun awaitCleared(
        command: CommandScheduler.Command.Release,
        target: String,
        expireAtMs: Long,
    ): ReleaseResult {
        while (true) {
            val remaining = expireAtMs - nowMs()
            if (remaining <= 0) {
                val after = readDoors()?.singleOrNull { it.doorNo == command.doorNo }
                return when {
                    after != null && isFree(after) -> ReleaseResult.Ok(command.doorNo)

                    after != null && !matchesWritten(after, command, target) ->
                        failed(ReasonCodes.SESSION_RELEASE_STATE_CHANGED, "${command.doorNo} 号喷头释放过程中状态已变化")

                    else -> failed(ReasonCodes.SESSION_RELEASE_TIMEOUT, timeoutMessage(command.doorNo))
                }
            }
            sleepMs(minOf(POLL_INTERVAL_MS, remaining).coerceAtLeast(1L))
            val doors = readDoors() ?: continue
            val rows = doors.filter { it.doorNo == command.doorNo }
            if (rows.size != 1) {
                return failed(ReasonCodes.SESSION_RELEASE_STATE_CHANGED, "${command.doorNo} 号喷头释放过程中记录已变化")
            }
            val row = rows.single()
            if (isFree(row)) return ReleaseResult.Ok(command.doorNo)
            if (!matchesWritten(row, command, target)) {
                return failed(ReasonCodes.SESSION_RELEASE_STATE_CHANGED, "${command.doorNo} 号喷头释放过程中状态已变化")
            }
        }
    }

    private fun matchesExpectedSnapshot(row: DoorRaw, command: CommandScheduler.Command.Release): Boolean =
        row.certno == command.expectedCertNo && row.accno == command.expectedAccNo &&
            row.bathTime == command.expectedBathTimeS && row.status == command.expectedStatusRaw

    private fun matchesExpected(row: DoorRaw, command: CommandScheduler.Command.Release, original: DoorRaw): Boolean =
        row.certno == command.expectedCertNo && row.accno == command.expectedAccNo &&
            row.openTime == original.openTime && row.inTime == original.inTime && row.closeTime == original.closeTime &&
            row.bathTime == original.bathTime && row.status == command.expectedStatusRaw && row.cardno == 0L

    private fun matchesWritten(row: DoorRaw, command: CommandScheduler.Command.Release, target: String): Boolean =
        row.status == 0 && row.cardno == 0L && row.certno == command.expectedCertNo &&
            row.accno == command.expectedAccNo && row.inTime.isEmpty() && row.closeTime == target &&
            row.bathTime == command.expectedBathTimeS

    private fun isFree(row: DoorRaw): Boolean = row.cardno == 0L && row.certno.isEmpty() && row.accno.isEmpty() &&
        row.openTime.isEmpty() && row.inTime.isEmpty() && row.closeTime.isEmpty() &&
        row.bathTime == 0 && row.status == 0

    private fun isValidTimestamp(raw: String): Boolean {
        if (raw.length != 14 || raw.any { !it.isDigit() }) return false
        val format = SimpleDateFormat("yyyyMMddHHmmss", Locale.US).apply { isLenient = false }
        val position = ParsePosition(0)
        return format.parse(raw, position) != null && position.index == raw.length
    }

    private fun formatTimestamp(epochMs: Long): String =
        SimpleDateFormat("yyyyMMddHHmmss", Locale.US).format(Date(epochMs))

    private fun failed(reasonCode: String, message: String): ReleaseResult.Failed =
        ReleaseResult.Failed(reasonCode, message)

    private enum class WriteResult { Applied, AlreadyFree, NotApplied, Changed, Ambiguous }

    companion object {
        private const val STATE_PAUSED = "paused"
        private const val STATE_WAITING = "waiting"
        private const val MARGIN_MS = 1_000L
        private const val POLL_INTERVAL_MS = 200L

        private fun timeoutMessage(doorNo: Int): String = buildString {
            append(doorNo)
            append(" 号喷头未在时限内确认清库；提前写入的关阀时间不恢复，设备恢复后可能继续自动结算")
        }

        internal fun updateSql(command: CommandScheduler.Command.Release, row: DoorRaw, target: String): String =
            buildString {
                append("PRAGMA busy_timeout=2000; ")
                append("UPDATE t_doorlist SET closeTime=").append(sqlLiteral(target))
                append(" WHERE doorNo=").append(command.doorNo)
                append(" AND status=0 AND cardno=0")
                append(" AND certno=").append(sqlLiteral(command.expectedCertNo))
                append(" AND accno=").append(sqlLiteral(command.expectedAccNo))
                append(" AND openTime=").append(sqlLiteral(row.openTime))
                append(" AND inTime=''")
                append(" AND closeTime=").append(sqlLiteral(row.closeTime))
                append(" AND bathTime=").append(row.bathTime)
                append(" AND openTime IS NOT NULL AND inTime IS NOT NULL AND closeTime IS NOT NULL")
                append(" AND certno IS NOT NULL AND accno IS NOT NULL; ")
                append("SELECT changes();")
            }

        internal fun sqlLiteral(value: String): String = "'" + value.replace("'", "''") + "'"

        internal fun shellQuote(value: String): String = "'" + value.replace("'", "'\\''") + "'"
    }
}
