/** 时间格式化的钉死用例：占位符口径与分钟/秒的进位。 */
import { describe, expect, it } from 'vitest'

import { fmtDateTime, fmtDuration, fmtFullDateTime, fmtTime } from './time'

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
