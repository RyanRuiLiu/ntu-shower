import { describe, expect, it } from 'vitest'
import { ApiError, statusOf } from './client'

describe('HTTP 状态码读取', () => {
  it('ApiError 与普通状态对象都能读出数值状态', () => {
    expect(statusOf(new ApiError(404, '不存在'))).toBe(404)
    expect(statusOf({ status: 401 })).toBe(401)
  })

  it('缺状态或非数值状态返回 undefined', () => {
    expect(statusOf(null)).toBeUndefined()
    expect(statusOf(new Error('网络中断'))).toBeUndefined()
    expect(statusOf({ status: '401' })).toBeUndefined()
  })
})
