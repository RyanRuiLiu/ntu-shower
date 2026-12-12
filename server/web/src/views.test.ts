import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import AuditView from '@/features/audit/views/AuditView.vue'
import ConfigView from '@/features/config/views/ConfigView.vue'
import DevicesView from '@/features/devices/views/DevicesView.vue'
import InspectorView from '@/features/inspector/views/InspectorView.vue'
import OverviewView from '@/features/overview/views/OverviewView.vue'
import ReleasesView from '@/features/releases/views/ReleasesView.vue'
import UsersView from '@/features/users/views/UsersView.vue'
import VoiceView from '@/features/voice/views/VoiceView.vue'
import { useDevicesStore } from '@/stores/devices'
import { useDoorsStore } from '@/stores/doors'
import { useSessionStore } from '@/stores/session'

const mocks = vi.hoisted(() => ({
  devices: vi.fn(),
  deviceRuntime: vi.fn(),
  doors: vi.fn(),
  holdStatus: vi.fn(),
  jobsStatus: vi.fn(),
  configSpec: vi.fn(),
  globalConfig: vi.fn(),
  voiceSpec: vi.fn(),
  voiceStatus: vi.fn(),
  voiceAssets: vi.fn(),
  voiceRules: vi.fn(),
  voiceDeliveries: vi.fn(),
  users: vi.fn(),
  releases: vi.fn(),
  auditCalls: vi.fn(),
  auditCommands: vi.fn(),
  auditJobRuns: vi.fn(),
  otaInstalls: vi.fn(),
  linkEvents: vi.fn(),
}))

vi.mock('@/api', () => ({ api: mocks }))

class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}

vi.stubGlobal('ResizeObserver', ResizeObserverStub)

const DEVICES = [
  {
    device_id: 'dev-a1',
    name: '一楼',
    online: false,
    retired: false,
    actions: ['assign', 'settle', 'photo'],
  },
  { device_id: 'dev-b2', name: '二楼', online: false, retired: false, actions: [] },
]

const RUNTIME = DEVICES.map((device) => ({
  ...device,
  trusted: true,
  app_version: '0.8.21',
  version_code: 137,
  os_version: '4.4.4',
  capabilities: [],
  last_seen_at: '2026-11-30T00:00:00Z',
  last_ip: '127.0.0.1',
  booted_at: '2026-11-30T00:00:00Z',
  clock_skew_s: 0,
}))

let wrapper: VueWrapper | null = null

function setup() {
  const pinia = createPinia()
  setActivePinia(pinia)
  const devices = useDevicesStore()
  devices.devices = DEVICES
  devices.deviceId = 'dev-a1'
  const session = useSessionStore()
  session.active = true
  useDoorsStore().setAll([
    {
      device_id: 'dev-a1',
      door_no: 1,
      state: 'free',
      card_no: 0,
      cert_no: '',
      acc_no: '',
      open_time: '',
      in_time: '',
      close_time: '',
      bath_time_s: 0,
      status_raw: 0,
      reported_at: '2026-11-30T00:00:00Z',
      last_used_at: '',
      last_used_s: 0,
      last_used_cert: '',
    },
  ])
  return { pinia, devices, session }
}

async function render(component: Parameters<typeof mount>[0], active = true) {
  const { pinia, session } = setup()
  session.active = active
  wrapper = mount(component, { global: { plugins: [pinia] } })
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  localStorage.clear()
  vi.clearAllMocks()
  mocks.devices.mockResolvedValue(DEVICES)
  mocks.deviceRuntime.mockImplementation((deviceId: string) =>
    Promise.resolve(RUNTIME.find((item) => item.device_id === deviceId)),
  )
  mocks.doors.mockResolvedValue([])
  mocks.holdStatus.mockRejectedValue({ status: 404 })
  mocks.jobsStatus.mockResolvedValue({
    jobs: [],
    scheduled: [],
    holds: [],
  })
  mocks.configSpec.mockResolvedValue({
    sections: [{ key: 'session', title: '会话' }],
    groups: [{ key: 'session', title: '会话', section: 'session' }],
    specs: [
      {
        key: 'assign_timeout_s',
        kind: 'int',
        scope: 'server',
        default: 60,
        title: '分配等待',
        description: '',
        minimum: 1,
        maximum: 600,
        unit: '秒',
        choices: null,
        group: 'session',
      },
    ],
  })
  mocks.globalConfig.mockResolvedValue({ revision: 1, config: { assign_timeout_s: 60 } })
  mocks.voiceSpec.mockResolvedValue({
    events: [],
    max_time_windows: 3,
    max_segments: 4,
    volume: { default: 5 },
    digits: [],
    units: [],
    sample_cert_no: '',
  })
  mocks.voiceStatus.mockResolvedValue({ digits: [], units: [] })
  mocks.voiceAssets.mockResolvedValue([])
  mocks.voiceRules.mockResolvedValue([])
  mocks.voiceDeliveries.mockResolvedValue([])
  mocks.users.mockResolvedValue({ scopes: [], users: [] })
  mocks.releases.mockResolvedValue([])
  mocks.auditCalls.mockResolvedValue([])
  mocks.auditCommands.mockResolvedValue([])
  mocks.auditJobRuns.mockResolvedValue([])
  mocks.otaInstalls.mockResolvedValue([])
  mocks.linkEvents.mockResolvedValue([])
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
})

describe('视图冒烟测试', () => {
  it('概览显示喷头统计与门卡', async () => {
    const view = await render(OverviewView, false)
    expect(view.text()).toContain('总喷头')
    expect(view.text()).toContain('#1')
  })

  it('设备页显示四个面板', async () => {
    const view = await render(DevicesView)
    expect(view.text()).toContain('设备档案')
    expect(view.text()).toContain('远程命令')
    expect(view.text()).toContain('调试通道')
    expect(view.text()).toContain('设备日志')
  })

  it('界面检视页不自动请求画面或树', async () => {
    const view = await render(InspectorView)
    expect(view.text()).toContain('界面树')
    expect(view.text()).toContain('点击「截图」加载设备画面')
  })

  it('配置页显示登记表控件', async () => {
    const view = await render(ConfigView)
    expect(view.text()).toContain('会话')
    expect(view.text()).toContain('分配等待')
  })

  it('配置读取失败时显示错误并禁用保存', async () => {
    mocks.globalConfig.mockRejectedValue(new Error('boom'))
    const view = await render(ConfigView)
    expect(view.text()).toContain('失败 · boom')
    const save = view.findAll('button').find((item) => item.text().includes('保存'))
    expect(save?.attributes('disabled')).toBeDefined()
  })

  it('语音页显示素材与规则区', async () => {
    const view = await render(VoiceView)
    expect(view.text()).toContain('音频素材')
    expect(view.text()).toContain('语音规则')
  })

  it('用户页显示空名单', async () => {
    const view = await render(UsersView)
    expect(view.text()).toContain('暂无用户')
  })

  it('发布页显示空发布记录', async () => {
    const view = await render(ReleasesView)
    expect(view.text()).toContain('暂无发布记录')
  })

  it('审计页只加载当前页签', async () => {
    const view = await render(AuditView)
    expect(view.text()).toContain('暂无匹配记录')
    expect(mocks.auditCalls).toHaveBeenCalledTimes(1)
    expect(mocks.auditCommands).not.toHaveBeenCalled()
    expect(mocks.auditJobRuns).not.toHaveBeenCalled()
  })
})
