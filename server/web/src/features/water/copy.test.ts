import { describe, expect, it } from 'vitest'
import { canAuthorize, canCut, waterStatusText, waterStatusTitle } from './copy'

describe('水控板状态词', () => {
  it('已知位组合给出固定标签与说明', () => {
    expect(waterStatusText(0)).toBe('已关闭')
    expect(waterStatusText(1)).toBe('待按电磁阀')
    expect(waterStatusText(2)).toBe('待授权')
    expect(waterStatusText(3)).toBe('待复位')
    expect(waterStatusText(7)).toBe('出水')
    expect(waterStatusTitle(0)).toBe('授权位、按钮位、出水位均为 0')
    expect(waterStatusTitle(7)).toBe('授权位、按钮位、出水位同时存在，正在出水')
  })

  it('未验证组合只给位事实，高位与缺值各有词', () => {
    expect(waterStatusText(4)).toBe('未验证状态')
    expect(waterStatusTitle(4)).toBe('现场未出现；位事实：未授权、按钮未开、正在出水')
    expect(waterStatusTitle(5)).toBe('现场未出现；位事实：已授权、按钮未开、正在出水')
    expect(waterStatusTitle(6)).toBe('现场未出现；位事实：未授权、按钮已开、正在出水')
    expect(waterStatusText(8)).toBe('未定义位')
    expect(waterStatusTitle(null)).toBe('还没有读到水控板状态')
  })
})

describe('水控操作可用性', () => {
  it('未读取时两个操作都保留可用', () => {
    expect(canAuthorize(undefined)).toBe(true)
    expect(canAuthorize(null)).toBe(true)
    expect(canCut(undefined)).toBe(true)
    expect(canCut(null)).toBe(true)
  })

  it('已读取时按位义判定', () => {
    expect(canAuthorize(0x00)).toBe(true)
    expect(canAuthorize(0x02)).toBe(true)
    expect(canAuthorize(0x01)).toBe(false)
    expect(canAuthorize(0x03)).toBe(false)
    expect(canCut(0x01)).toBe(true)
    expect(canCut(0x00)).toBe(false)
  })
})
