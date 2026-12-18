package com.ryanliu.ntushower.transport

/**
 * OTA 版本号格式：由服务端发布时生成并拼入文件路径，设备端下载前据此校验
 * manifest 的 `version` 字段（版本号参与文件名构造，须先校验格式）。
 *
 * **本文件由 tools/sync_contracts.py 生成，禁止手动修改**，手动修改将在下次生成时被覆盖，
 * 且 `tests/test_contract_sync.py` 会立即失败。修改版本号格式须修改服务端
 * `app/modules/ota/service.py` 后重新生成。
 */
object OtaContract {
    const val VERSION_PATTERN = """^\d+\.\d+\.\d+$"""
}
