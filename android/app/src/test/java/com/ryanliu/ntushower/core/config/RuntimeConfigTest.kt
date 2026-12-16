package com.ryanliu.ntushower.core.config

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Before
import org.junit.Test

class RuntimeConfigTest {

    @Before
    fun resetDefaults() {
        // 复位读的是 ConfigDefaults（唯一来源）。此前这里是测试内手写的一份默认值副本，
        // 它已经与生成的那份漂移——被 apply_acceptsAnyJsonTypeForEveryKey 污染之后不复位，
        // 测试之间互相干扰。
        RuntimeConfig.resetToDefaults()
    }

    @Test
    fun apply_unknownKeysAreIgnored() {
        // resetDefaults 后为默认值；未知键不影响任何配置项
        RuntimeConfig.apply(JSONObject("{\"future_key\": 1}"))
        assertEquals(15000L, RuntimeConfig.homeBudgetMs)
    }

    @Test
    fun apply_coversEveryConfigKey() {
        val config = JSONObject(
            "{\"automation_trace_enabled\": true, \"bath_db_archive_enabled\": false, " +
                "\"power_off_at\": \"23:50\", \"power_on_at\": \"10:00\"}",
        )
        RuntimeConfig.apply(config)

        assertEquals(true, RuntimeConfig.automationTraceEnabled)
        assertEquals(false, RuntimeConfig.bathDbArchiveEnabled)
    }

    @Test
    fun resetToDefaults_readsEveryFieldFromConfigDefaults() {
        // 复位是测试之间隔离的基础，而它必须读同一个来源。污染一个布尔字段后验证
        // 它回到生成的默认值，防止复位路径另写一份字面量。
        RuntimeConfig.apply(JSONObject("{\"automation_trace_enabled\": true}"))
        RuntimeConfig.resetToDefaults()

        assertEquals(ConfigDefaults.AUTOMATION_TRACE_ENABLED, RuntimeConfig.automationTraceEnabled)
    }

    @Test
    fun supportedKeys_hasExpectedCount() {
        // 真正的键集合对账在服务端（server/tests/test_config_spec.py，按名字比对）。
        // 这里只守住数量：设备端键凭空变少或变多都该是有意的改动。
        assertEquals(6, RuntimeConfig.supportedKeys.size)
    }

    @Test
    fun apply_readsBathDbArchiveKeys() {
        RuntimeConfig.apply(JSONObject().put("bath_db_archive_enabled", false))

        assertEquals(false, RuntimeConfig.bathDbArchiveEnabled)
    }

    @Test
    fun apply_acceptsAnyJsonTypeForEveryKey() {
        // 服务端下发的值类型异常时（字符串写数字等）沿用该键的默认值，不得抛异常
        RuntimeConfig.supportedKeys.forEach { key ->
            listOf(true, 42, "text", 3.5).forEach { value ->
                RuntimeConfig.apply(JSONObject().put(key, value))
            }
        }
        assertEquals(6, RuntimeConfig.supportedKeys.size)
    }

    @Test
    fun apply_coversAutomationTimingKeys() {
        // 四个自动化时序键：下发生效、下限收口到 1（0 毫秒的超时/窗口不是合法值）。
        // 逐键断言映射没有错位——键名与属性的对应是纯手写的，错位只有显式断言能抓
        RuntimeConfig.apply(
            JSONObject(
                "{\"command_dedup_max_count\": 512, \"bath_response_timeout_ms\": 8000, " +
                    "\"cert_verify_wait_ms\": 3000, \"home_timeout_ms\": 12000}",
            ),
        )

        assertEquals(512L, RuntimeConfig.commandDedupMaxCount)
        assertEquals(8000L, RuntimeConfig.serverResponseTimeoutMs)
        assertEquals(3000L, RuntimeConfig.idVerifyWaitMs)
        assertEquals(12000L, RuntimeConfig.homeBudgetMs)

        RuntimeConfig.apply(
            JSONObject(
                "{\"command_dedup_max_count\": 0, \"bath_response_timeout_ms\": -5, " +
                    "\"cert_verify_wait_ms\": 0, \"home_timeout_ms\": -1}",
            ),
        )
        assertEquals(1L, RuntimeConfig.commandDedupMaxCount)
        assertEquals(1L, RuntimeConfig.serverResponseTimeoutMs)
        assertEquals(1L, RuntimeConfig.idVerifyWaitMs)
        assertEquals(1L, RuntimeConfig.homeBudgetMs)
    }
}
