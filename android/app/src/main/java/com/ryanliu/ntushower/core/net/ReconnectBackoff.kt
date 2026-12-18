package com.ryanliu.ntushower.core.net

import kotlin.random.Random

/**
 * 重连退避计算（纯逻辑，可单测）。
 *
 * 指数退避封顶，再加**等量抖动**：实际等待落在各级上限的一半到上限之间。抖动是
 * 数十台设备规模下该机制才体现出必要性：经历同一次断网（服务器重启、楼内网络闪断）
 * 的设备退避计数几乎同步，缺少抖动时会长期以同一波次同时重连，每波均为 N 条
 * 并发 TLS 握手与 hello 处理同时集中到达服务端；抖动将同一波设备分摊到半个退避
 * 窗口里，任何一台设备的平均等待仍是同阶的量（AWS SDK 与 exponential backoff
 * + jitter 文献的通行形态，此处是它的最小实现）。
 */
object ReconnectBackoff {

    /** 指数增长的最大移位位数：2^4 = 16 倍于基址。 */
    const val MAX_SHIFT = 4

    fun delayMs(attempt: Int, baseMs: Long, maxMs: Long): Long = delayMs(attempt, baseMs, maxMs, Random.Default)

    /**
     * 第 [attempt] 次失败后的等待时长（attempt 从 1 开始）。
     *
     * 封顶值 = baseMs × 2^min(attempt-1, MAX_SHIFT) 与 maxMs 取小；[random] 决定
     * 实际落点位于封顶值的哪一半。随机源可注入，单元测试据此固定边界。
     */
    fun delayMs(attempt: Int, baseMs: Long, maxMs: Long, random: Random): Long {
        val shift = minOf(attempt - 1, MAX_SHIFT).coerceAtLeast(0)
        val cap = minOf(baseMs shl shift, maxMs)
        return cap / 2 + random.nextLong(cap - cap / 2 + 1)
    }
}
