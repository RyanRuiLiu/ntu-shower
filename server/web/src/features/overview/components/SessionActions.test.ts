import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useDevicesStore } from '@/stores/devices'
import { useToastStore } from '@/stores/toast'
import SessionActions from './SessionActions.vue'

const mocks = vi.hoisted(() => ({
  assign: vi.fn(),
  settle: vi.fn(),
  photo: vi.fn(),
}))

vi.mock('@/api', () => ({ api: mocks }))

let wrapper: VueWrapper | null = null

function mounted(actions: string[] = ['assign', 'settle', 'photo']): VueWrapper {
  const pinia = createPinia()
  setActivePinia(pinia)
  const devices = useDevicesStore()
  devices.deviceId = 'dev-1'
  devices.devices = [{ device_id: 'dev-1', name: '一楼', online: true, retired: false, actions }]
  wrapper = mount(SessionActions, { global: { plugins: [pinia] } })
  return wrapper
}

async function click(label: string) {
  const button = wrapper!.findAll('button').find((item) => item.text().includes(label))
  expect(button, `没有找到按钮：${label}`).toBeTruthy()
  await button!.trigger('click')
  await flushPromises()
}

beforeEach(() => {
  vi.clearAllMocks()
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
})

describe('会话操作面板', () => {
  it('按设备 actions 显示拍照与分配结算面板', () => {
    mounted(['assign', 'settle'])
    expect(wrapper!.find('#inDoor').exists()).toBe(true)
    expect(wrapper!.find('.photo-box').exists()).toBe(false)
    wrapper?.unmount()

    mounted(['photo'])
    expect(wrapper!.find('#inDoor').exists()).toBe(false)
    expect(wrapper!.find('.photo-box').exists()).toBe(true)
  })

  it('缺少学号或密码时拦截，不调用接口', async () => {
    mounted(['assign', 'settle'])
    await wrapper!.find('#inDoor').setValue('7')
    await click('分配喷头')

    expect(mocks.assign).not.toHaveBeenCalled()
    expect(useToastStore().items.at(-1)?.message).toBe('失败 · 请填写学号与密码')
  })

  it('分配传喷头编号与凭据并按结果通知', async () => {
    mocks.assign.mockResolvedValue({ status: 'ok', terminal_message: '已分配 7 号喷头' })
    mounted(['assign', 'settle'])
    await wrapper!.find('#inDoor').setValue('7')
    await wrapper!.find('#inSid').setValue('2530110052')
    await wrapper!.find('#inPwd').setValue('secret')
    await click('分配喷头')

    expect(mocks.assign).toHaveBeenCalledWith('dev-1', {
      door_no: 7,
      cert_no: '2530110052',
      password: 'secret',
    })
    expect(useToastStore().items.at(-1)).toMatchObject({
      kind: 'success',
      message: '已完成 · 已分配 7 号喷头',
    })
  })

  it('结算只传凭据，失败结果按错误通知', async () => {
    mocks.settle.mockResolvedValue({ status: 'failed', terminal_message: '浴室密码错误' })
    mounted(['assign', 'settle'])
    await wrapper!.find('#inSid').setValue('2530110052')
    await wrapper!.find('#inPwd').setValue('secret')
    await click('结算')

    expect(mocks.settle).toHaveBeenCalledWith('dev-1', {
      cert_no: '2530110052',
      password: 'secret',
    })
    expect(useToastStore().items.at(-1)).toMatchObject({
      kind: 'error',
      message: '失败 · 浴室密码错误',
    })
  })

  it('拍照成功展示画面，失败与空画面落到通知', async () => {
    mocks.photo.mockResolvedValueOnce({ status: 'ok', data: { image_base64: 'AAAA' } })
    mounted(['photo'])
    await click('拍照')
    expect(wrapper!.find('img').attributes('src')).toBe('data:image/jpeg;base64,AAAA')
    wrapper?.unmount()

    mocks.photo.mockResolvedValueOnce({ status: 'failed', terminal_message: '相机不可用' })
    mounted(['photo'])
    await click('拍照')
    expect(useToastStore().items.at(-1)?.message).toBe('失败 · 相机不可用')
    wrapper?.unmount()

    mocks.photo.mockResolvedValueOnce({ status: 'ok' })
    mounted(['photo'])
    await click('拍照')
    expect(useToastStore().items.at(-1)?.message).toBe('失败 · 设备未返回画面')
  })
})
