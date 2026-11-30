/**
 * 界面检视的按键与注入通道。
 *
 * 取值是契约（OpenAPI 请求模型的闭集），文案与分组是本端的呈现；
 * `Record<UiKey, string>` 让服务端增删按键时这里编译期就报错，不会静默少按钮。
 */
import type { UiInputChannel, UiKey } from '@/api/types'

export const UI_KEY_LABELS: Record<UiKey, string> = {
  back: '返回',
  home: '主页',
  recents: '最近任务',
  notifications: '通知栏',
  dpad_up: '▲',
  dpad_down: '▼',
  dpad_left: '◀',
  dpad_right: '▶',
  dpad_center: '确认',
  enter: '回车',
  del: '删除',
}

export const UI_KEY_TITLES: Record<UiKey, string> = {
  back: '返回键',
  home: '主页键',
  recents: '最近任务',
  notifications: '下拉通知栏',
  dpad_up: '焦点上移',
  dpad_down: '焦点下移',
  dpad_left: '焦点左移',
  dpad_right: '焦点右移',
  dpad_center: '按下焦点控件',
  enter: '回车',
  del: '删除',
}

/** 工具条上的按键分组：全局导航 → 焦点导航 → 输入键。 */
export const UI_KEY_GROUPS: { title: string; keys: UiKey[] }[] = [
  { title: '全局导航', keys: ['home', 'back', 'recents', 'notifications'] },
  { title: '焦点导航', keys: ['dpad_up', 'dpad_down', 'dpad_left', 'dpad_right', 'dpad_center'] },
  { title: '输入', keys: ['enter', 'del'] },
]

export const INPUT_CHANNEL_LABELS: Record<UiInputChannel, { label: string; title: string }> = {
  clipboard: {
    label: '粘贴',
    title: '剪贴板粘贴：支持中文；同一字段第二次插入会多一个空格（ROM 行为）',
  },
  keys: {
    label: '按键',
    title: '按键注入：无多余空格问题，仅支持英文、数字与符号',
  },
}

/** 按键通道只走得通 ASCII：客户端先拦一次，别等设备端拒绝才看到原因。 */
export function isAsciiOnly(text: string): boolean {
  return !/[^\x20-\x7E]/.test(text)
}
