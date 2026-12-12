/** 命令结果呈现的钉死用例：状态词、前缀组句与问题文案。 */
import { describe, expect, it } from 'vitest'

import { outcomeText, problemText, statusLabel } from './outcome'
import { ApiError } from '@/api/client'

describe('statusLabel', () => {
  it('已知状态给中文，未知原样，空给未完成', () => {
    expect(statusLabel('ok')).toBe('成功')
    expect(statusLabel('rejected')).toBe('被拒')
    expect(statusLabel('weird')).toBe('weird')
    expect(statusLabel(null)).toBe('未完成')
    expect(statusLabel('')).toBe('未完成')
  })
})

describe('outcomeText', () => {
  it('有设备原文组句，没有只给前缀', () => {
    expect(outcomeText({ status: 'ok' })).toBe('已完成')
    expect(outcomeText({ status: 'ok', terminal_message: 'done' })).toBe('已完成 · done')
    expect(outcomeText({ status: 'rejected', terminal_message: 'occupied' })).toBe(
      '被拒 · occupied',
    )
    expect(outcomeText({ status: 'unknown' })).toBe('未完成')
  })
})

describe('problemText', () => {
  it('ApiError 直用其 message，其他值转字符串', () => {
    expect(problemText(new ApiError(422, '参数不合法'))).toBe('失败 · 参数不合法')
    expect(problemText('boom')).toBe('失败 · boom')
    expect(problemText(new Error('网络中断'))).toBe('失败 · 网络中断')
  })
})
