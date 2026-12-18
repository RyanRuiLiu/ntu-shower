package com.ryanliu.ntushower.core.a11y

import com.ryanliu.ntushower.core.clock.Uptime
import java.util.concurrent.atomic.AtomicLong

/**
 * 无障碍链路的进程内锚点：绑定状态、前台标志、自动化互斥标志与页面变化信令的唯一存放处。
 *
 * 这些状态的使用者横跨 features 与 service。原先存放在 A11yService 的伴生对象里，迫使
 * 每个使用者 import 服务类，与「AgentService 装配 features」合成 service ↔ features 的
 * 包级循环；抽到 core 之后方向恢复单向：service 写入（绑定、窗口事件），features 读取
 * 与等待。
 *
 * [bathAppInForeground] 只由 A11yService 的窗口状态事件维护；[automationInProgress] 只由
 * 自动化调度置位、由 A11yService.onDestroy 复位。其余模块只读；[bathFullLaunchPending]
 * 是唯一存在其他写入方的标志，其置位与清除说明见该标志的注释。
 */
object A11yRuntime {

    /** 当前绑定的无障碍服务；未绑定或已解绑时为 null。 */
    @Volatile
    var source: A11yNodeSource? = null
        private set

    /** 浴室 App 是否在前台。 */
    @Volatile
    var bathAppInForeground = false

    /** 自动化流程执行中标志（崩溃守护在此期间不拉起）。 */
    @Volatile
    var automationInProgress = false

    /**
     * 免费名单有改动，下一次拉起浴室 App 必须走**完整启动**（LAUNCHER 入口那条通路）。
     *
     * 名单只在浴室 App 启动时被读一次（`WelcomeActivity.getsetting()`），而"把界面拉回
     * 前台"的常规通路走的是主界面、不做初始化。没有这个标志的话，名单写完就只能等设备
     * 重启、或者浴室 App 崩溃后自动拉起时才生效——设备连续运行数周均不会出现该时机。
     *
     * **不在这里立刻拉起**：服务端的约定是"名单在下次启动时生效，无需在数十秒内生效"
     * （见 `freelist/routes.py` 的 `write_freelist`），而写完名单就拉起会把正在操作的学生
     * 暂停操作、中断进行中的会话。因此仅记录该标志，等待下一次自然启动时机执行完整启动通路。
     *
     * 由 DeviceMaintenance 写完名单后置位；由 A11yService 选通路时在完整启动成功之后清除。
     */
    @Volatile
    var bathFullLaunchPending = false

    /** 服务绑定时注册（A11yService.onServiceConnected 调用）。 */
    fun bind(service: A11yNodeSource) {
        source = service
    }

    /** 服务销毁时解绑（A11yService.onDestroy 调用）。 */
    fun unbind() {
        source = null
    }

    private val pageChangeLock = Object()

    /** 已完成的重算次数：配合 [pageChangeMark] / [awaitPageChangeAfter] 用。 */
    private val pageChangeCount = AtomicLong(0)

    /**
     * 一次页面重算已完成（由 BathAppPage 的重算线程调用）：放行正在等页面变化的调用方。
     *
     * 由重算线程调用而非由事件回调调用，是本次线程模型调整的关键：事件回调运行在主线程，
     * 那里不能做重算要的同步 IPC；而「放行等待者」必须发生在**状态已经跟上之后**，等待方
     * 等待方被唤醒后立即读取 BathAppPage.snapshot；反之会读取旧值并多执行一轮空转。
     *
     * 多次界面变化可能合并成一次重算，所以这个计数不再等于「内容变化次数」，而是「重算
     * 次数」——对 [awaitPageChangeAfter] 的用法（仅比较「是否大于操作前记录的 mark」）没有影响。
     */
    fun onPageRefreshed() {
        pageChangeCount.incrementAndGet()
        synchronized(pageChangeLock) { pageChangeLock.notifyAll() }
    }

    /** 获取当前变化计数。**必须在执行操作前获取**，随后用于判断「本次操作是否引起页面变化」。 */
    fun pageChangeMark(): Long = pageChangeCount.get()

    /**
     * 等到页面内容在 [mark] 之后发生变化，最多等 [timeoutMs]（事件驱动，无人等待时零开销）。
     *
     * 为什么要传一个 mark，而不是单纯 `wait`：`Object.wait` 等的是**下一次**通知，
     * 通知若发生在调用之前就永远等不到，只能等满上限。而「点完按钮页面立刻就变了」恰恰
     * 是最常见的情形——固定间隔的等待全数落空，一个流程里要发生五六次。
     *
     * 拿到锁之后再比一次，是为了盖住「取 mark 到进锁之间」那一小段；`wait` 被无关通知
     * 唤醒时也会绕回循环再比。
     */
    fun awaitPageChangeAfter(mark: Long, timeoutMs: Long) {
        synchronized(pageChangeLock) {
            val deadline = Uptime.nowMs() + timeoutMs
            while (pageChangeCount.get() == mark) {
                val left = deadline - Uptime.nowMs()
                if (left <= 0) return
                pageChangeLock.wait(left)
            }
        }
    }

    /** 阻塞等待下一次页面变化或超时；适用于不关注此前是否已发生变化的场景。 */
    fun awaitPageChange(timeoutMs: Long) {
        synchronized(pageChangeLock) { pageChangeLock.wait(timeoutMs) }
    }
}
