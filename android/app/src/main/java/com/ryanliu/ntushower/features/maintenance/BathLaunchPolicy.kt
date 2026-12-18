package com.ryanliu.ntushower.features.maintenance

/** 浴室 App 启动入口选择。 */
object BathLaunchPolicy {

    /**
     * 进程不存在时必须执行完整 LAUNCHER 入口：主界面 `BathMainActivity` 依赖已完成初始化的
     * 进程，进程已终止时 `am start` 虽返回成功，界面不会出现。名单待生效同样需要完整入口
     * （名单只在启动时读取）。进程存活且无待办时才走主界面快速入口。
     */
    fun useFullLaunch(processAlive: Boolean, fullLaunchPending: Boolean): Boolean = !processAlive || fullLaunchPending

    /**
     * 从 Android 4.4 `toolbox ps` 的默认输出判断主进程是否存在。
     *
     * 默认列为 `USER PID PPID VSIZE RSS WCHAN PC STATE NAME`，命令名从第 9 列开始。
     * 不能在整行里搜索包名：`grep com.datalook.bath` 自身的参数也包含它。只比较命令名
     * 首列，同时排除 `com.datalook.bath:push` 这类子进程——子进程存在不代表主界面已初始化。
     */
    fun isMainProcessRunning(psOutput: String, packageName: String): Boolean = psOutput.lineSequence().any { line ->
        val columns = line.trim().split(PS_COLUMN_SEPARATOR)
        columns.size > NAME_COLUMN_INDEX && columns[NAME_COLUMN_INDEX] == packageName
    }

    private const val NAME_COLUMN_INDEX = 8
    private val PS_COLUMN_SEPARATOR = Regex("\\s+")
}
