package com.ryanliu.ntushower

import com.lemonappdev.konsist.api.Konsist
import com.lemonappdev.konsist.api.architecture.KoArchitectureCreator
import com.lemonappdev.konsist.api.architecture.Layer
import com.lemonappdev.konsist.api.ext.list.withoutNameStartingWith
import org.junit.Test

/**
 * 包结构的分层约束。
 *
 * 依赖方向固定为 core ← transport ← features ← service ← receiver：上层可以引用下层，
 * 下层引用上层会让设备端无法单独测试与替换。`core` 与 `transport` 是基础设施，
 * 只允许向下或同层引用；`features` 不得引用服务宿主。
 *
 * 应用入口与 JNI 绑定包不参与分层：前者是组合根，后者由 JNI 符号绑定决定包名。
 */
class ArchitectureKonsistTest {

    @Test
    fun `production layers follow the one-way dependency direction`() {
        val scope = Konsist
            .scopeFromProduction()
            .files
            .withoutNameStartingWith("NtuShowerApplication")
            .withoutNameStartingWith("posix")

        with(KoArchitectureCreator) {
            scope.assertArchitecture {
                val core = Layer("Core", "com.ryanliu.ntushower.core..")
                val transport = Layer("Transport", "com.ryanliu.ntushower.transport..")
                val features = Layer("Features", "com.ryanliu.ntushower.features..")
                val service = Layer("Service", "com.ryanliu.ntushower.service..")
                val receiver = Layer("Receiver", "com.ryanliu.ntushower.receiver..")

                core.dependsOnNothing()
                transport.dependsOn(core)
                features.dependsOn(core, transport)
                service.dependsOn(core, transport, features)
                receiver.dependsOn(service)
            }
        }
    }
}
