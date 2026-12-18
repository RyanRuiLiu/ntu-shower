package com.ryanliu.ntushower.transport

/**
 * 命令结果状态（协议 `device.command_result.status` 的取值）。
 *
 * **本文件由 tools/sync_contracts.py 生成，禁止手动修改**——手动修改会在下次生成时被覆盖，
 * 且 `tests/test_contract_sync.py` 会立即失败。修改取值须先修改服务端
 * `app/core/outcomes.py`，然后重新生成。
 *
 * 四者边界（判定返回值时依据以下定义）：
 * - [OK]        操作已成功完成
 * - [FAILED]    已执行操作但未成功
 * - [TIMEOUT]   超过时限且结果未知：无法确定操作是否成功
 * - [REJECTED]  未执行操作：前置条件不满足，无副作用，可安全重试
 */
object OutcomeStatus {
    /** 成功 */
    const val OK = "ok"

    /** 失败 */
    const val FAILED = "failed"

    /** 超时 */
    const val TIMEOUT = "timeout"

    /** 被拒 */
    const val REJECTED = "rejected"

    /** 全部取值。 */
    val ALL: Set<String> = setOf(
        OK,
        FAILED,
        TIMEOUT,
        REJECTED,
    )
}
