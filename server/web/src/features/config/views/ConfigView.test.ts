import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ConfigView from './ConfigView.vue'
import { useDevicesStore } from '@/stores/devices'

const mocks = vi.hoisted(() => ({
  configSpec: vi.fn(),
  globalConfig: vi.fn(),
}))

vi.mock('@/api', () => ({ api: mocks }))

beforeEach(() => {
  localStorage.clear()
  vi.clearAllMocks()
  setActivePinia(createPinia())
  const devices = useDevicesStore()
  devices.devices = [
    { device_id: 'dev-1', name: '一楼', online: true, retired: false, actions: [] },
  ]
  devices.deviceId = 'dev-1'
  mocks.configSpec.mockResolvedValue({
    sections: [
      { key: 'a', title: 'A 区' },
      { key: 'b', title: 'B 区' },
    ],
    groups: [{ key: 'group-a', title: 'A 组', section: 'a' }],
    specs: [
      {
        key: 'sample_key',
        kind: 'int',
        scope: 'server',
        default: 60,
        title: '样例键',
        description: '',
        minimum: 1,
        maximum: 600,
        unit: '秒',
        choices: null,
        group: 'group-a',
      },
    ],
  })
  mocks.globalConfig.mockResolvedValue({ revision: 1, config: { sample_key: 60 } })
})

describe('配置页分区渲染', () => {
  it('多个分区只在 DOM 中渲染一份控件，不产生重复 id', async () => {
    const wrapper = mount(ConfigView)
    await flushPromises()

    expect(wrapper.findAll('[id="cfg-sample_key"]')).toHaveLength(1)
  })
})
