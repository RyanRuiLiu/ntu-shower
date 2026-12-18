package com.ryanliu.ntushower.features.automation

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** 判定规则认的那几个资源 ID。见 [BathAppPageTest] 里为什么不写成引用。 */
private const val RID_HOME = "com.datalook.bath:id/gv_sprinkler"
private const val RID_ID_VERIFY = "com.datalook.bath:id/ll_verify_idserial"
private const val RID_HINT = "com.datalook.bath:id/tv_hint"
private const val RID_VF_RESULT = "com.datalook.bath:id/tv_vf_result"
private const val RID_BOOKING = "com.datalook.bath:id/ll_booking"
private const val RID_BOOKING_CODE = "com.datalook.bath:id/ll_verify_bookingcode"

/**
 * 页面判定规则。
 *
 * 系统 API 一侧（按 ID 查控件）无法用于 JVM 单元测试：`AccessibilityNodeInfo` 无法构造。但
 * 「见到哪些控件该判成哪个状态」是纯逻辑，而那才是会出错的地方：优先级写反了，一个正在等
 * 输入的验证页会被判成首页，流程接着去点一个此刻不存在的按钮，错误还落在很远的地方。
 *
 * 资源 ID 在此**以字面量直接定义**，不引用实现中的常量：常量本身有误时，引用它的测试会同步错误，
 * 测试什么都发现不了。这几个字符串是与浴室 App 之间的契约，值得在测试里另存一份。
 */
class BathAppPageTest {

    /** 内存版探针：只认这张表，并记下被问了哪些 ID。 */
    private class FakeProbe(private val present: Map<String, String> = emptyMap()) : PageProbe {

        val asked = mutableListOf<String>()

        override fun find(resId: String): PageElement? {
            asked += resId
            return present[resId]?.let { PageElement(it) }
        }
    }

    private fun decide(vararg present: Pair<String, String>): PageSnapshot =
        PageRules.decide(FakeProbe(present.toMap()))

    @Test
    fun `nothing found means unknown`() {
        assertEquals(PageState.UNKNOWN, decide().state)
    }

    @Test
    fun `each resource id maps to its own state`() {
        assertEquals(PageState.HOME, decide(RID_HOME to "").state)
        assertEquals(PageState.ID_VERIFY, decide(RID_ID_VERIFY to "").state)
        assertEquals(PageState.HINT, decide(RID_HINT to "").state)
        assertEquals(PageState.VF_RESULT, decide(RID_VF_RESULT to "").state)
        assertEquals(PageState.BOOKING, decide(RID_BOOKING to "").state)
        assertEquals(PageState.BOOKING_CODE, decide(RID_BOOKING_CODE to "").state)
    }

    @Test
    fun `home wins over everything else`() {
        // HOME 最优先：它是稳定态，其余特征可能只是页面切换过程中的残留。反过来的话，
        // 残留的 tv_hint 会使已回到首页的流程被判定为"提示页"，导致本次操作被视为
        // "浴室服务器拒绝"回报给调用方。
        val snapshot = decide(
            RID_HOME to "",
            RID_ID_VERIFY to "",
            RID_HINT to "余额不足",
            RID_VF_RESULT to "验证成功",
            RID_BOOKING to "",
            RID_BOOKING_CODE to "",
        )
        assertEquals(PageState.HOME, snapshot.state)
    }

    @Test
    fun `id verify wins over the transient pages`() {
        // 停在 ID_VERIFY 上说明还在等输入，而 HINT / VF_RESULT 是"一闪过"的提示页
        val snapshot = decide(RID_ID_VERIFY to "", RID_HINT to "请先登录", RID_VF_RESULT to "验证成功")
        assertEquals(PageState.ID_VERIFY, snapshot.state)
    }

    @Test
    fun `hint wins over vf result`() {
        assertEquals(PageState.HINT, decide(RID_HINT to "", RID_VF_RESULT to "").state)
    }

    @Test
    fun `booking wins over booking code`() {
        assertEquals(PageState.BOOKING, decide(RID_BOOKING to "", RID_BOOKING_CODE to "").state)
    }

    @Test
    fun `hint carries its text`() {
        assertEquals("余额不足", decide(RID_HINT to "余额不足").message)
    }

    @Test
    fun `vf result carries its text`() {
        assertEquals("验证成功", decide(RID_VF_RESULT to "验证成功").message)
    }

