package com.ryanliu.ntushower.core.logging

import java.io.File

/**
 * 有上限的追加式日志文件。
 *
 * 超过 `maxBytes` 时**丢弃最旧的一半内容**，而非清空整个文件。清空会丢失崩溃循环开始时的
 * 将这些早期记录一并删除，而这些记录恰好说明了运行当时的状态——保留的后半段反而更接近
 * 症状本身，排查人员无法确定导致该状态的前置过程。
 *
 * 写入失败一律忽略：调用它的两处（崩溃处理器、自动化关键路径）均比日志本身重要，日志写入
 * 进去不该把那里拖垮。
 */
object CappedLogFile {

    /**
     * 三个落盘文件（device.log / crash.log / automation.log）共用的上限：都只留最近
     * 几轮现场，不撑爆存储。数字只在这里出现一次；某个文件要另行取舍时，由调用方传入
     * 自己的 maxBytes。
     */
    const val DEFAULT_MAX_BYTES = 256 * 1024L

    /** 追加一段文本；超限时先裁掉最旧的一半。 */
    fun append(file: File, text: String, maxBytes: Long) {
        try {
            if (file.length() > maxBytes) trim(file, maxBytes)
            file.appendText(text)
        } catch (_: Exception) {
            // 见类注释：日志写入失败不该影响调用方
        }
    }

    /** 只留最近的一半。 */
    private fun trim(file: File, maxBytes: Long) {
        val keepBytes = (maxBytes / 2).toInt()
        val all = file.readBytes()
        if (all.size <= keepBytes) return
        var start = all.size - keepBytes
        // 从切点往后找换行：按字节硬切会把一个汉字劈成两半，在文件开头留一个坏字符
        while (start < all.size && all[start] != '\n'.code.toByte()) start++
        if (start < all.size) start++
        file.writeBytes(all.copyOfRange(start, all.size))
    }
}
