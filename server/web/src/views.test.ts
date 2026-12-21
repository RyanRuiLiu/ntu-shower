import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import AuditView from '@/features/audit/views/AuditView.vue'
import ConfigView from '@/features/config/views/ConfigView.vue'
import DevicesView from '@/features/devices/views/DevicesView.vue'
import InspectorView from '@/features/inspector/views/InspectorView.vue'
import OverviewView from '@/features/overview/views/OverviewView.vue'
import ReleasesView from '@/features/releases/views/ReleasesView.vue'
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

const ALL_PERMISSIONS = [
  'session:write',
  'session:release',
  'device:read',
  'device:write',
  'device:photo',
  'config:read',
  'config:write',
  'freelist:read',
  'freelist:write',
  'ota:read',
  'ota:write',
  'bridge:write',
  'water:read',
  'water:write',
  'job:read',
  'audit:read',
  'access:read',
  'access:write',
]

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
  session.permissions = ALL_PERMISSIONS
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

function actionsFor(permissions: string[]): string[] {
  const actions: string[] = []
  if (permissions.includes('session:write')) actions.push('assign', 'settle')
  if (permissions.includes('session:release')) actions.push('release')
  if (permissions.includes('device:photo')) actions.push('photo')
  return actions
}

async function render(
  component: Parameters<typeof mount>[0],
  active = true,
  permissions?: string[],
  scope: { all_devices: boolean; device_ids: string[] } = {
    all_devices: true,
    device_ids: [],
  },
) {
  const { pinia, devices, session } = setup()
  session.active = active
  session.permissions = permissions ?? (active ? ALL_PERMISSIONS : [])
  session.deviceScope = scope
  devices.devices = DEVICES.map((device) => ({
    ...device,
    actions:
      active && session.inDeviceScope(device.device_id) ? actionsFor(session.permissions) : [],
  }))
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
        group: 'session',
      },
    ],
  })
  mocks.globalConfig.mockResolvedValue({ revision: 1, config: { assign_timeout_s: 60 } })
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
  it('概览显示喷头统计与喷头卡片', async () => {
    const view = await render(OverviewView, false)
    expect(view.text()).toContain('总喷头')
    expect(view.text()).toContain('#1')
  })

  it('非管理员概览不渲染水控与分配结算面板', async () => {
    const view = await render(OverviewView, true, [])
    expect(view.text()).not.toContain('水控板')
    expect(view.text()).not.toContain('分配 / 结算')
    expect(view.text()).not.toContain('拍照')
  })

  it('分配结算权限只显示分配结算面板', async () => {
    const view = await render(OverviewView, true, ['session:write'])
    expect(view.text()).toContain('分配 / 结算')
    expect(view.text()).toContain('分配喷头')
    expect(view.text()).toContain('结算')
    expect(view.text()).not.toContain('水控板')
    expect(view.text()).not.toContain('拍照')
  })

  it('会话权限同时控制分配与结算按钮', async () => {
    const view = await render(OverviewView, true, ['session:write'])
    const labels = view
      .findAll('button .btn-stack > span:not(.is-hidden)')
      .map((label) => label.text())
    expect(labels).toContain('分配喷头')
    expect(labels).toContain('结算')
  })

  it('仅释放权限时在可释放喷头卡片显示释放按钮且不显示其他面板', async () => {
    const view = await render(OverviewView, true, ['session:release'])
    useDoorsStore().setAll([
      {
        device_id: 'dev-a1',
        door_no: 2,
        state: 'paused',
        card_no: 0,
        cert_no: '2530110052',
        acc_no: '2530110052',
        open_time: '2026-11-30T00:00:00Z',
        in_time: '',
        close_time: '2026-11-30T00:05:00Z',
        bath_time_s: 60,
        status_raw: 0,
        reported_at: '2026-11-30T00:05:00Z',
        last_used_at: '',
        last_used_s: 0,
        last_used_cert: '',
      },
    ])
    await flushPromises()

    expect(view.text()).toContain('释放喷头')
    expect(view.text()).not.toContain('分配 / 结算')
    expect(view.text()).not.toContain('拍照')
  })

  it('仅有拍照权限时只显示拍照面板', async () => {
    const view = await render(OverviewView, true, ['device:photo'])
    expect(view.text()).toContain('拍照')
    expect(view.text()).not.toContain('分配 / 结算')
  })

  it('水控权限只显示水控操作面板', async () => {
    const view = await render(OverviewView, true, ['water:read', 'water:write'])
    expect(view.text()).toContain('水控板')
    expect(view.text()).toContain('授权出水')
    expect(view.text()).toContain('断水')
    expect(view.text()).not.toContain('分配 / 结算')
  })

  it('设备范围外不显示当前设备操作与会话面板', async () => {
    const view = await render(OverviewView, true, ['session:write', 'water:read', 'water:write'], {
      all_devices: false,
      device_ids: ['dev-b2'],
    })
    expect(view.text()).not.toContain('分配 / 结算')
    expect(view.text()).not.toContain('拍照')
    expect(view.text()).not.toContain('水控板')
  })

  it('设备页显示四个面板', async () => {
    const view = await render(DevicesView)
    expect(view.text()).toContain('设备档案')
    expect(view.text()).toContain('远程命令')
    expect(view.text()).toContain('调试通道')
    expect(view.text()).toContain('设备日志')
  })

  it('设备页当前设备不在范围时提示切换设备且不请求范围外档案', async () => {
    mocks.deviceRuntime.mockClear()
    const view = await render(DevicesView, true, ALL_PERMISSIONS, {
      all_devices: false,
      device_ids: ['dev-b2'],
    })
    expect(view.text()).toContain('当前设备不在设备范围内')
    expect(view.text()).not.toContain('远程命令')
    expect(mocks.deviceRuntime).not.toHaveBeenCalledWith('dev-a1')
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
