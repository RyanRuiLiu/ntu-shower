"""设备命令动作名与执行通道的唯一登记处。

动作命名规则为 `<对象>.<动作>`：对象为被操作资源（session 会话、camera 摄像头、
water 水控板、screen 屏幕、device 设备、app 本程序、bath 浴室 APP、clock 设备时钟、
power 电源计划、freelist 免费名单、bridge 调试桥、ui 界面），不使用代码模块或用途作为对象名。
HTTP 路径遵循同一命名规则：集合使用复数且不含动词，对单个资源执行操作使用
`<资源>/<动词>`，修改档案使用带字段的 PATCH。
动作名与设备端 transport/SupportedActions.kt 由 tests/test_action_names.py 对账。
"""

# ── 淋浴会话 ──
# 无障碍服务驱动浴室 APP 完成流程，经设备端串行队列执行：界面操作并发会让节点
# 定位互相错位。分配与结算要求项目权限 session:write；释放要求独立权限 session:release。

SESSION_ASSIGN = "session.assign"
"""分配：把学号凭证分配到某个喷头。喷头须空闲，同一学号不能有进行中的会话。"""

SESSION_SETTLE = "session.settle"
"""结算：结束该学号在该设备上的进行中会话。"""

SESSION_RELEASE = "session.release"
"""释放：将指定喷头的提前 closeTime 写入浴室数据库，由浴室 App 超时分支结算或清库。

仅适用于服务端派生为 paused 或 waiting（bathTime=0）且通过完整前置校验的喷头；
设备端确认数据库行恢复空闲后返回 ok；命令到期仍未确认时保留提前的 closeTime 并返回
失败，后续设备恢复时仍可能自动结算。"""

CAMERA_CAPTURE = "camera.capture"
"""拍照：抓取一次现场画面，结果在 data.image_base64。

动作对象是摄像头硬件而非会话，因此不挂在 session 名下。
"""

# ── 水控板直控 ──
# 设备端读取浴室 App 的 data.xml（waterList 与 BathControlPosno）解析板 IP、端口、起始喷头编号与
# 喷头数，直连板卡 TCP 4001。**不建会话、不写浴室 App 数据库、不读写 App 的会话状态**：
# 这是与 session.assign/settle 并列的另一条通路，边界在 UI 上分开显示。
#
# 板卡自报喷头数（F4 B1）可能为 24（2F、5F、6F 实测），但 waterList 的 nozzlenumber
# 才是本机使用的喷头数（7）；控制与状态仅取 waterList 的前 N 个喷头，F4 B1 仅用于页面展示。

WATER_OPEN = "water.open"
"""授权出水：params.door_no 为逻辑喷头号。

设备端按 waterList 的 startnumber 换算为板内喷头编号，向板卡发送 F4 B2（0xAA）。
**它只置授权位 0x01，不直接出水**；0x02 是按钮位（现场电磁阀），0x04 是出水位，
只有现场按下电磁阀才会出现。实测空闲喷头从 0x00 变 0x01，淋浴时长仍为 0。
只发一次、读 3 秒超时；失败不自动补断水，由调用方显式发 water.close。
"""

WATER_CLOSE = "water.close"
"""断水：params.door_no 为逻辑喷头号；向板子发 F4 B2（0x00）。

实测清除授权位 0x01 与出水位 0x04；按钮位 0x02 不清除，需现场再次按下。"""

WATER_STATUS = "water.status"
"""读水控板信息：对设备 waterList 里的每块板发 F4 B1（板配置）与 F4 B3（状态）。

结果 data.boards 每项含 waterList 的板信息、F4 B1 的 door_num/bath_min、以及只取
waterList.nozzlenumber 条的 doors（status、bath_s、allopen_s）。板卡多出的喷头不返回，
不做隐式合并。"""

# ── 设备自身 ──
# 即时执行，不经过调度队列：重启与卸载会终止 agent 进程，进入队列没有意义。
# 三者都是管理面动作，设备须已信任在线，结果记入 command_audit。

SCREEN_CAPTURE = "screen.capture"
"""截屏：抓取设备屏幕（含浴室 APP 界面），结果在 data.image_base64。

走 screenrecord 加 MediaCodec 解码首帧：本机 framebuffer 与 screencap 取不到
画面（硬件合成器直出）。
"""

DEVICE_EXEC = "device.exec"
"""执行：在设备上运行一条 root shell 命令，结果在 data.output 与 data.exit_code。"""

DEVICE_LOG_TAIL = "device.log_tail"
"""读设备日志尾部：params.kind 取 device / crash / ota，params.lines 为要取的行数。

结果在 data.content / present / size_bytes / lines / truncated。与 `device.exec` 分开
是因为它只读、固定路径、有行数与字节上限，管理台不需要为此拼 shell 命令。
"""

DEVICE_REBOOT = "device.reboot"
"""重启整机。设备重启后 agent 随之重来，会话与喷头现态由重连后的全貌帧重建。

先回报再动作：与 [APP_RESTART] 同理，命令本身会中断回报通路。
"""

