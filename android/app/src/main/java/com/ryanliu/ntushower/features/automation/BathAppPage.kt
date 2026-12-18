// 设备 ROM 冻结在 Android 4.4（API 19）：AccessibilityNodeInfo.recycle 在新版 SDK 中废弃，
// 但在 19 上不回收会造成节点泄漏。
@file:Suppress("DEPRECATION")

package com.ryanliu.ntushower.features.automation

import android.util.Log
import android.view.accessibility.AccessibilityNodeInfo
import com.ryanliu.ntushower.core.a11y.A11yRuntime
import com.ryanliu.ntushower.core.clock.Uptime
import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.atomic.AtomicBoolean

/** 浴室 App 页面状态（resId 特征判定）。 */
enum class PageState {
    HOME, // 喷头选择首页
    ID_VERIFY, // 账号密码验证页
    HINT, // 提示页（短暂停留后自动回 HOME）
    VF_RESULT, // 验证结果页（短暂停留后自动回 HOME）
    BOOKING, // 预约页
    BOOKING_CODE, // 预约码输入页
    UNKNOWN,
}

/** 一次识别结果：状态，以及该页面携带的提示文本（仅 HINT / VF_RESULT 非空）。 */
data class PageSnapshot(val state: PageState, val message: String = "")

/**
 * 一次内容变化事件中**无需再次查询系统**即可获取的字段。
 *
 * 全是随事件一起送来的本地数据。`AccessibilityEvent.getSource()` 不在其列——那要触发一次
 * IPC 去系统侧取节点，而这类事件每秒来五十来条。
 *
 * 这两个字段是 [PageEventRules] 全部的判据，够了：浴室 App 的界面上，值得算的与不值得算的
 * 事件在这两个维度上分得干干净净。
 */
internal data class ContentEvent(val className: String, val contentChangeTypes: Int)

/**
 * 探针找到的控件。
 *
 * 仅需文本一项，定义为类而非直接返回 `String?`，用于区分"控件存在但文本为空"与"控件不存在"：
 * 前者为空串，后者为 null。若合并为可空字符串，`tv_hint` 存在但文本为空会被
 * 判定为"页面不存在"，流程随后点击当前不存在的按钮。
 */
internal class PageElement(val text: String)

/**
 * 页面探针：按资源 ID 找控件。
 *
 * 判定规则（谁优先、命中谁）和"怎么找控件"分在两处，是因为前者才会写错，而后者是系统
 * API；`AccessibilityNodeInfo` 无法在 JVM 单元测试中构造。引入该接口后，规则可使用内存
 * 表测透，而真实现那边则可以自由换取数方式（这一轮就换过一次，靠对比实测数据定的去向）。
 */
internal interface PageProbe {

    /** 找该资源 ID 的控件；不存在时返回 null。 */
    fun find(resId: String): PageElement?
}

/**
 * 页面判定规则：见到哪些控件就判成哪个状态。
 *
 * **判定顺序即优先级**。首页排在最前，一是因为它是稳定态、其余特征可能只是页面切换过程
 * 中的残留；二是因为查询为惰性执行，命中即返回，后续控件不查询。
 *
 * 懒查询在[探针](A11yProbe)一侧才真正节省开销：它遍历整棵树建立索引表，判定第一次查询时索引已
 * 存在，因此稳态下（首页命中即返回）虽只查询一次，代价也只付出一次遍历。
 *
 * 这个"只遍历一次"是该识别方案唯一可优化的变量：浴室 App 首页存在跑马灯（`tvMarqueeViewHint`）
 * 与 7 个计时文本（`tv_time`，每个喷头一个），界面每秒产生五十来条内容变化。其中与页面判定
 * 无关的绝大部分由 [PageEventRules] 挡在门外，剩下的每次都要重算一遍。
 *
 * 单次识别的耗时构成由 [AutomationTrace] 记录（`avg` 是总耗时，`qavg` 是取特征那一段）：
 * 总耗时包含"获取活动窗口根节点"这项与树大小无关的开销，两段分开才能确定继续优化哪一段
 * ——仅看总耗时会得到错误结论。本次即通过该方法发现"按 ID 查"反而开销更高。
 */
