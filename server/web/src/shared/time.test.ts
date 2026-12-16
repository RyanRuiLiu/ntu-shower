/** 时间格式化的钉死用例：占位符口径与分钟/秒的进位。 */
import { describe, expect, it } from 'vitest'

import {
  deviceNowMs,
  fmtDateTime,
  fmtDuration,
  fmtFullDateTime,
  fmtSkew,
  fmtTime,
  fmtUptime,
} from './time'

describe('fmtTime / fmtDateTime / fmtFullDateTime', () => {
  it('按本地时区取段；缺值与非法值给占位符', () => {
    // Date 解析无时区后缀的串按本地时区，各机器结果一致地取字段
    const at = new Date(2026, 10, 30, 2, 5, 9).getTime()
    expect(fmtTime(at)).toBe('02:05:09')
    expect(fmtDateTime(at)).toBe('11-30 02:05:09')
    expect(fmtFullDateTime('2026-11-30T02:05:09')).toBe('2026-11-30 02:05:09')
    expect(fmtTime(null)).toBe('—')
    expect(fmtFullDateTime('')).toBe('—')
    expect(fmtFullDateTime('not-a-date')).toBe('—')
  })
})

describe('fmtDuration', () => {
  it('秒与分的分界；负值与非有限值归零', () => {
    expect(fmtDuration(0)).toBe('0s')
    expect(fmtDuration(45)).toBe('45s')
    expect(fmtDuration(60)).toBe('1m00s')
    expect(fmtDuration(150)).toBe('2m30s')
    expect(fmtDuration(-3)).toBe('0s')
    expect(fmtDuration(Number.NaN)).toBe('0s')
  })
})

describe('fmtUptime / deviceNowMs / fmtSkew', () => {
  it('按天、小时、分钟选择运行时长单位，非法起点给占位符', () => {
    const now = Date.parse('2026-11-30T12:00:00')
    expect(fmtUptime(new Date(now - 45_000).toISOString(), now)).toBe('0 分')
    expect(fmtUptime(new Date(now - 3_660_000).toISOString(), now)).toBe('1 小时 1 分')
    expect(fmtUptime(new Date(now - 90_000_000).toISOString(), now)).toBe('1 天 1 小时')
    expect(fmtUptime('bad-date', now)).toBe('—')
    expect(fmtUptime(new Date(now + 60_000).toISOString(), now)).toBe('0 分')
  })

  it('设备此刻等于服务端此刻减钟差', () => {
    expect(deviceNowMs(12, 100_000)).toBe(88_000)
    expect(deviceNowMs(null, 100_000)).toBe(100_000)
  })

  it('钟差按快、慢与小时粒度给出人读说明', () => {
    expect(fmtSkew(0.4)).toBe('准')
    expect(fmtSkew(6)).toBe('慢 6 秒')
    expect(fmtSkew(-90)).toBe('快 1 分 30 秒')
    expect(fmtSkew(3661)).toBe('慢 1 小时 1 分')
  })
})
