import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, client, onUnauthorized, statusOf, unwrap } from './client'

afterEach(() => {
  vi.unstubAllGlobals()
})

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

describe('unwrap', () => {
  it('成功响应返回数据，包括 204 的空值', async () => {
    await expect(
      unwrap(
        Promise.resolve({ data: { ok: true }, response: new Response(null, { status: 200 }) }),
      ),
    ).resolves.toEqual({ ok: true })
    await expect(
      unwrap(Promise.resolve({ data: null, response: new Response(null, { status: 204 }) })),
    ).resolves.toBeNull()
  })

  it('错误优先使用 detail，其次 title，最后回退 HTTP 状态', async () => {
    const response = new Response(null, { status: 400 })
    await expect(
      unwrap(Promise.resolve({ error: { detail: '具体原因', title: '标题' }, response })),
    ).rejects.toMatchObject({ status: 400, message: '具体原因' })
    await expect(unwrap(Promise.resolve({ error: { title: '标题' }, response }))).rejects.toThrow(
      '标题',
    )
    await expect(unwrap(Promise.resolve({ response }))).rejects.toThrow('HTTP 400')
  })
})

describe('统一 fetch 包装', () => {
  it('401 触发会话过期回调，Date 头用于校准且非法日期被忽略', async () => {
    const unauthorized = vi.fn()
    onUnauthorized(unauthorized)
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response(null, { status: 401 }))
      .mockResolvedValueOnce(new Response(null, { status: 200, headers: { date: 'bad-date' } }))
    vi.stubGlobal('fetch', fetchMock)

    const options = { baseUrl: 'http://localhost' }
    await client.GET('/api/v1/doors', options)
    await client.GET('/healthz', options)

    expect(unauthorized).toHaveBeenCalledTimes(1)
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })
})