internal object PageRules {

    fun decide(probe: PageProbe): PageSnapshot {
        if (probe.find(BathAppResIds.SPRINKLER_GRID) != null) return PageSnapshot(PageState.HOME)
        // 停在 ID_VERIFY 上说明还在等输入，要压过下面两个"一闪过"的提示页
        if (probe.find(BathAppResIds.VERIFY_ID_SERIAL) != null) return PageSnapshot(PageState.ID_VERIFY)
        probe.find(BathAppResIds.HINT_TEXT)?.let { return PageSnapshot(PageState.HINT, it.text) }
        probe.find(BathAppResIds.VF_RESULT_TEXT)?.let { return PageSnapshot(PageState.VF_RESULT, it.text) }
        if (probe.find(BathAppResIds.BOOKING_ROOT) != null) return PageSnapshot(PageState.BOOKING)
        if (probe.find(BathAppResIds.BOOKING_CODE_ROOT) != null) return PageSnapshot(PageState.BOOKING_CODE)
        return PageSnapshot(PageState.UNKNOWN)
    }
}

/**
 * 事件筛选：决定一次内容变化值不值得重算。
 *
 * ## 判据是量出来的
 *
 * 真机实测分布（当时按事件来源分桶统计，每行是一个重算窗口内各来源的条数）：
 *
 * | 事件 | 稳态 | 页面切换时 |
 * |---|---|---|
 * | `TextView` + 纯文本 | 168 条/窗口 | 只在噪声里 |
 * | `GridView` + 子树 | 44 条/窗口 | 只在噪声里 |
 * | `LinearLayout` + 未指定 | 0 | 5 条 |
 * | `LinearLayout` + 子树 | 0 | 2 条 |
 * | `TextView` + 未指定 | 0 | 1 条 |
 *
 * 稳态两类占全部事件九成以上（每秒五十余条），且**均未引起页面状态变化**——`changed` 在
 * 数十个窗口内恒为 0。来源为首页的 7 个计时文本与一条跑马灯，每个文本每秒重新设置内容。
 * 切换页面时的三类事件仅出现在真实切换窗口内，与稳态两类完全无重叠。
 *
 * ## 为什么要类名和变化类型两个维度
 *
 * 仅看变化类型不足：`GridView` 上报的同样是子树变化，但其存在与否由首页决定，变化内容是
 * 列表项。仅看类名同样不足：`TextView` 既上报纯文本（计时、跑马灯），也在页面结构变化时上报未指定类型。
 *
 * ## 保守的那一侧
 *
 * 判据只描述"哪些**不**值得计算"，其余一律计算。反向做法（列出值得计算的事件）一旦遗漏某种未测量事件，
 * 状态会永久停留在旧值，且该错误不可见——界面正常工作，但状态已过期。这里的例外
 * 仅有两类，即使遗漏也仅导致额外计算数次。
 */
internal object PageEventRules {

    /**
     * `AccessibilityEvent.CONTENT_CHANGE_TYPE_TEXT` 的取值。
     *
     * 数字直接定义在此处，不引用该常量：本文件需要能在 JVM 单元测试中运行，而 `android.jar` 在单元测试
     * 环境中为抛出异常的桩，引用后判据将无法执行。取值本身的正确性由单元测试校验。
     */
    private const val TEXT_ONLY = 2

    /** `AccessibilityEvent.CONTENT_CHANGE_TYPE_SUBTREE` 的取值。同上，不引用常量。 */
    private const val SUBTREE = 1

    private const val TEXT_VIEW = "TextView"
    private const val GRID_VIEW = "GridView"

    /**
     * 这次事件是否可能改变页面状态。
     *
     * 变更类型按**整体相等**判断，不按位包含：只有"纯粹是文本变化"才免算，任何组合
     * （子树加文本）都算。类名用后缀匹配，于是 `TextView` 的子类也一并覆盖。
     */
    fun mayChangePage(event: ContentEvent): Boolean {
        if (event.contentChangeTypes == TEXT_ONLY && event.className.endsWith(TEXT_VIEW)) return false
        if (event.contentChangeTypes == SUBTREE && event.className.endsWith(GRID_VIEW)) return false
        return true
    }
}

