package com.ryanliu.ntushower.features.conditions

/**
 * 屏幕浮层的共用显示条件：时间窗与本地占用数。
 *
 * 楼层状态行持有一份，值来自状态行配置键；判定逻辑只在
 * [ConditionRule] 一处。
 */
data class ConditionSettings(
    val timeEnabled: Boolean,
    val timeStart: String,
    val timeEnd: String,
    val weekdays: String,
    val occupancyEnabled: Boolean,
    val occupancyMin: Int,
    val occupancyMax: Int,
)

/** 一次条件判定需要的全部输入；由控制器在主线程收集。 */
data class ConditionInputs(val moment: LocalMoment?, val occupied: Int?, val coverVisible: Boolean)

/** 判定结果：显示，或隐藏并给出一个可记录的原因。 */
data class ConditionDecision(val visible: Boolean, val reason: String)
