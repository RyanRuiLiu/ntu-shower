import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import DeviceInfoPanel from './DeviceInfoPanel.vue'
import { useDevicesStore } from '@/stores/devices'

const NOW = new Date('2026-11-30T00:00:00Z')

beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(NOW)
  localStorage.clear()
  setActivePinia(createPinia())
  const store = useDevicesStore()
  store.devices = [{ device_id: 'dev-1', name: '一楼', online: true, retired: false, actions: [] }]
  store.deviceId = 'dev-1'
  store.runtime = [
    {
      device_id: 'dev-1',
      name: '一楼',
      online: true,
      retired: false,
      trusted: true,
      app_version: '0.8.21',
      version_code: 1,
      os_version: '4.4.4',
      capabilities: [],
      last_seen_at: '2026-11-30T00:00:00Z',
      last_ip: '127.0.0.1',
      booted_at: '2026-11-30T00:00:00Z',
      clock_skew_s: 0,
      auto_close_time: '',
      auto_open_time: '',
      zone_offset_minutes: null,
      facts_at: '2026-11-30T00:00:00Z',
      sort_order: 0,
    },
  ]
})

afterEach(() => {
  vi.useRealTimers()
})

describe('设备信息浮层计时', () => {
  it('已运行时间随共享服务端时钟重算', async () => {
    const wrapper = mount(DeviceInfoPanel)
    expect(wrapper.text()).toContain('0 分')

    await vi.advanceTimersByTimeAsync(61_000)

    expect(wrapper.text()).toContain('1 分')
    wrapper.unmount()
  })
})