/**
 * 页面状态的**唯一来源**：事件驱动地维护当前状态，并通知关心它的人。
 *
 * ## 为什么不是"每次问就重新算"
 *
 * 识别要问一次系统（见 [PageRules] 里那组数字），而它被自动化流程的好几个环节反复读——等页面、
 * 回首页、判终态。让每个环节各自算一次，等于同一份答案被反复问，而且每次都要等下一次事件
 * 才知道状态变了。
 *
 * 改成推模型：无障碍事件到达时重算一次。读 [snapshot] 是纯内存读，随时拿到的是当前状态，
 * 而不是"上次轮询时的状态"。
 *
 * ## 哪些事件不值得算
 *
 * 事件密度由浴室 App 的界面决定，不由本应用决定：首页存在 7 个计时文本与一条跑马灯，实测每秒
 * 产生五十余条内容变化。但其中 95% 以上**均不会改变页面状态**——数十个统计窗口内
 * `changed` 恒为 0。
 *
 * 这部分按事件本身的特征筛选，判据与实测分布见 [PageEventRules]。**并非按时间节流**：那属于
 * 另一类机制，会将恰好落在窗口内的变化推迟至窗口结束，而实际变化到达时应立即重算。
 * 这里筛选的是"确定与页面判定无关"的事件，不存在等待窗口。
 *
 * ## 线程
 *
 * **重算运行在独立线程上，不在调用方线程上。** 该设计并非过度约束：[refresh] 由无障碍
 * 事件回调调用，而该回调运行在**主线程**（`ActivityThread` 的 Looper），重算却需要执行同步
 * IPC——两者相加就把主线程按住了。真机上 `/data/anr/traces.txt` 里主线程栈正是
 * `A11yService.onAccessibilityEvent → BathAppPage.refresh → A11yProbe.find`，
 * 而 `WatchdogReceiver` 的广播排在主线程后面等满 10 秒，系统随即以 `background ANR`
 * 终止整个进程，表现为网关每两分钟断一次。主线程仅执行一次入队。
 *
 * [snapshot] 可能来自任意线程，因此状态用 `@Volatile`。
 */
object BathAppPage {

    /**
     * 请求重算的信号；容量 1，满了就是"已经有一次待办"。
     *
     * 用队列而不是 `wait/notify` 或"提交一个任务"，是为了同时满足两件事：**不重复算**
     * （多次变化合并成一次重算）与**不漏算最后一个**（线程忙于重算时来的请求会留在队列里，
     * 线程空闲后立即取出并重新计算）。
     */
    private val signal = ArrayBlockingQueue<Unit>(1)

    /** 是否已有一次待办的重算。 */
    private val pending = AtomicBoolean(false)

    @Volatile
    private var cached = PageSnapshot(PageState.UNKNOWN)

    init {
        Thread(::loop, "page-refresh").apply { isDaemon = true }.start()
    }

    /** 当前页面状态。纯内存读，任意线程可用。 */
    fun snapshot(): PageSnapshot = cached

    /**
     * 请求一次重算；**立即返回**，实际重算在 [loop] 那个线程上做。
     *
     * 由无障碍服务的事件回调调用（主线程），所以这里只允许做原子操作与一次入队。
     *
     * 不值得算的事件（判据见 [PageEventRules]）**直接返回**，连入队都不做——省下来的就是这
     * 一部分，而它占了全部事件的九成以上。
     *
     * [event] 为 null 表示这是主动请求（自动化流程执行操作前先获取当前状态），一律执行计算。
     */
    internal fun refresh(event: ContentEvent? = null) {
        if (event != null && !PageEventRules.mayChangePage(event)) return
        if (pending.getAndSet(true)) return
        signal.offer(Unit)
    }

