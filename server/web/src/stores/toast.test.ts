import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useToastStore } from './toast'

beforeEach(() => {
  setActivePinia(createPinia())
  vi.useFakeTimers()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('通知口径', () => {
  it('异常统一为「失败 · 说明」', () => {
    const toast = useToastStore()
    toast.showError(new Error('网络中断'))
    expect(toast.items[0]).toMatchObject({ kind: 'error', message: '失败 · 网络中断' })
  })

  it('本端校验失败统一加前缀', () => {
    const toast = useToastStore()
    toast.showFailure('请填写学号')
    expect(toast.items[0]).toMatchObject({ kind: 'error', message: '失败 · 请填写学号' })
  })

  it('最多保留四条，手动关闭会清除对应定时', () => {
    const toast = useToastStore()
    for (let i = 0; i < 5; i += 1) toast.show(`消息 ${i}`)
    expect(toast.items).toHaveLength(4)
    expect(toast.items[0]?.message).toBe('消息 1')

    const id = toast.items[0]!.id
    toast.dismiss(id)
    expect(toast.items.some((item) => item.id === id)).toBe(false)
    expect(() => toast.dismiss(id)).not.toThrow()
  })

  it('悬停暂停计时，移出后按剩余时间自动关闭', () => {
    const toast = useToastStore()
    toast.show('待关闭')
    const id = toast.items[0]!.id

    vi.advanceTimersByTime(1000)
    toast.pause(id)
    vi.advanceTimersByTime(10_000)
    expect(toast.items).toHaveLength(1)

    toast.resume(id)
    vi.advanceTimersByTime(2999)
    expect(toast.items).toHaveLength(1)
    vi.advanceTimersByTime(1)
    expect(toast.items).toHaveLength(0)

    expect(() => toast.pause(id)).not.toThrow()
    expect(() => toast.resume(id)).not.toThrow()
  })
})
