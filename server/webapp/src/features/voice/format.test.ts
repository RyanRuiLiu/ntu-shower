/** 呈现换算的钉死用例：单位分界与最小可读值。 */
import { describe, expect, it } from 'vitest'

import { fmtMs, fmtSize } from './format'

describe('fmtMs', () => {
  it('一秒内用毫秒，及以上用一位小数秒', () => {
    expect(fmtMs(0)).toBe('0 毫秒')
    expect(fmtMs(999)).toBe('999 毫秒')
    expect(fmtMs(1000)).toBe('1.0 秒')
    expect(fmtMs(1500)).toBe('1.5 秒')
    expect(fmtMs(null)).toBe('0 毫秒')
  })
})

describe('fmtSize', () => {
  it('一 MiB 内用 KiB 且至少 1，以上用一位小数 MiB', () => {
    expect(fmtSize(0)).toBe('1 KiB')
    expect(fmtSize(512)).toBe('1 KiB')
    expect(fmtSize(2048)).toBe('2 KiB')
    expect(fmtSize(1024 * 1024)).toBe('1.0 MiB')
    expect(fmtSize(1536 * 1024)).toBe('1.5 MiB')
    expect(fmtSize(undefined)).toBe('1 KiB')
  })
})