    /** 重算线程的主循环：取信号 → 重算 → 放行等待者。 */
    private fun loop() {
        while (true) {
            try {
                signal.take()
            } catch (_: InterruptedException) {
                return
            }
            pending.set(false)
            try {
                recompute()
            } catch (e: Exception) {
                // 重算要读无障碍节点树，那是跨进程调用——节点在两次调用之间失效会抛。
                // **线程必须保持运行**：线程终止后页面状态会永久停留在旧值，所有等待者只能等待至
                // 超时，一次瞬态错误就变成永久失效。记下来，等下一个事件重试。
                Log.w(TAG, "recompute failed: ${e.message}", e)
            } finally {
                // 放行等待者必须在 finally：重算失败时它们也得醒过来重新读状态，
                // 否则会产生完整超时时长的无效等待。
                A11yRuntime.onPageRefreshed()
            }
        }
    }

    private fun recompute() {
        val startedAt = Uptime.nowMs()
        val next = compute()
        AutomationTrace.recordRefresh(Uptime.nowMs() - startedAt, next.state.name, next != cached)
        if (next == cached) return
        cached = next
        Log.d(TAG, "page -> ${next.state}${if (next.message.isEmpty()) "" else " (${next.message})"}")
    }

    private fun compute(): PageSnapshot {
        val a11y = A11yRuntime.source ?: return PageSnapshot(PageState.UNKNOWN)
        val root = a11y.activeWindowRoot() ?: return PageSnapshot(PageState.UNKNOWN)
        try {
            return PageRules.decide(A11yProbe(root))
        } finally {
            root.recycle()
        }
    }

    private const val TAG = "BathAppPage"
}

/**
 * 探针的实现：取回活动窗口的节点树，在本地遍历一次并构建资源 ID 到文本的表。
 *
 * ## 为什么在本地遍历，而不是按 ID 交给系统查
 *
 * `findAccessibilityNodeInfosByViewId` 看着更省——一次调用、由系统在服务侧做完。真机上量
 * 出来是反的：
 *
 * | 做法 | 取根节点 | 取特征 | 合计 |
 * |---|---|---|---|
 * | 本地遍历 | 35ms | ~6ms | **约 42ms** |
 * | 按 ID 查 | 35ms | 26ms | **约 61ms** |
 *
 * `rootInActiveWindow` 已将完整节点树取回本地（实测 35ms，与树大小无关），此后 52 次
 * `getChild` 是从这份**本地**缓存里取；而按 ID 查是**另一次系统调用**，系统要在服务侧重走
 * 遍历一次节点树并构建命中节点的列表，平均 26ms，最长记录 386ms。每次界面变化均需遍历，
 * 该差异相当于三分之一 CPU 核。
 *
 * 遍历仅在**第一次 [find] 时**发生，此后均查询索引表：判定规则采用懒查询，稳态下仅执行第一次查询，遍历一次
 * 就够；页面切换时可能问到第六句，那时表已经建好了。
 *
 * 该耗时单独上报至 [AutomationTrace]（`qavg`），与总耗时（`avg`）对比可确定"获取根节点"
* 与"获取特征"各自占比，两者可优化的方式完全不同。
 */
private class A11yProbe(private val root: AccessibilityNodeInfo) : PageProbe {

    private var index: Map<String, String>? = null

    override fun find(resId: String): PageElement? = table()[resId]?.let { PageElement(it) }

    /**
     * 建好的表；没有就建一次。
     *
     * 表里放的是**所有带资源 ID 的控件**，不只判定规则关心的那几个——探针不该知道规则关心
     * 内容，而多收集十余个节点的代价远小于再次遍历节点树。
     */
    private fun table(): Map<String, String> {
        index?.let { return it }
        val startedAt = Uptime.nowMs()
        val built = HashMap<String, String>()
        try {
            collect(root, built)
        } finally {
            AutomationTrace.recordQueryTime(Uptime.nowMs() - startedAt)
        }
        index = built
        return built
    }

    /** 一次 DFS 收表；同名控件只留最靠前的那个（判定只认第一个）。 */
    private fun collect(node: AccessibilityNodeInfo, table: MutableMap<String, String>) {
        val rid = node.viewIdResourceName
        // 文本与资源 ID 都是节点上的本地字段，不产生额外 IPC
        if (rid != null && !table.containsKey(rid)) table[rid] = node.text?.toString() ?: ""
        for (position in 0 until node.childCount) {
            val child = node.getChild(position) ?: continue
            try {
                collect(child, table)
            } finally {
                child.recycle()
            }
        }
    }
}
