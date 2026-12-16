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
     * 存在的原因是本对象是进程内的全局单例：一处改过之后，别处读到的不再是默认值，
     * 而测试需要在每个用例开始前拿回确定的状态。
     *
     * **实现为向 [apply] 提供一份默认值**：该默认值由生成器产出（[ConfigDefaults.asJson]），
     * 所以这里不再逐键抄一遍——手抄的那份是与 [ConfigDefaults] 必然分叉的第二个来源，
     * 而且分叉了测试照样通过（它断言的是自己刚设进去的那个值）。
     *
     * 生产代码不走这里：配置一旦下发就生效到进程结束。
     */
    fun resetToDefaults() {
        apply(ConfigDefaults.asJson())
    }

    /**
     * 键 → 应用函数映射表：新增配置键只需加一行（复杂度不随键数增长）。
     *
     * **键名只出现在这一处**：lambda 的第二个参数就是 map 的那个键，取值时用它，不再
     * 手抄一遍。抄两遍的时候敲错一个字母不报错——那一项从此永远读默认值，而
     * `test_config_spec.py` 只查 map 的键，查不出来。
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
