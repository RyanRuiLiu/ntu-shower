import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { DeviceScopeView, DoorView } from '@/api/types'
import { useDevicesStore } from '@/stores/devices'
import { useSessionStore } from '@/stores/session'
import { useToastStore } from '@/stores/toast'
import DoorCard from './DoorCard.vue'

const mocks = vi.hoisted(() => ({
  release: vi.fn(),
}))

vi.mock('@/api', () => ({ api: mocks }))

function doorOf(overrides: Partial<DoorView> = {}): DoorView {
  return {
    device_id: 'dev-1',
    door_no: 7,
    state: 'free',
    card_no: 0,
    cert_no: '',
    acc_no: '',
    open_time: '',
    in_time: '',
    close_time: '',
    bath_time_s: 0,
    status_raw: 0,
    reported_at: '2026-12-21T12:00:00Z',
    last_used_at: '',
    last_used_s: 0,
    last_used_cert: '',
    ...overrides,
  }
}

function pausedDoor(overrides: Partial<DoorView> = {}): DoorView {
  return doorOf({
    state: 'paused',
    cert_no: '2530110052',
    acc_no: '2530110052',
    open_time: '2026-12-21T12:00:00Z',
    close_time: '2026-12-21T12:10:00Z',
    bath_time_s: 60,
    ...overrides,
  })
}

let wrapper: VueWrapper | null = null

function mounted(
  value: DoorView,
  permissions: string[] = ['session:release'],
  scope: DeviceScopeView = { all_devices: true, device_ids: [] },
): VueWrapper {
  wrapper?.unmount()
  const pinia = createPinia()
  setActivePinia(pinia)
  const devices = useDevicesStore()
  devices.deviceId = 'dev-1'
  devices.devices = [
    { device_id: 'dev-1', name: '二楼', online: true, retired: false, actions: [] },
  ]
  const session = useSessionStore()
  session.permissions = permissions
  session.deviceScope = scope
  wrapper = mount(DoorCard, { props: { door: value }, global: { plugins: [pinia] } })
  return wrapper
}

function releaseButton(view: VueWrapper) {
  return view.findAll('button').find((item) => item.text().includes('释放'))
}

beforeEach(() => {
  vi.clearAllMocks()
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
})

describe('喷头卡片：释放喷头', () => {
  it('有释放权限时按钮常驻显示，仅可释放状态可用', () => {
    const paused = releaseButton(mounted(pausedDoor()))
    expect(paused).toBeTruthy()
    expect(paused!.attributes('disabled')).toBeUndefined()

    const waiting = releaseButton(
      mounted(
        doorOf({
          state: 'waiting',
          cert_no: '2530110052',
          acc_no: '2530110052',
          open_time: '2026-12-21T12:00:00Z',
        }),
      ),
    )
    expect(waiting).toBeTruthy()
    expect(waiting!.attributes('disabled')).toBeUndefined()

    const inconsistent = releaseButton(
      mounted(
        doorOf({
          state: 'waiting',
          cert_no: '2530110052',
          acc_no: '2530110052',
          open_time: '2026-12-21T12:00:00Z',
          bath_time_s: 30,
        }),
      ),
    )
    expect(inconsistent).toBeTruthy()
    expect(inconsistent!.attributes('disabled')).toBeDefined()

    for (const state of ['free', 'bathing', 'selected', 'repair', 'disabled'] as const) {
      const button = releaseButton(mounted(doorOf({ state })))
      expect(button, state).toBeTruthy()
      expect(button!.attributes('disabled'), state).toBeDefined()
    }
  })

  it('与水控按钮同行显示', () => {
    const view = mounted(pausedDoor(), ['water:write', 'session:release'])
    const row = view.find('.door-water .btn-row')
    expect(row.exists()).toBe(true)
    expect(row.findAll('button').map((item) => item.text())).toEqual([
      '授权出水',
      '断水',
      '释放喷头',
    ])
  })

  it('没有释放权限或设备范围外时不显示按钮', () => {
    expect(releaseButton(mounted(pausedDoor(), []))).toBeUndefined()
    expect(
      releaseButton(
        mounted(pausedDoor(), ['session:release'], { all_devices: false, device_ids: ['dev-2'] }),
      ),
    ).toBeUndefined()
  })

  it('按钮悬停说明包含可释放状态、费用与超时边界', () => {
    const title = releaseButton(mounted(pausedDoor()))!.attributes('title') ?? ''
    expect(title).toContain('仅「已暂停」或「等待开阀」可释放')
    expect(title).toContain('已暂停可能产生费用')
    expect(title).toContain('等待开阀不产生费用')
    expect(title).toContain('closeTime 不恢复')
    expect(title).toContain('设备恢复后可能继续自动结算')
  })

  it('点击释放直接调用接口，进行中禁用并显示标签，成功后通知', async () => {
    let respond!: (value: { status: string; terminal_message: string }) => void
    mocks.release.mockReturnValue(
      new Promise((resolve) => {
        respond = resolve
      }),
    )
    const view = mounted(pausedDoor())
    const button = releaseButton(view)!
    await button.trigger('click')
    await flushPromises()

    expect(mocks.release).toHaveBeenCalledTimes(1)
    expect(mocks.release).toHaveBeenCalledWith('dev-1', { door_no: 7 })
    expect(button.text()).toContain('正在释放…')
    expect(button.attributes('disabled')).toBeDefined()

    respond({ status: 'ok', terminal_message: '已释放喷头 7' })
    await flushPromises()
    expect(button.text()).toBe('释放喷头')
    expect(button.attributes('disabled')).toBeUndefined()
    expect(useToastStore().items.at(-1)).toMatchObject({
      kind: 'success',
      message: '已完成 · 已释放喷头 7',
    })
  })

  it('设备失败结果与请求异常均落到错误通知', async () => {
    mocks.release.mockResolvedValueOnce({
      status: 'failed',
      terminal_message: '设备未在时限内确认释放',
    })
    await releaseButton(mounted(pausedDoor()))!.trigger('click')
    await flushPromises()
    expect(useToastStore().items.at(-1)).toMatchObject({
      kind: 'error',
      message: '失败 · 设备未在时限内确认释放',
    })

    mocks.release.mockRejectedValueOnce(new Error('网络不可用'))
    await releaseButton(mounted(pausedDoor()))!.trigger('click')
    await flushPromises()
    expect(useToastStore().items.at(-1)).toMatchObject({
      kind: 'error',
      message: '失败 · 网络不可用',
    })
  })
})
