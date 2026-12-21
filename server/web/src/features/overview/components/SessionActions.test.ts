import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useDevicesStore } from '@/stores/devices'
import { useDoorsStore } from '@/stores/doors'
import SessionActions from './SessionActions.vue'

const mocks = vi.hoisted(() => ({
  release: vi.fn(),
  confirmModal: vi.fn(),
}))

vi.mock('@/api', () => ({ api: { release: mocks.release } }))
vi.mock('@/stores/modal', () => ({ confirmModal: mocks.confirmModal }))

function mounted(actions: string[] = ['release']): VueWrapper {
  const pinia = createPinia()
  setActivePinia(pinia)
  const devices = useDevicesStore()
  devices.deviceId = 'dev-1'
  devices.devices = [{ device_id: 'dev-1', name: '一楼', online: true, retired: false, actions }]
  useDoorsStore().setAll([
    {
      door_no: 7,
      state: 'paused',
      card_no: 0,
      cert_no: 'C',
      acc_no: 'A',
      open_time: '2026-12-21T12:00:00.000Z',
      in_time: '2026-12-21T12:00:05.000Z',
      close_time: '2026-12-21T12:05:00.000Z',
      bath_time_s: 60,
      status_raw: 0,
      reported_at: '2026-12-21T12:05:00.000Z',
    } as never,
  ])
  return mount(SessionActions, { global: { plugins: [pinia] } })
}

async function setDoorAndClick(wrapper: VueWrapper, door: string, label = '释放喷头') {
  await wrapper.find('#inReleaseDoor').setValue(door)
  const button = wrapper.findAll('button').find((item) => item.text().includes(label))
  await button!.trigger('click')
  await flushPromises()
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('会话操作：释放喷头', () => {
  it('只授权释放时显示释放面板，不显示分配结算凭据', () => {
    const wrapper = mounted()

    expect(wrapper.find('#inReleaseDoor').exists()).toBe(true)
    expect(wrapper.find('#inSid').exists()).toBe(false)
    expect(wrapper.text()).toContain('仅「已暂停」或「等待开阀」状态可释放')
  })

  it('确认框说明状态、费用与超时延迟生效边界，确认后调用释放接口', async () => {
    mocks.confirmModal.mockResolvedValue(true)
    mocks.release.mockResolvedValue({ status: 'ok', terminal_message: '已释放喷头 7' })
    const wrapper = mounted()

    await setDoorAndClick(wrapper, '7')

    expect(mocks.confirmModal).toHaveBeenCalledTimes(1)
    const message = mocks.confirmModal.mock.calls[0]?.[0]?.message as string | undefined
    expect(message ?? '').toContain('已暂停')
    expect(message ?? '').toContain('可能产生费用')
    expect(message ?? '').toContain('不会恢复')
    expect(message ?? '').toContain('可能继续自动结算')
    expect(mocks.release).toHaveBeenCalledWith('dev-1', { door_no: 7 })
  })

  it('取消确认不调用接口；无效喷头号在弹框前拦截', async () => {
    const wrapper = mounted()
    await setDoorAndClick(wrapper, '')
    expect(mocks.confirmModal).not.toHaveBeenCalled()
    expect(mocks.release).not.toHaveBeenCalled()

    mocks.confirmModal.mockResolvedValue(false)
    await setDoorAndClick(wrapper, '7')
    expect(mocks.release).not.toHaveBeenCalled()
  })

  it('等待开阀状态提示不产生费用', async () => {
    mocks.confirmModal.mockResolvedValue(false)
    const wrapper = mounted()
    useDoorsStore().doors[0] = { ...useDoorsStore().doors[0], state: 'waiting' } as never

    await setDoorAndClick(wrapper, '7')

    const message = mocks.confirmModal.mock.calls[0]?.[0]?.message as string | undefined
    expect(message ?? '').toContain('等待开阀')
    expect(message ?? '').toContain('不产生费用')
  })
})
