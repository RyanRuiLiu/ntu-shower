import type { DoorEventKind, TimeWindow, VoiceSegment } from '@/api/types'
import type { VoiceRulePayload } from '@/api'

/** 语音规则表单的可序列化状态。 */
export interface VoiceRuleForm {
  scope: string[]
  certWildcard: boolean
  certText: string
  selectedEvents: DoorEventKind[]
  timeUnlimited: boolean
  timeWindows: TimeWindow[]
  segments: VoiceSegment[]
  volume: number | null
  enabled: boolean
}

/** 学号框按空白与常见分隔符切分（「一行一个」是主形状，贴进逗号分隔也能认）。 */
export function readCertLines(text: string): string[] {
  const seen = new Set<string>()
  const lines: string[] = []
  for (const raw of text.split(/[\s,，;；、]+/)) {
    const item = raw.trim()
    if (item && !seen.has(item)) {
      seen.add(item)
      lines.push(item)
    }
  }
  return lines
}

/** 时段校验：不限时段返回空数组；否则每个时段必须选天、填起止且不得相同。 */
export function readTimeWindows(
  timeUnlimited: boolean,
  windows: TimeWindow[],
): { windows: TimeWindow[]; error: string | null } {
  if (timeUnlimited) return { windows: [], error: null }
  if (windows.length === 0) return { windows: [], error: '请至少添加一个时段，或勾选不限时段' }
  for (const window of windows) {
    if (window.days.length === 0) return { windows: [], error: '每个时段至少选择一天' }
    if (!window.start || !window.end)
      return { windows: [], error: '每个时段都要填写开始和结束时刻' }
    if (window.start === window.end) return { windows: [], error: '时段的开始和结束时刻不能相同' }
  }
  return { windows, error: null }
}

/** 表单 → 提交载荷；校验失败返回一句可直接展示的中文原因。 */
export function buildVoiceRulePayload(
  form: VoiceRuleForm,
): { payload: VoiceRulePayload; error: null } | { payload: null; error: string } {
  const deviceIds = form.scope.filter((item) => item !== '*')
  const wildcard = form.scope.includes('*')
  const certs = form.certWildcard ? ['*'] : readCertLines(form.certText)
  const exempt = form.certWildcard ? readCertLines(form.certText) : []
  if (!wildcard && deviceIds.length === 0)
    return { payload: null, error: '请选择设备（或勾选全部设备）' }
  if (certs.length === 0) return { payload: null, error: '请填写学号（或勾选全部学号）' }
  if (form.selectedEvents.length === 0) return { payload: null, error: '请勾选至少一个事件' }
  const time = readTimeWindows(form.timeUnlimited, form.timeWindows)
  if (time.error) return { payload: null, error: time.error }
  if (form.segments.length === 0) return { payload: null, error: '请至少添加一个分段' }
  return {
    payload: {
      devices: wildcard ? ['*'] : deviceIds,
      certs,
      events: form.selectedEvents,
      time_windows: time.windows,
      segments: form.segments.map((item) => ({ ...item })),
      volume: Number(form.volume),
      enabled: form.enabled,
      exempt_cert_nos: exempt,
    },
    error: null,
  }
}
