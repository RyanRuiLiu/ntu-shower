package com.ryanliu.ntushower.core.config

import org.json.JSONObject

/**
 * 运行时配置：服务端 hello_ack / config.update 下发，进程内全局生效。
 *
 * ## 默认值
 *
 * 默认值沿用旧项目真机验证过的取值；未下发的键保持默认。
 * 键集合由 `server/tests/test_config_spec.py` 与服务端登记表对账。
 */
object RuntimeConfig {

    /**
     * 是否记录自动化流程的分段耗时。
     *
     * 默认关：每次记录都要开一次文件，持续开启是无谓的开销，而它的用途本就是
     * "要量的时候量一轮"。见 [com.ryanliu.ntushower.features.automation.AutomationTrace]。
     */
    @Volatile var automationTraceEnabled = ConfigDefaults.AUTOMATION_TRACE_ENABLED
        private set

    // ── 浴室 App 数据库 ──
    @Volatile var bathDbArchiveEnabled = ConfigDefaults.BATH_DB_ARCHIVE_ENABLED
        private set

    // ── 电源计划：开关机时刻改由设备本地事实（BathAppFacts）自持，不再是服务端下发键 ──

    /**
     * 把每个键复位为 [ConfigDefaults] 的值。
     *
     * 该对象为进程内全局单例：任一位置修改后，其他位置读取到的值不再为默认值，
     * 而测试需要在每个用例开始前拿回确定的状态。
     *
     * **实现方式为向 [apply] 提供默认值**：该默认值由生成器产出（[ConfigDefaults.asJson]），
     * 因此此处不逐键重复维护；手工维护的版本是与 [ConfigDefaults] 必然产生偏差的第二来源，
     * 且偏差后测试仍会通过（测试断言的是刚刚设置的值）。
     *
     * 生产代码不调用该入口：配置一旦下发即生效至进程结束。
     */
    fun resetToDefaults() {
        apply(ConfigDefaults.asJson())
    }

    /**
     * 键 → 应用函数映射表：新增配置键只需加一行（复杂度不随键数增长）。
     *
     * **键名仅在此处出现**：lambda 的第二个参数即 map 的键，取值时使用该参数，不重复
     * 维护键名。重复维护时键名拼写错误不会报错，对应配置项将始终读取默认值，而
     * `test_config_spec.py` 仅检查 map 的键，无法发现该问题。
     */
    private val appliers: Map<String, (JSONObject, String) -> Unit> = mapOf(
        "automation_trace_enabled" to
            { c, key -> automationTraceEnabled = c.optBoolean(key, automationTraceEnabled) },
        "bath_db_archive_enabled" to
            { c, key -> bathDbArchiveEnabled = c.optBoolean(key, bathDbArchiveEnabled) },
    )

    /** 应用下发的配置；未知键忽略（服务端可能比设备端新，新增键由后续版本消化）。 */
    fun apply(config: JSONObject) {
        val keys = config.keys()
        while (keys.hasNext()) {
            val key = keys.next()
            appliers[key]?.invoke(config, key)
        }
    }

    /**
     * 支持的配置键集合。
     *
     * 暴露出来有两个用途：测试可遍历全部键，确保每条映射都被执行；
     * 与服务端登记表对账时也以此为准（见 server/tests/test_config_spec.py）。
     */
    val supportedKeys: Set<String> get() = appliers.keys
}