# ── 本程序 ──
# [APP_RESTART] 重启的是**我们这个程序**（agent 进程），不是设备也不是浴室 APP，
# 所以对象是 app 而不是 device——`device.reboot` 才是整机重启，两者不能混用一个对象。

APP_RESTART = "app.restart"
"""重启 NTU Shower 进程（不重启整机，也不重启浴室 APP）。先回报结果再执行动作：命令会终止本进程。"""

# ── 浴室 App ──
# 强停与冷启动由 root shell 完成，即时执行。过程会中断进行中的会话，网页端有确认。

BATH_RESTART = "bath.restart"
"""重启浴室 App（com.datalook.bath）：先强制停止再冷启动。

排障用途；延长服务流程已改用 power.schedule 直接写入 MCU，不再依赖重启来重新读取计划。
"""

CLOCK_SET = "clock.set"
"""设置设备系统时钟。

params.datetime 为设备本地墙钟时间（YYYY-MM-DD HH:MM:SS）；params.rearm（默认 true）控制写钟后
是否按电源计划重布 MCU——写钟与重布必须成对，钟面调整后 MCU 中的截止时刻会随真实时间发生漂移
（见 docs/device-poweroff.md），仅电源计划的 hold 施加传 false（它自行管理布防：一次布防承担整晚，
见 power 域）。

触发者有三个：网页端手动（设备页「校正时间」）、服务端自动校时（`time_sync_enabled`）、
电源计划的 hold 施加与恢复。设备端执行见 TimeSync.setWallClock。
"""

POWER_SCHEDULE = "power.schedule"
"""重布设备定时开关机（/dev/McuCom，ioctl 0xA1，见 docs/device-poweroff.md）。

params.off_at 与 params.on_at 是设备**表盘上**的目标时刻（HH:MM）：off_at 是断电
时刻，on_at 是断电之后到上电的时刻；params.off_day_offset 把断电目标顺延相应天数
（0 = 下一个该时刻，1 = 明天同一时刻——hold 整夜覆盖布防传 1）；设备端用自己的钟
换算成相对延时（分钟粒度）写入 MCU。行为要点全部来自受控实验
（docs/device-poweroff.md 的 2026-11-21 实验节）与实测：

- 延时是相对时长，**截止判定使用实时钟**——时钟被调整至超过已布防的截止时刻即立即断电，
  回拨则等量推迟。写钟之前必须先布防（power 域 hold 施加的顺序由此而来）。
- 最后写入唯一生效（更长/更短截止均生效，§12 A/B/D）；enable 固定 3
  （关机+开机都使能），不作为参数暴露——enable=0 连清晨上电一起失效，禁用。
- 0 延时没有立即断电语义（写入后约 3-4 分钟才断，§12 C），任何路径不写 0。
- MCU 只吃分钟，秒被截断；参数在 HTTP 边界即拦格式，不发给设备。
"""

# ── 免费名单（freelist）──
# 浴室 App 读的那份文件：一行一个学号，名单里的人不收费。对象名取 freelist 而不是
# free_list：**对象必须是单个全小写字母词**（`test_actions_follow_the_object_dot_action_form`），
# 而下划线只允许出现在动作那一半。
#
# **路径不在协议里**——它登记在设备端的 AppConfig，服务端只给内容。给得了路径就等于把
# "写哪个文件"交给对端，而这个动作的安全性正来自"只有那一个文件可写"。
#
# 读写都是即时完成的短操作，不动界面、不进自动化队列，所以归维护通道。

FREELIST_READ = "freelist.read"
"""读免费名单：取回文件原文，结果在 data.content。

原样进出，不在设备端解析：行尾与分行是服务端的事，两端各拆一次必然分叉。
"""

FREELIST_WRITE = "freelist.write"
"""写入免费名单：params.content 是文件原文，完整替换。

**空内容是合法内容**——名单为空表示无人获得免费资格，因此不因空内容而拒绝；缺少该参数
才是请求本身不成立。
"""

# ── 调试通道 ──
# 设备端启动 adbd，服务端在 443 上透传真实 ADB。开桥返回一次性 nonce 供设备
# 认证端口归属；每次开桥递增世代号，旧 TCP 客户端被断开。

BRIDGE_OPEN = "bridge.open"
"""开桥：在设备上启动 adbd，配合服务端在 443 上透传真实 ADB。"""

BRIDGE_CLOSE = "bridge.close"
"""关桥：停止 adbd 并回收端口。"""

# ── 设备界面 ──
# 各动作的后端按动作固定，不由调用方选路（ui.input 的 channel 除外）：
# touch/key 走 root shell（设备无坐标手势能力，见下方运行时约束）；
# dump 走无障碍（shell 侧 uiautomator dump 会接管系统无障碍会话，不采用）；
# input 由调用方在两条并列通路中显式选择。无障碍整体失效时，shell 组照常工作。

