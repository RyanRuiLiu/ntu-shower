import { describe, expect, it } from 'vitest'
import type { DoorEventKind, TimeWindow, VoiceSegment } from '@/api/types'
import {
  buildVoiceRulePayload,
  readCertLines,
  readTimeWindows,
  type VoiceRuleForm,
} from './ruleForm'

const EVENT = 'door.opened' as DoorEventKind
const SEGMENT: VoiceSegment = { kind: 'pause', ms: 500 }

function form(overrides: Partial<VoiceRuleForm> = {}): VoiceRuleForm {
  return {
    scope: ['*'],
    certWildcard: false,
    certText: 'B1\nB2',
    selectedEvents: [EVENT],
    timeUnlimited: true,
    timeWindows: [],
    segments: [SEGMENT],
    volume: 50,
    enabled: true,
    ...overrides,
  }
}

describe('学号解析', () => {
  it('按空白与常见分隔符切分并去重', () => {
    expect(readCertLines('B1 B2，B1; B3、B4')).toEqual(['B1', 'B2', 'B3', 'B4'])
  })

  it('空输入得到空列表', () => {
    expect(readCertLines('  ')).toEqual([])
  })
})

describe('时段校验', () => {
  const valid: TimeWindow = { days: [1, 2], start: '08:00', end: '09:00' }

  it('不限时段返回空数组', () => {
    expect(readTimeWindows(true, [valid])).toEqual({ windows: [], error: null })
  })

  it('未添加时段', () => {
    expect(readTimeWindows(false, []).error).toBe('请至少添加一个时段，或勾选不限时段')
  })

  it('未选天', () => {
    expect(readTimeWindows(false, [{ ...valid, days: [] }]).error).toBe('每个时段至少选择一天')
  })

  it('缺开始或结束时刻', () => {
    expect(readTimeWindows(false, [{ ...valid, start: '' }]).error).toBe(
      '每个时段都要填写开始和结束时刻',
    )
    expect(readTimeWindows(false, [{ ...valid, end: '' }]).error).toBe(
      '每个时段都要填写开始和结束时刻',
    )
  })

  it('开始等于结束', () => {
    expect(readTimeWindows(false, [{ ...valid, end: '08:00' }]).error).toBe(
      '时段的开始和结束时刻不能相同',
    )
  })

  it('合法时段原样返回', () => {
    expect(readTimeWindows(false, [valid])).toEqual({ windows: [valid], error: null })
  })
})

describe('规则载荷', () => {
  it('全设备、固定学号映射为通配设备与学号列表', () => {
    const result = buildVoiceRulePayload(form())
    expect(result.error).toBeNull()
    expect(result.payload).toMatchObject({
      devices: ['*'],
      certs: ['B1', 'B2'],
      events: [EVENT],
      time_windows: [],
      segments: [SEGMENT],
      volume: 50,
      enabled: true,
      exempt_cert_nos: [],
    })
  })

  it('全部学号勾选后名单变为排除名单', () => {
    const result = buildVoiceRulePayload(form({ certWildcard: true, certText: 'B9' }))
    expect(result.payload).toMatchObject({ certs: ['*'], exempt_cert_nos: ['B9'] })
  })

  it('未选设备且未勾选全部设备', () => {
    expect(buildVoiceRulePayload(form({ scope: [] })).error).toBe('请选择设备（或勾选全部设备）')
  })

  it('未填学号', () => {
    expect(buildVoiceRulePayload(form({ certText: '' })).error).toBe('请填写学号（或勾选全部学号）')
  })

  it('未选事件', () => {
    expect(buildVoiceRulePayload(form({ selectedEvents: [] })).error).toBe('请勾选至少一个事件')
  })

  it('时段不合法时返回时段错误', () => {
    expect(
      buildVoiceRulePayload(
        form({ timeUnlimited: false, timeWindows: [{ days: [], start: '', end: '' }] }),
      ).error,
    ).toBe('每个时段至少选择一天')
  })

  it('未添加分段', () => {
    expect(buildVoiceRulePayload(form({ segments: [] })).error).toBe('请至少添加一个分段')
  })
})
