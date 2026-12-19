import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useDevicesStore } from '@/stores/devices'
import { useSessionStore } from '@/stores/session'
import DeviceBridgePanel from './DeviceBridgePanel.vue'
import DeviceCommandPanel from './DeviceCommandPanel.vue'
import DeviceLogPanel from './DeviceLogPanel.vue'

const mocks = vi.hoisted(() => ({
  deviceLogs: vi.fn(),
  deviceLogLive: vi.fn(),
  bridgeStatus: vi.fn(),
  bridgeOpen: vi.fn(),
  bridgeClose: vi.fn(),
  holdStatus: vi.fn(),
}))

vi.mock('@/api', () => ({ api: mocks }))

function setup(component: Parameters<typeof mount>[0], deviceId = 'dev-1'): VueWrapper {
  const pinia = createPinia()
  setActivePinia(pinia)
  useDevicesStore().deviceId = deviceId
  return mount(component, { global: { plugins: [pinia] } })
}

async function click(wrapper: VueWrapper, label: string) {
  const button = wrapper.findAll('button').find((item) => item.text().includes(label))
  expect(button, `没有找到按钮：${label}`).toBeTruthy()
  await button!.trigger('click')
  await flushPromises()
}

beforeEach(() => {
  localStorage.clear()
  vi.clearAllMocks()
})

describe('设备日志面板', () => {
  it('进入时提示尚未读取，不自动请求', () => {
    const wrapper = setup(DeviceLogPanel)
    expect(wrapper.text()).toContain('尚未读取：点「上次上送」或「拉取最新」读取')
    expect(mocks.deviceLogs).not.toHaveBeenCalled()
  })

  it('读取上次上送后显示内容', async () => {
    mocks.deviceLogs.mockResolvedValue({ uploaded_at: '2026-11-30T00:00:00Z', content: 'line-1' })
    const wrapper = setup(DeviceLogPanel)
    await click(wrapper, '上次上送')
    expect(mocks.deviceLogs).toHaveBeenCalledWith('dev-1', 'device')
    expect(wrapper.text()).toContain('上次上送于')
    expect(wrapper.find('pre').text()).toContain('line-1')
  })

  it('没有上送记录时显示空态而不是错误', async () => {
    mocks.deviceLogs.mockRejectedValue({ status: 404 })
    const wrapper = setup(DeviceLogPanel)
    await click(wrapper, '上次上送')
    expect(wrapper.text()).toContain('设备上暂无 device.log')
  })
})

describe('调试通道面板', () => {
  it('查询到开启状态时给出连接命令', async () => {
    mocks.bridgeStatus.mockResolvedValue({
      open: true,
      generation: 2,
      device_connected: true,
      adb_client_connected: true,
      expires_in_s: 60,
      port: 5037,
      ssh_target: 'root@host',
    })
    const wrapper = setup(DeviceBridgePanel)
    await click(wrapper, '查询状态')
    expect(wrapper.text()).toContain('通道已开启 · 世代 2 · 60 秒后到期')
    expect((wrapper.find('#bridgeTunnelCmd').element as HTMLInputElement).value).toBe(
      'ssh -N -L 5037:127.0.0.1:5037 root@host',
    )
    expect((wrapper.find('#bridgeAdbCmd').element as HTMLInputElement).value).toBe(
      'adb connect 127.0.0.1:5037',
    )
  })
})

describe('远程命令面板', () => {
  it('未选择设备时动作禁用并显示未选择状态', () => {
    const wrapper = setup(DeviceCommandPanel, '')
    expect(wrapper.text()).toContain('今晚延长服务：未选择设备')
    const holdButton = wrapper.findAll('button').find((item) => item.text() === '今晚延长服务')
    expect(holdButton?.attributes('disabled')).toBeDefined()
  })

  it('登录状态下挂载只请求一次今晚延长服务状态', async () => {
    mocks.holdStatus.mockResolvedValue(null)
    const pinia = createPinia()
    setActivePinia(pinia)
    useDevicesStore().deviceId = 'dev-1'
    useSessionStore().active = true
    useSessionStore().permissions = ['device:read']

    const wrapper = mount(DeviceCommandPanel, { global: { plugins: [pinia] } })
    await flushPromises()

    expect(mocks.holdStatus).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })
})
