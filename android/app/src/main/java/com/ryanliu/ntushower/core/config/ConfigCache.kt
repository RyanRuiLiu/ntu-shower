package com.ryanliu.ntushower.core.config

import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import com.ryanliu.ntushower.core.clock.ServerClock
import com.ryanliu.ntushower.core.storage.AgentDatabase
import org.json.JSONObject

/**
 * 服务端下发配置的落盘副本。
 *
 * ## 它是什么，不是什么
 *
 * 服务端仍为唯一权威来源，该副本仅用于**缩短启动阶段的配置空窗**：设备重启后需经过 DNS、TLS 与首帧
 * 往返才能获取配置，期间数秒（网络不可用时持续更久）应使用上次的值，而非回退至编译进
 * APK 的默认值。`hello_ack` 与 `config.update` 到达时均以完整配置覆盖。
 *
 * ## 存的形态
 *
 * 完整 JSON 存为一行，不拆分为键值对：[RuntimeConfig.apply] 正好接收一个 `JSONObject`，因此整体保存
 * 就是零转换；拆开则要再写一遍拼装，而那份拼装会成为第三个可能与 `spec.py` 漂移的地方。
 *
 * ## 失败都不外抛
 *
 * 读不出来（首次安装没有行、内容损坏）返回 null，调用方继续用默认值；写不进去也不影响本次
 * 配置已经生效——它就在内存里。落盘只关系到**下一次**启动，不该影响这一次。
 */
object ConfigCache {

    fun load(context: Context): JSONObject? = try {
        AgentDatabase.get(context).query(
            AppConfig.CONFIG_TABLE,
            arrayOf("payload"),
            null,
            null,
            null,
            null,
            null,
            "1",
        ).use { cursor -> if (cursor.moveToFirst()) JSONObject(cursor.getString(0)) else null }
    } catch (_: Exception) {
        // 见类文档：读取失败时使用默认值。
        null
    }

    /** 保存服务端最新下发的完整配置。 */
    fun save(context: Context, config: JSONObject) {
        try {
            val values = ContentValues().apply {
                put("id", 1)
                put("payload", config.toString())
                put("updated_at", ServerClock.nowRfc3339() ?: "")
            }
            AgentDatabase.get(context).insertWithOnConflict(
                AppConfig.CONFIG_TABLE,
                null,
                values,
                SQLiteDatabase.CONFLICT_REPLACE,
            )
        } catch (_: Exception) {
            // 见类注释：这次已经生效了，落盘只关系到下次启动
        }
    }
}
