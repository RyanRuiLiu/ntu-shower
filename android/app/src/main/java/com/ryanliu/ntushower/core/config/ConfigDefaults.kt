package com.ryanliu.ntushower.core.config

import org.json.JSONObject

/**
 * 远程配置的默认值。
 *
 * **本文件由 tools/sync_contracts.py 生成，禁止手动修改**，手动修改将在下次生成时被覆盖，
 * 且 `tests/test_contract_sync.py` 会立即失败。修改默认值须修改服务端
 * `app/modules/config/spec.py` 后重新生成。
 *
 * **默认值仅此一处**（上游为 spec.py）。设备端不得另写一份：两份手写默认值
 * 必然在变更后出现分歧，表现为「行为取决于配置是否已下发」；
 * 启动后的前数百毫秒内配置尚未下发，会导致偶发且难以复现的行为差异。
 */
object ConfigDefaults {
    /** 记录自动化耗时 */
    const val AUTOMATION_TRACE_ENABLED = false

    /** 启用数据库归档 */
    const val BATH_DB_ARCHIVE_ENABLED = true

    /** 全部默认值组装为一个对象，供 `RuntimeConfig.resetToDefaults` 复位使用。 */
    fun asJson(): JSONObject = JSONObject()
        .put("automation_trace_enabled", AUTOMATION_TRACE_ENABLED)
        .put("bath_db_archive_enabled", BATH_DB_ARCHIVE_ENABLED)
}
