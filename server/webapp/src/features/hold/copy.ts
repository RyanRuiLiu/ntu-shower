/**
 * 今晚延长服务的界面文案。产品专有词「今晚延长服务」；状态词与
 * ADR-0025 词表一致，只在「尚未施加 / 生效中 / 未在延长中」之间选。
 * 同一状态在状态行与结果区只使用这里的同一句话，避免措辞分叉。
 */
export const HOLD_COPY = {
  reading: '今晚延长服务：读取中…',
  none: '今晚延长服务：未设置',
  failed: '今晚延长服务：状态读取失败',
  statusReadFailed: '今晚延长服务状态读取失败',
  notSelected: '今晚延长服务：未选择设备',
  setting: '正在设置今晚延长服务…',
  resuming: '正在恢复常规电源计划…',
  applied: (source: string, resumeAt: string, deadline: string, offline: string) =>
    `今晚延长服务：生效中（${source}）· 恢复时刻 ${resumeAt} · MCU 布防截止 ${deadline}${offline}`,
  arming: (source: string, offline: string) => `今晚延长服务：尚未施加（${source}）· 布防已写入，拨钟未完成${offline}`,
  pending: (source: string, offline: string) => `今晚延长服务：尚未施加（${source}）${offline}`,
  buttonApplied: '生效中',
  buttonPending: '尚未施加',
  buttonNone: '今晚延长服务',
  buttonResume: '恢复计划',
  confirmExisting: (state: string) =>
    `该设备当前处于今晚延长服务中（${state === 'applied' ? '生效中' : '尚未施加'}）。`
    + '本次点击是幂等操作，不会新增一晚；如需恢复请用「恢复计划」。是否继续？',
  confirmOnline:
    '今晚延长服务？设备钟将被拨快并清空在场会话：名单内的学生自动重分配回原喷头，'
    + '其他人需要重新进入；恢复常规电源计划在恢复时刻（午夜后 10 分钟）且无人占用后自动进行。'
    + '若今晚的关机时刻已过，本次延长作用于明晚。',
  confirmOffline:
    '设备当前离线或已关机。今晚延长服务只能先建立意图，待设备回连后的触发窗'
    + '（关机前 10 分钟）生效；若今晚的关机时刻已过，本次延长作用于明晚。无法立即开机。是否继续？',
  resultApplied: '今晚延长服务：生效中 · 本次点击未改变状态',
  resultArming: '今晚延长服务尚未施加 · 布防已写入，拨钟未完成',
  resultPending: '今晚延长服务尚未施加 · 将在关机前的触发窗内生效',
  resultOffline: ' · 设备离线，无法立即开机',
  source: (manual: boolean) => (manual ? '手动' : '自动'),
  offlineSuffix: ' · 设备离线',
  resumeOutcome: {
    resumed: '已完成 · 已恢复常规电源计划',
    cancelled: '已完成 · 已取消尚未施加的今晚延长服务',
    'not-holding': '当前未在延长中，无需恢复',
  } as Record<string, string>,
  lock: '今晚延长服务已建立（含尚未施加）：不能修改时间或重启；先恢复计划，无法恢复时用调试终端执行。',
}