    @Test
    fun `only hint and vf result carry a message`() {
        // 其他页面没有"要转达给用户的话"。带上空串会让调用方以为有内容可显示
        assertEquals("", decide(RID_HOME to "").message)
        assertEquals("", decide(RID_ID_VERIFY to "").message)
        assertEquals("", decide(RID_BOOKING to "").message)
        assertEquals("", decide().message)
    }

    @Test
    fun `missing text falls back to empty rather than null`() {
        // 控件存在但没填字不能让 null 漏到调用方——那会在拼 terminal_message 时
        // 变成字符串 "null" 显示给学生
        assertEquals("", decide(RID_HINT to "").message)
        assertEquals("", decide(RID_VF_RESULT to "").message)
    }

    @Test
    fun `home settles in a single query`() {
        // 本用例关注性能而非正确性。首页显示滚动文本与 7 个计时文本，界面每秒产生约五十条
        // 内容变化——多问一句就是每次识别多一次查表。改成按 ID 查之前，逐层下钻单个页面
        // 52 个节点、单次识别 41.6ms、常驻 0.68 个核。
        val probe = FakeProbe(mapOf(RID_HOME to ""))
        assertEquals(PageState.HOME, PageRules.decide(probe).state)
        assertEquals(listOf(RID_HOME), probe.asked)
    }

    @Test
    fun `unrecognised page asks about every candidate`() {
        // 认不出的页面是最坏情况：六个特征全问一遍才知道都不在。它只出现在页面切换途中，
        // 拿这个代价换"稳态只问一次"是划算的——但代价本身要写下来，别让它悄悄涨上去。
        val probe = FakeProbe()
        assertEquals(PageState.UNKNOWN, PageRules.decide(probe).state)
        assertEquals(6, probe.asked.size)
    }
}

/**
 * 事件筛选。
 *
 * 判据来自真机数据分布（见 [PageEventRules] 的表格），因此这些用例校验分类两侧均不得出错：应计入的
 * 筛掉，状态会永远停在旧值上而界面看不出异常；把不该算的放进来，每秒五十来条事件会把重算
 * 线程占满。
 */
class PageEventRulesTest {

    private fun event(className: String, changeTypes: Int) = ContentEvent(className, changeTypes)

    @Test
    fun `plain text from a text view is not worth recomputing`() {
        // 首页 7 个计时文本与跑马灯：稳态每个窗口 168 条，changed 恒为 0
        assertFalse(PageEventRules.mayChangePage(event("android.widget.TextView", 2)))
    }

    @Test
    fun `subtree changes from the sprinkler grid are not worth recomputing`() {
        // 喷头列表项的状态刷新：每个窗口 44 条，同样一次都没让状态变过
        assertFalse(PageEventRules.mayChangePage(event("android.widget.GridView", 1)))
    }

    @Test
    fun `the events a real page switch produces are all kept`() {
        // 实测：首页切到预约页那个窗口里只有这三类在动，而 changed=2
        assertTrue(PageEventRules.mayChangePage(event("android.widget.LinearLayout", 0)))
        assertTrue(PageEventRules.mayChangePage(event("android.widget.LinearLayout", 1)))
        assertTrue(PageEventRules.mayChangePage(event("android.widget.TextView", 0)))
    }

    @Test
    fun `neither dimension decides it alone`() {
        // GridView 也会在真实切换里报子树，TextView 也会在真实切换里报未指定；
        // 两个维度必须同时对上才免算
        assertTrue(PageEventRules.mayChangePage(event("android.widget.GridView", 0)))
        assertTrue(PageEventRules.mayChangePage(event("android.widget.TextView", 1)))
        assertTrue(PageEventRules.mayChangePage(event("android.widget.LinearLayout", 2)))
    }

    @Test
    fun `subclasses are covered by the suffix match`() {
        assertFalse(PageEventRules.mayChangePage(event("com.datalook.bath.MarqueeTextView", 2)))
        assertFalse(PageEventRules.mayChangePage(event("com.datalook.bath.InnerGridView", 1)))
    }

    @Test
    fun `an unclassified event is always kept`() {
        // 类名读不出来时必须照算：这类事件没被量到过，筛掉它等于赌它无关
        assertTrue(PageEventRules.mayChangePage(event("", 0)))
        assertTrue(PageEventRules.mayChangePage(event("", 2)))
    }
}
