import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useDevicesStore } from './devices'

const mocks = vi.hoisted(() => ({
  devices: vi.fn(),
  deviceRuntime: vi.fn(),
}))

vi.mock('@/api', () => ({ api: mocks }))

const LIST = [
  { device_id: 'dev-a1', name: '一楼', online: false, retired: false, actions: [] },
  { device_id: 'dev-b2', name: '二楼', online: false, retired: false, actions: [] },
]

beforeEach(() => {
  setActivePinia(createPinia())
  vi.clearAllMocks()
  mocks.devices.mockResolvedValue(LIST)
})

describe('运维档案装载', () => {
  it('单台失败时保留成功设备并记录失败', async () => {
    mocks.deviceRuntime.mockImplementation((deviceId: string) =>
      deviceId === 'dev-a1'
        ? Promise.resolve({ device_id: 'dev-a1', name: '一楼' })
        : Promise.reject(new Error('boom')),
    )
    const store = useDevicesStore()
    store.devices = LIST
    const ok = await store.refreshRuntime()
    expect(ok).toBe(false)
    expect(store.runtime).toEqual([{ device_id: 'dev-a1', name: '一楼' }])
    expect(store.runtimeStatus).toBe('ready')
    expect(store.runtimeFailures).toHaveLength(1)
    expect(store.runtimeFailures[0]?.device_id).toBe('dev-b2')
  })

  it('全部未授权时清空档案并按完成处理', async () => {
    mocks.deviceRuntime.mockRejectedValue({ status: 401 })
    const store = useDevicesStore()
    store.devices = LIST
    const ok = await store.refreshRuntime()
    expect(ok).toBe(false)
    expect(store.runtime).toEqual([])
    expect(store.runtimeStatus).toBe('ready')
    expect(store.runtimeFailures).toEqual([])
  })

  it('显式设备列表为空时不发起档案请求', async () => {
    const store = useDevicesStore()
    store.devices = LIST
    const ok = await store.refreshRuntime([])
    expect(ok).toBe(true)
    expect(mocks.deviceRuntime).not.toHaveBeenCalled()
    expect(store.runtime).toEqual([])
    expect(store.runtimeStatus).toBe('ready')
  })
})
