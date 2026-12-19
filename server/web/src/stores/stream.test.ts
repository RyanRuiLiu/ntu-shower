import { flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useDoorsStore } from './doors'
import { useStreamStore } from './stream'

const mocks = vi.hoisted(() => ({
  devices: vi.fn(),
  doors: vi.fn(),
}))

vi.mock('@/api', () => ({ api: mocks }))

class FakeWebSocket {
  static instances: FakeWebSocket[] = []
  onopen: (() => void) | null = null
  onmessage: ((event: { data: string }) => void) | null = null
  onclose: (() => void) | null = null
  onerror: (() => void) | null = null

  constructor(url: string) {
    void url
    FakeWebSocket.instances.push(this)
  }
}

beforeEach(() => {
  vi.useFakeTimers()
  vi.clearAllMocks()
  FakeWebSocket.instances = []
  vi.stubGlobal('WebSocket', FakeWebSocket)
  setActivePinia(createPinia())
  mocks.devices.mockResolvedValue([
    { device_id: 'dev-a', name: '一楼', online: true, retired: false, actions: [] },
  ])
  mocks.doors.mockResolvedValue([])
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('实时通道同步', () => {
  it('首次连接不重复拉取，重连后重拉设备与喷头状态', async () => {
    const stream = useStreamStore()
    const doors = useDoorsStore()

    stream.start()
    expect(FakeWebSocket.instances).toHaveLength(1)
    FakeWebSocket.instances[0]!.onopen?.()
    await flushPromises()
    expect(mocks.devices).not.toHaveBeenCalled()
    expect(mocks.doors).not.toHaveBeenCalled()

    FakeWebSocket.instances[0]!.onclose?.()
    vi.advanceTimersByTime(3000)
    expect(FakeWebSocket.instances).toHaveLength(2)
    FakeWebSocket.instances[1]!.onopen?.()
    await flushPromises()
    expect(mocks.doors).toHaveBeenCalledTimes(1)
    expect(mocks.devices).toHaveBeenCalledTimes(1)
    expect(doors.doors).toEqual([])
  })
})
