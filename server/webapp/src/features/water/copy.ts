/**
 * 水控板的状态词与操作文案：唯一出处，视图不得另写。
 *
 * 位义以现场实测为准（ADR-0015）：0x01 授权位、0x02 按钮位、0x04 出水位。
 * 正常状态只有 0x00/0x01/0x02/0x03/0x07；0x04–0x06 现场未出现、0x08–0x80 未定义。
 * 页面不把位名拼成状态，也不把水控板状态解释成会话状态。
 */
export const WATER_STATE = {
  closed: { label: '已关闭', title: '授权位、按钮位、出水位均为 0' },
  waitButton: { label: '待按电磁阀', title: '授权位已置；现场按一次电磁阀即出水' },
  waitAuth: { label: '待授权', title: '按钮位已置；先授权出水；此时按电磁阀只会关掉按钮位' },
  waitReset: {
    label: '待复位',
    title: '授权位与按钮位都已置，出水位未置；先按一次电磁阀关掉按钮位，再按一次出水',
  },
  flowing: { label: '出水', title: '授权位、按钮位、出水位同时存在，正在出水' },
  unverified: { label: '未验证状态', title: '现场未出现；按位直译，不映射为操作状态' },
  undefinedBits: { label: '未定义位', title: '出现未验证的高位；不映射为操作状态' },
  unknown: { label: '未读取', title: '还没有读到水控板状态' },
} as const

export const WATER_COPY = {
  authorize: '授权出水',
  cut: '断水',
  authorizeTitle: '置授权位，不建会话；不直接出水，现场按下电磁阀才出水',
  cutTitle: '清授权位与出水位，立即断水；不写浴室 App 会话，按钮位保留',
  authorizeDone: '已授权出水',
  authorizeWaitButton: '已授权出水；现场按下电磁阀才出水',
  authorizeWaitReset: '已授权出水；电磁阀按钮已开，需按两次电磁阀才出水',
  cutDone: '已断水',
  cutButtonOn: '已断水；电磁阀按钮仍开，现场再按一次才回到已关闭',
  notRead: '未读取',
  loading: '读取中…',
  failed: '读取失败',
  refreshing: '正在刷新水控板',
  refreshed: (count: number) => (count ? `已刷新 ${count} 块水控板` : '未找到水控板'),
} as const

/** 状态字节 → 状态标签；不把位名拼起来。 */
export function waterStatusText(status: number | null | undefined): string {
  if (!Number.isInteger(status)) return WATER_STATE.unknown.label
  const value = status as number
  if (value & ~0x07) return WATER_STATE.undefinedBits.label
  switch (value & 0x07) {
    case 0x00:
      return WATER_STATE.closed.label
    case 0x01:
      return WATER_STATE.waitButton.label
    case 0x02:
      return WATER_STATE.waitAuth.label
    case 0x03:
      return WATER_STATE.waitReset.label
    case 0x07:
      return WATER_STATE.flowing.label
    default:
      return WATER_STATE.unverified.label
  }
}

/** 状态字节 → 悬停说明；异常组合只写位事实，不编操作状态。 */
export function waterStatusTitle(status: number | null | undefined): string {
  if (!Number.isInteger(status)) return WATER_STATE.unknown.title
  const value = status as number
  if (value & ~0x07) return WATER_STATE.undefinedBits.title
  switch (value & 0x07) {
    case 0x00:
      return WATER_STATE.closed.title
    case 0x01:
      return WATER_STATE.waitButton.title
    case 0x02:
      return WATER_STATE.waitAuth.title
    case 0x03:
      return WATER_STATE.waitReset.title
    case 0x04:
      return '现场未出现；位事实：未授权、按钮未开、正在出水'
    case 0x05:
      return '现场未出现；位事实：已授权、按钮未开、正在出水'
    case 0x06:
      return '现场未出现；位事实：未授权、按钮已开、正在出水'
    default:
      return WATER_STATE.flowing.title
  }
}

/** 授权出水只在没有授权位时可用；已授权时重复操作会重置授权计时。 */
export function canAuthorize(status: number | null | undefined): boolean {
  if (!Number.isInteger(status)) return false
  const value = status as number
  if (value & ~0x07) return false
  const low = value & 0x07
  return low === 0x00 || low === 0x02
}

/** 断水在有授权位或出水位时可用；未读取时保留可用，避免挡住紧急断水。 */
export function canCut(status: number | null | undefined): boolean {
  if (!Number.isInteger(status)) return true
  return ((status as number) & 0x05) !== 0
}

/**
 * 授权/断水完成后按设备回的状态挑结果文案；位义判断只在这份实现里。
 * 状态读不出（未读取/未定义位）时按"操作已受理"给基础文案。
 */
export function waterActionResult(action: 'open' | 'close', status: number | null | undefined): string {
  if (!Number.isInteger(status) || ((status as number) & ~0x07) !== 0) {
    return action === 'open' ? WATER_COPY.authorizeDone : WATER_COPY.cutDone
  }
  const low = (status as number) & 0x07
  if (action === 'open') {
    if (low === 0x01) return WATER_COPY.authorizeWaitButton
    if (low === 0x03) return WATER_COPY.authorizeWaitReset
    return WATER_COPY.authorizeDone
  }
  if (low === 0x02) return WATER_COPY.cutButtonOn
  return WATER_COPY.cutDone
}
