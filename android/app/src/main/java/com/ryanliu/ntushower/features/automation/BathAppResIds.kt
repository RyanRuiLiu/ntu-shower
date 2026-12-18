package com.ryanliu.ntushower.features.automation

/**
 * 浴室 App 的控件资源 ID —— 仅在此处定义一次，其他位置仅引用。
 *
 * 这些字符串是与浴室 App 之间的**契约**：它换了 ID，我们全部的定位与判定一起失效，而失效
 * 本项目依赖哪些控件可直接确认。集中定义一处，使修改时仅需关注单一位置，并使"本项目依赖的
 *
 * 常量名采用语义命名，不使用原生的 `tv_`、`tvb_`、`et_` 前缀；该前缀在原应用内使用不一致，
 * 直接沿用会将命名混乱引入本项目的命名。原始 resId 记录在每个常量的注释中，排障时可通过
 * 节点树记录直接对应。
 *
 * 单元测试刻意**另行定义字面量**，不引用此处常量（见 `BathAppPageTest`）：常量本身有误时，
 * 一起错的测试什么都发现不了。
 */
internal object BathAppResIds {

    // ── 首页 ──

    /**
     * 喷头网格（`gv_sprinkler`）。
     *
     * 判定首页的依据，也是定位单个喷头的起点。首页是全流程的稳定态，这一条被查得最频繁。
     */
    const val SPRINKLER_GRID = "com.datalook.bath:id/gv_sprinkler"

    /** 喷头项里的标题控件（`tv_title`）。它的文本是喷头编号，用它认喷头。 */
    const val DOOR_TITLE = "com.datalook.bath:id/tv_title"

    /** 首页底部的无卡模式按钮（`tv_button_nocard`）。分配流程点它。 */
    const val NOCARD_BUTTON = "com.datalook.bath:id/tv_button_nocard"

    /** 首页底部的结算按钮（`tv_button_nocard_strike`）。结算流程点它。 */
    const val SETTLE_BUTTON = "com.datalook.bath:id/tv_button_nocard_strike"

    /**
     * 首页的日期显示（`tv_nowdate`）。
     *
     * 仅用于获取坐标：收尾时在其位置注入一次真实触摸，清除喷头网格的选中状态。无障碍点击
     * 无法清除该状态，必须使用 `input tap`。
     */
    const val DATE_VIEW = "com.datalook.bath:id/tv_nowdate"

    // ── 返回 ──

    /** 各二级页左上角的"返回上一页"（`tv_backprepage`）。回到首页靠反复点它。 */
    const val BACK_TO_PREVIOUS = "com.datalook.bath:id/tv_backprepage"

    // ── 验证页 ──

    /** 验证页的容器（`ll_verify_idserial`）。判定验证页的依据。 */
    const val VERIFY_ID_SERIAL = "com.datalook.bath:id/ll_verify_idserial"

    /** 验证页的账号输入框（`et_id_code`）。 */
    const val ID_CODE_FIELD = "com.datalook.bath:id/et_id_code"

    /** 验证页的密码输入框（`et_id_pwd`）。 */
    const val ID_PWD_FIELD = "com.datalook.bath:id/et_id_pwd"

    /** 验证页的确认按钮（`tvb_id_ok`）。 */
    const val ID_CONFIRM_BUTTON = "com.datalook.bath:id/tvb_id_ok"

    // ── 提示与结果页 ──

    /** 提示页的文本（`tv_hint`）。判定提示页的依据，也是转达给用户的那句话。 */
    const val HINT_TEXT = "com.datalook.bath:id/tv_hint"

    /** 验证结果页的文本（`tv_vf_result`）。判定结果页的依据，同样是转达给用户的那句话。 */
    const val VF_RESULT_TEXT = "com.datalook.bath:id/tv_vf_result"

    // ── 预约 ──

    /** 预约页的容器（`ll_booking`）。判定预约页的依据。 */
    const val BOOKING_ROOT = "com.datalook.bath:id/ll_booking"

    /** 预约码输入页的容器（`ll_verify_bookingcode`）。判定预约码页的依据。 */
    const val BOOKING_CODE_ROOT = "com.datalook.bath:id/ll_verify_bookingcode"
}
