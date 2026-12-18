package com.ryanliu.ntushower.features.doors

import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.util.Log
import com.ryanliu.ntushower.core.clock.Clock
import com.ryanliu.ntushower.core.clock.ServerClock
import com.ryanliu.ntushower.core.config.AppConfig
import com.ryanliu.ntushower.core.storage.AgentDatabase
import com.ryanliu.ntushower.transport.GatewayClient
import com.ryanliu.ntushower.transport.MessageTypes
import org.json.JSONArray
import org.json.JSONException
import org.json.JSONObject
import java.util.UUID

/**
 * 帧发件箱：本地 SQLite 按序保存未确认帧，收到 door.snapshot_ack 才删除；
 * 未确认的帧按顺序重发（断网不丢数据，恢复后续传）。
 *
 * 去重：逐扇喷头取 [DoorRaw.fingerprint] 再比对，内容未变化不上报。
 *
 * 上报因此只发生在**状态迁移**那一刻（进人、开阀、关阀暂停、恢复、出门清零）——这与
 * 浴室 App 的写库节奏一致：它洗浴期间根本不写，只在迁移时落 SQL（见
 * `ntu-bathapp-reverse/notes/2026-06-21-doorlist-schema.md`）。实测 100 天的平均上报量是每 4 分钟一份。
 */
class DoorSnapshotSender(context: Context) {

    /** 发件箱里最旧的一条待确认帧。 */
    private data class OutboxRow(val id: Long, val snapshotId: String, val payload: String)

    /**
     * 应用上下文；发件箱只在工作线程读写，构造发生在主线程，所以连接推迟到第一次使用，
     * 不在构造期打开数据库。
     */
    private val appContext = context.applicationContext
    private val db: SQLiteDatabase by lazy { AgentDatabase.get(appContext) }

    /**
     * 上一次上报的喷头状态指纹；`null` 表示"还没有指纹"。
     *
     * 用可空而不是某个具体的哨兵值：`hashCode()` 的取值范围是整个 Int，拿任何一个数字
     * 当"没有"，都可能恰与真实指纹相同而误判。
     */
    @Volatile private var lastHash: Int? = null

    /**
     * 采集并入队；有变化才会入队，入队后立即尝试发送。
     *
     * [source] 由调用方如实标注这一帧为什么产生，服务端据此区分"事件"与"全貌"：
     * - `db_watch`——浴室 App 写入数据库时触发，状态实际发生变化；
     * - `startup`——重连或开机后推的一遍全貌，与状态是否变化无关（见 [forgetLastState]）。
     *
     * 注意：喷头状态无变化时本方法直接返回（去重），因此**不得**将其作为重传入口；
     * 断网期间积压的帧与喷头状态是否变化无关，重连时必须直接调用 [flush]。
     *
     * 读库返回空也照常入队：设备端的职责是如实送达"库现在是什么"，而"读到空"本身
     * 就是一条事实（这台设备的 t_doorlist 恒有它的全部喷头行），由服务端判断它意味着
     * 什么。此前在这里直接返回，结果是服务端现态一直停在旧值，而设备端与日志里都看
     * 不出发生过这件事。
     */
    fun captureAndEnqueue(gateway: GatewayClient, source: String) {
        // 两个读数在同一瞬间取，它们分工不同：
        // - capturedAt 是这一帧的**权威时刻**，由单调钟加服务端锚点算出，拨钟影响不到它；
        // - deviceClock 为设备墙钟**当前读数**，服务端将其与 capturedAt 相减得到偏差，
        //   再用那个偏差把库里的设备轴时刻平移过来。
        // 增加一个调用栈的延迟会使偏差估计包含该延迟，而此处精度单位为毫秒。
        //
        // 时刻取在读库之前：采到的内容是那条 SELECT 建立读视图那一刻的数据库，读完
        // 再取会把读的耗时算进去（真机实测几百毫秒），而这是个恒定偏晚的系统偏差。
        val capturedAt = ServerClock.nowRfc3339()
        val deviceClock = Clock.wallClockRfc3339()
        val doors = DoorSnapshotReader.readAll()
        val hash = doors.map { it.fingerprint() }.hashCode()
        if (hash == lastHash) return
        lastHash = hash
        val snapshotId = UUID.randomUUID().toString()
        val payload = JSONObject()
            .put("snapshot_id", snapshotId)
            .put("source", source)
            .put("doors", JSONArray().apply { doors.forEach { put(it.toPayload()) } })
        if (capturedAt != null) {
            payload.put("captured_at", capturedAt)
        }
        payload.put("device_clock", deviceClock)
        val rowId = db.insertWithOnConflict(
            AppConfig.OUTBOX_TABLE,
            null,
            ContentValues().apply {
                put("snapshot_id", snapshotId)
                put("payload", payload.toString())
                put("created_at", capturedAt ?: Clock.wallClockRfc3339())
            },
            SQLiteDatabase.CONFLICT_REPLACE,
        )
        // 序号取自增主键：它单调，且只在最旧的被裁掉时才跳号，服务端据此看得出"中间
        // 少了 N 条"。载荷定稿在插入之前，所以回填一次。
        if (rowId > 0) {
            payload.put("seq", rowId)
            db.update(
                AppConfig.OUTBOX_TABLE,
                ContentValues().apply { put("payload", payload.toString()) },
                "id = ?",
                arrayOf(rowId.toString()),
            )
        }
        Log.i(TAG, "snapshot $snapshotId enqueued (${doors.size} doors, source=$source)")
        trimOutbox()
        flush(gateway)
    }

