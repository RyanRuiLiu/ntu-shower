package com.ryanliu.ntushower.core.config

import org.json.JSONObject

/**
 * 远程配置的默认值。
 *
 * **本文件由 tools/sync_contracts.py 生成，不要手改**——改了会在下一轮生成时被覆盖，
 * 而 `tests/test_contract_sync.py` 也会立刻失败。要改默认值，改服务端的
 * `app/modules/config/spec.py` 后重新生成。
 *
 * **默认值只有这一处**（它的上游是 spec.py）。设备端不另写一份：两份手写的默认值
 * 必然在某次改动后分叉，而分叉的表现是「行为取决于配置有没有下发到」——
 * 启动后的头几百毫秒里它一定没到，于是表现为偶发的、难以复现的行为差异。
 */
object ConfigDefaults {
    /** 记录自动化耗时 */
    const val AUTOMATION_TRACE_ENABLED = false

    /** 命令去重窗口 */
    const val COMMAND_DEDUP_MAX_COUNT = 1024L

    /** 等待服务端响应 */
    const val BATH_RESPONSE_TIMEOUT_MS = 10000L

    /** 等待身份校验 */
    const val CERT_VERIFY_WAIT_MS = 5000L

    /** 回首页预算 */
    const val HOME_TIMEOUT_MS = 15000L

    /** 启用数据库归档 */
    const val BATH_DB_ARCHIVE_ENABLED = true

    /** 全部默认值拼成一个对象，供 `RuntimeConfig.resetToDefaults` 复位用。 */
    fun asJson(): JSONObject = JSONObject()
        .put("automation_trace_enabled", AUTOMATION_TRACE_ENABLED)
        .put("command_dedup_max_count", COMMAND_DEDUP_MAX_COUNT)
        .put("bath_response_timeout_ms", BATH_RESPONSE_TIMEOUT_MS)
        .put("cert_verify_wait_ms", CERT_VERIFY_WAIT_MS)
        .put("home_timeout_ms", HOME_TIMEOUT_MS)
        .put("bath_db_archive_enabled", BATH_DB_ARCHIVE_ENABLED)
}