UI_DUMP = "ui.dump"
"""读界面树：导出当前窗口的节点树，结果在 data.xml，格式与 uiautomator dump 一致。

bounds 为 [left,top][right,bottom]，index 是同级中的序号而非全树序号；需要稳定
定位时用 resource-id 在调用方一侧重新匹配，不使用遍历序号（随界面变化错位）。
节点上限由设备端固定（CommandScheduler.UI_DUMP_MAX_NODES），达到即停止遍历。
"""

UI_TOUCH = "ui.touch"
"""触摸：点击给 x 与 y；滑动再给 to_x、to_y 与 duration_ms。

定位先经 ui.dump 读节点树，由元素的 bounds 求中心点，不使用遍历序号。
"""

UI_KEY = "ui.key"
"""系统按键：back、home、recents、notifications、方向键组（dpad_*）、enter、del。

闭集，路由层以 422 挡下非法值，不发给设备。
"""

UI_INPUT = "ui.input"
"""输入文本到当前焦点控件：channel 二选一，无回落。

clipboard 走无障碍粘贴（支持中文；本 ROM 在同一字段第二次插入时会带出空格）；
keys 经 shell 注入（仅限 ASCII），非 ASCII 字符会被明确拒绝，不会被错误写入。
"""

#: 全部动作。新增动作必须登记于此，否则对账会漏。
ALL_ACTIONS: tuple[str, ...] = (
    SESSION_ASSIGN,
    SESSION_SETTLE,
    SESSION_RELEASE,
    CAMERA_CAPTURE,
    WATER_OPEN,
    WATER_CLOSE,
    WATER_STATUS,
    SCREEN_CAPTURE,
    DEVICE_EXEC,
    DEVICE_LOG_TAIL,
    DEVICE_REBOOT,
    APP_RESTART,
    BATH_RESTART,
    CLOCK_SET,
    POWER_SCHEDULE,
    FREELIST_READ,
    FREELIST_WRITE,
    BRIDGE_OPEN,
    BRIDGE_CLOSE,
    UI_DUMP,
    UI_TOUCH,
    UI_KEY,
    UI_INPUT,
)

# ── 执行通道 ──
# 设备端将命令分配至四条互不阻塞的路径（自动化队列、采集执行器、维护执行器、
# 水控板执行器），服务端按同一划分排队限流：同一通道内每台设备串行，跨通道并行。两侧划分必须
# 一致，否则服务端会拒绝设备实际支持的操作。

CHANNEL_AUTOMATION = "automation"
"""串行执行会话动作与界面操作：分配、结算、释放与全部 ui.* 动作。"""

CHANNEL_CAPTURE = "capture"
"""采集类操作：拍照与截屏；与自动化并行执行，单次较慢的截图不会阻塞操作序列。"""

CHANNEL_MAINTENANCE = "maintenance"
"""设备自身维护命令集合。

包含执行命令、读取日志、重启本程序、重启整机、重启浴室 APP、设置时钟、重布
定时开关机、读写免费名单。设备端即时执行，不进入调度队列；过期判定照常执行——超时的
维护命令同样不执行（clock.set、freelist.write 具有实际副作用）。"""

CHANNEL_WATER = "water"
"""水控板直接控制：读取板配置与状态、授权出水与断水；板卡 TCP 为独立执行路径，与界面自动化、采集、维护互不阻塞。"""

#: 动作 → 执行通道。每个动作恰好属于一个通道。
ACTION_CHANNELS: dict[str, str] = {
    SESSION_ASSIGN: CHANNEL_AUTOMATION,
    SESSION_SETTLE: CHANNEL_AUTOMATION,
    SESSION_RELEASE: CHANNEL_AUTOMATION,
    UI_TOUCH: CHANNEL_AUTOMATION,
    UI_KEY: CHANNEL_AUTOMATION,
    UI_INPUT: CHANNEL_AUTOMATION,
    UI_DUMP: CHANNEL_AUTOMATION,
    CAMERA_CAPTURE: CHANNEL_CAPTURE,
    SCREEN_CAPTURE: CHANNEL_CAPTURE,
    WATER_OPEN: CHANNEL_WATER,
    WATER_CLOSE: CHANNEL_WATER,
    WATER_STATUS: CHANNEL_WATER,
    DEVICE_EXEC: CHANNEL_MAINTENANCE,
    DEVICE_LOG_TAIL: CHANNEL_MAINTENANCE,
    DEVICE_REBOOT: CHANNEL_MAINTENANCE,
    APP_RESTART: CHANNEL_MAINTENANCE,
    BATH_RESTART: CHANNEL_MAINTENANCE,
    CLOCK_SET: CHANNEL_MAINTENANCE,
    POWER_SCHEDULE: CHANNEL_MAINTENANCE,
    FREELIST_READ: CHANNEL_MAINTENANCE,
    FREELIST_WRITE: CHANNEL_MAINTENANCE,
    BRIDGE_OPEN: CHANNEL_MAINTENANCE,
    BRIDGE_CLOSE: CHANNEL_MAINTENANCE,
}