    /**
     * 把发件箱压在 [OUTBOX_MAX_ROWS] 行以内，超出丢最旧的。
     *
     * 断网期间每有一次喷头状态变化就多一行，而只有收到 ack 才会删。上限是**配置项**（默认值与
     * 服务端登记表同源，那边刻意给得远超真实所需），因此正常情况下它一次也不会触发——留着
     * 它是给极端积压一个终点，而不是当作日常淘汰策略。调小它是主动放弃历史：帧丢了设备
     * 不会重发，服务端的时长与状态迁移就永久缺一块。
     *
     * 丢最旧的而不是拒绝新的：越新的帧越接近当前实情，而服务端的现态本来就由最后一条决定。
     */
    private fun trimOutbox() {
        val limit = OUTBOX_MAX_ROWS
        val total = countRows()
        if (total <= limit) return
        val excess = total - limit
        db.execSQL(
            "DELETE FROM ${AppConfig.OUTBOX_TABLE} WHERE id IN " +
                "(SELECT id FROM ${AppConfig.OUTBOX_TABLE} ORDER BY id ASC LIMIT ?)",
            arrayOf<Any>(excess),
        )
        Log.w(TAG, "outbox trimmed: dropped $excess oldest rows")
    }

    private fun countRows(): Int = db
        .rawQuery("SELECT COUNT(*) FROM ${AppConfig.OUTBOX_TABLE}", null)
        .use { c -> if (c.moveToFirst()) c.getInt(0) else 0 }

    /**
     * 忘掉内容指纹，让下一次采集无条件入队。
     *
     * 重连后要调它。服务端的 `door_live` 会被清空重建（开发期"删了重建"是常规操作），
     * 而设备侧喷头状态可能一直没变、发件箱也早空了——不重置指纹的话，那个喷头在网页端会
     * 一直空白，直到任意一个喷头状态变化；浴室没人用的时段，可能几个小时都没有变化。
     */
    fun forgetLastState() {
        lastHash = null
    }

    /**
     * 按序发送最旧的一条未确认帧（等待 ack 后再发下一条）。幂等，可随时调用。
     *
     * 遇到无法解析 JSON 的损坏行**立即删除后读取下一条**，不抛出异常。损坏行始终位于
     * 最前面（按 id 升序取最旧），每次 flush 都在同一行上失败，后续所有帧均被阻塞
     * ——这台设备的喷头状态上报就此彻底停止，而日志里只有一串 JSON 异常，读不出"上报停了"。
     *
     * 存储损坏才会产生损坏行（单条 INSERT 是原子的），概率低，但一旦出现不会自愈。
     */
    fun flush(gateway: GatewayClient) {
        while (true) {
            val row = readOldest() ?: return
            val payload = try {
                JSONObject(row.payload)
            } catch (e: JSONException) {
                Log.e(TAG, "载荷解析失败，删除该行后继续：${row.snapshotId} (${e.message})")
                db.delete(AppConfig.OUTBOX_TABLE, "id = ?", arrayOf(row.id.toString()))
                continue
            }
            Log.d(TAG, "sending snapshot ${row.snapshotId}")
            gateway.send(MessageTypes.DOOR_SNAPSHOT, payload)
            return
        }
    }

    /** 收到 ack：删除对应帧，继续发下一条。 */
    fun onAcked(snapshotId: String, gateway: GatewayClient) {
        db.delete(AppConfig.OUTBOX_TABLE, "snapshot_id = ?", arrayOf(snapshotId))
        Log.i(TAG, "snapshot acked: $snapshotId")
        flush(gateway)
    }

    private fun readOldest(): OutboxRow? = db
        .query(AppConfig.OUTBOX_TABLE, null, null, null, null, null, "id ASC", "1")
        .use { c ->
            if (!c.moveToFirst()) return null
            OutboxRow(
                id = c.getLong(c.getColumnIndexOrThrow("id")),
                snapshotId = c.getString(c.getColumnIndexOrThrow("snapshot_id")),
                payload = c.getString(c.getColumnIndexOrThrow("payload")),
            )
        }

    companion object {
        private const val OUTBOX_MAX_ROWS = 100_000L
        private const val TAG = "DoorSnapshotSender"

        /** 采集来源：浴室 App 写入数据库时触发，状态实际发生变化。 */
        const val SOURCE_DB_WATCH = "db_watch"

        /** 采集来源：重连或开机后推的一遍全貌，与状态是否变化无关。 */
        const val SOURCE_STARTUP = "startup"
    }
}
