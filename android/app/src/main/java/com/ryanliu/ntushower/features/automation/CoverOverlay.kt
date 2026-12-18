// 设备 ROM 冻结在 Android 4.4（API 19）：TYPE_SYSTEM_ERROR / FLAG_FULLSCREEN 等处在新版
// SDK 中废弃，替代项（TYPE_APPLICATION_OVERLAY 等）要求 API 26+。
@file:Suppress("DEPRECATION")

package com.ryanliu.ntushower.features.automation

import android.content.Context
import android.graphics.Color
import android.graphics.PixelFormat
import android.util.Log
import android.util.TypedValue
import android.view.Gravity
import android.view.WindowManager
import android.widget.LinearLayout
import android.widget.TextView
import com.ryanliu.ntushower.R
import com.ryanliu.ntushower.core.threading.MainThread

/**
 * 自动化遮盖层：分配/结算期间盖住整屏，防止现场学生误触。
 *
 * **背景采用浴室 App 的「网络异常」提示图**（`fm_hint.png`），默认文案为
 * 「网络连接中，请稍后重试...」，两项均沿用旧项目的线上取值。用户看到网络提示
 * 会等待，而「系统正在远程操作」可能促使其拔掉电源或寻找管理员。
 * 遮盖层既用于阻止触控，也用于合理说明等待原因。
 *
 * 文案与样式固定为本文件常量（沿用旧项目线上取值，运维未修改）；修改文案需发布新版本。
 *
 * 窗口类型必须是 [WindowManager.LayoutParams.TYPE_SYSTEM_ERROR]，不能用 TYPE_PHONE：
 * KitKat 的层级（PhoneWindowManager.windowTypeToLayerLw）里 TYPE_PHONE 是第 3 层，在
 * 状态栏（16）、下拉通知面板（15）、虚拟按键（20）之下——这台 ROM 的边缘划出手势是
 * 不可见，系统栏一旦出现将始终显示且遮盖层无法覆盖；遮盖期间虚拟按键还会浮于遮罩
 * 之上可被点按。TYPE_SYSTEM_ERROR 在第 22 层，高于上述全部系统窗口；权限仍是已有的
 * SYSTEM_ALERT_WINDOW，不新增。
 *
 * `WindowManager.addView` 内部会创建 Handler，必须由带 Looper 的线程调用；流程运行在
 * 后台线程，故经主线程 Handler 投递并用 CountDownLatch 同步。
 */
class CoverOverlay(context: Context) {

    private val wm = context.getSystemService(Context.WINDOW_SERVICE) as WindowManager
    private val view: LinearLayout = LinearLayout(context).apply {
        orientation = LinearLayout.VERTICAL
        gravity = Gravity.CENTER_VERTICAL
        setBackgroundResource(R.drawable.fm_hint)
    }

    @Volatile private var showing = false

    /**
     * 盖住屏幕。重复调用是空操作。
     *
     * 主线程繁忙时 [MainThread.runAndWait] 会超时返回，此时遮盖实际未显示。**不因此中断流程**
     * ——遮盖层供现场学生查看，自动化本身不依赖它；但必须记录日志，否则"学生点击了界面"
     * 将无法追溯原因。
     */
    fun show() {
        val completed = MainThread.runAndWait {
            if (!showing) addInternal()
        }
        if (!completed) {
            Log.w(TAG, "overlay show timed out, screen left uncovered")
        }
    }

    /** 服务销毁时撤掉窗口。 */
    fun destroy() {
        if (showing) MainThread.runAndWait { removeInternal() }
    }

    /** 撤掉遮盖层。没在显示时是空操作。 */
    fun hide() {
        val completed = MainThread.runAndWait {
            if (showing) removeInternal()
        }
        if (!completed) {
            Log.w(TAG, "overlay hide timed out")
        }
    }

    private fun addInternal() {
        if (showing) return
        view.removeAllViews()
        view.addView(buildMessage(OVERLAY_MESSAGE))
        try {
            wm.addView(view, coverLayoutParams())
            showing = true
        } catch (e: Exception) {
            showing = view.windowToken != null
            Log.w(TAG, "overlay add failed: ${e.message}")
        }
    }

    /**
     * 遮罩上的那行字。
     *
     * 左边距把文字推到提示图右侧的空白区，而不是压在图上——那是旧项目算好的位置，
     * 换一个数就盖住图标。
     */
    private fun buildMessage(message: String): TextView {
        val density = view.resources.displayMetrics.density
        val textView = TextView(view.context).apply {
            text = message
            setTextSize(TypedValue.COMPLEX_UNIT_SP, OVERLAY_TEXT_SIZE_SP.toFloat())
            setTextColor(Color.parseColor(OVERLAY_TEXT_COLOR))
            gravity = Gravity.CENTER_VERTICAL
        }
        val params = LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.WRAP_CONTENT,
            LinearLayout.LayoutParams.MATCH_PARENT,
        )
        params.leftMargin = (OVERLAY_MARGIN_LEFT_DP * density).toInt()
        textView.layoutParams = params
        return textView
    }

    private fun coverLayoutParams(): WindowManager.LayoutParams = WindowManager.LayoutParams(
        WindowManager.LayoutParams.MATCH_PARENT,
        WindowManager.LayoutParams.MATCH_PARENT,
        WindowManager.LayoutParams.TYPE_SYSTEM_ERROR,
        WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
            WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN or
            WindowManager.LayoutParams.FLAG_FULLSCREEN,
        PixelFormat.OPAQUE,
    ).apply {
        gravity = Gravity.TOP or Gravity.START
        x = 0
        y = 0
    }

    private fun removeInternal() {
        if (!showing) return
        try {
            wm.removeView(view)
            showing = false
        } catch (e: Exception) {
            // 视图可能已被系统回收（服务重启/窗口管理器异常）。用 windowToken 区分：
            // 已脱离就复位；仍附着则保持 showing，提示不能浮到遮罩之上。
            val detached = view.windowToken == null
            showing = !detached
            if (!detached) Log.w(TAG, "overlay remove failed but view still attached", e)
        }
    }

    companion object {
        private const val OVERLAY_MESSAGE = "网络连接中，请稍后重试..."
        private const val OVERLAY_TEXT_SIZE_SP = 80
        private const val OVERLAY_TEXT_COLOR = "#d94f16"
        private const val OVERLAY_MARGIN_LEFT_DP = 600
        private const val TAG = "CoverOverlay"
    }
}
