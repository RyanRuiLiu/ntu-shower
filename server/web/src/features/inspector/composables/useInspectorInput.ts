import { ref, type Ref } from 'vue'
import { api } from '@/api'
import type { UiKey, UiTouchRequest } from '@/api/types'
import { NEED_DEVICE, REBOOT_CONFIRM } from '@/shared/copy'
import { outcomeText } from '@/shared/outcome'
import { confirmModal } from '@/stores/modal'
import { useDevicesStore } from '@/stores/devices'
import { useToastStore } from '@/stores/toast'
import type { ScreenGesture } from '../components/DeviceScreen.vue'
import { isAsciiOnly } from '../utils/keys'

/** 手势到触摸载荷的映射：长按是起点等于终点的滑动，设备端按有无终点分派。 */
export function touchBodyOf(gesture: ScreenGesture): UiTouchRequest {
  if (gesture.kind === 'tap') return { x: gesture.x, y: gesture.y }
  if (gesture.kind === 'long') {
    return {
      x: gesture.x,
      y: gesture.y,
      to_x: gesture.x,
      to_y: gesture.y,
      duration_ms: gesture.durationMs,
    }
  }
  return {
    x: gesture.x,
    y: gesture.y,
    to_x: gesture.toX,
    to_y: gesture.toY,
    duration_ms: gesture.durationMs,
  }
}

/**
 * 界面检视的动作面：手势、系统按键、文本注入与重启。
 *
 * 操作改变了界面才重取（由调用方传入的 act 决定）；失败走全局通知。
 */
export function useInspectorInput(
  inputChannel: Ref<'clipboard' | 'keys'>,
  act: (result: { status: string }) => Promise<void>,
) {
  const devices = useDevicesStore()
  const toast = useToastStore()

  const inputText = ref('')
  const keyBusy = ref(false)
  const inputBusy = ref(false)
  const rebootBusy = ref(false)

  async function onGesture(gesture: ScreenGesture) {
    const deviceId = devices.deviceId
    if (!deviceId) {
      toast.showFailure(NEED_DEVICE)
      return
    }
    try {
      const result = await api.uiTouch(deviceId, touchBodyOf(gesture))
      if (deviceId !== devices.deviceId) return
      if (result.status !== 'ok') toast.show(outcomeText(result), 'error')
      await act(result)
    } catch (error) {
      if (deviceId !== devices.deviceId) return
      toast.showError(error)
    }
  }

  async function sendKey(key: UiKey) {
    const deviceId = devices.deviceId
    if (!deviceId || keyBusy.value) return
    keyBusy.value = true
    try {
      const result = await api.uiKey(deviceId, key)
      if (deviceId !== devices.deviceId) return
      if (result.status !== 'ok') toast.show(outcomeText(result), 'error')
      await act(result)
    } catch (error) {
      if (deviceId !== devices.deviceId) return
      toast.showError(error)
    } finally {
      keyBusy.value = false
    }
  }

  async function sendInput() {
    const deviceId = devices.deviceId
    const text = inputText.value.trim()
    if (!deviceId || inputBusy.value) return
    if (!text) {
      toast.showFailure('请输入文本')
      return
    }
    if (inputChannel.value === 'keys' && !isAsciiOnly(text)) {
      toast.showFailure('按键通道仅支持英文、数字与符号，中文请切换到粘贴通道')
      return
    }
    inputBusy.value = true
    try {
      const result = await api.uiInput(deviceId, text, inputChannel.value)
      if (deviceId !== devices.deviceId) return
      if (result.status !== 'ok') {
        toast.show(outcomeText(result), 'error')
        return
      }
      // 发送后清空输入框：一屏通常要连着输几次
      inputText.value = ''
      await act(result)
    } catch (error) {
      if (deviceId !== devices.deviceId) return
      toast.showError(error)
    } finally {
      inputBusy.value = false
    }
  }

  async function doReboot() {
    if (!devices.deviceId || rebootBusy.value) return
    if (
      !(await confirmModal({
        title: '重启设备',
        message: REBOOT_CONFIRM,
        danger: true,
        confirmText: '重启',
      }))
    )
      return
    rebootBusy.value = true
    try {
      const result = await api.reboot(devices.deviceId)
      toast.show(outcomeText(result), result.status === 'ok' ? 'success' : 'error')
      // 设备即将重启，紧接着重新获取画面只会产生一轮无意义等待超时
    } catch (error) {
      toast.showError(error)
    } finally {
      rebootBusy.value = false
    }
  }

  return { inputText, keyBusy, inputBusy, rebootBusy, onGesture, sendKey, sendInput, doReboot }
}
