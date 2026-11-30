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
})
