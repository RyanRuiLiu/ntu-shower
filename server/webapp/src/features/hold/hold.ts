/**
 * 今晚延长服务的状态与动作：状态行、按钮文案、确认流程的唯一实现。
 *
 * 状态判据只有服务端 hold.state 一处（applied/arming/pending），前端不推断。
 * hold 存在时（含尚未施加）改时间/重启会被服务端 409 拒——这里先行拦截，
 * 省掉"先弹确认框再被拒"的多余步骤。操作结果走全局通知；状态行就地常驻。
 */
import { ref } from 'vue'
import { api } from '@/api'
import type { HoldStatus } from '@/api/types'
import { problemText } from '@/shared/outcome'
import { fmtFullDateTime } from '@/shared/time'
import { HOLD_COPY } from './copy'
import { confirmModal } from '@/shared/modal'
import { useDevicesStore } from '@/stores/devices'
import { useToastStore, type ToastKind } from '@/stores/toast'

const currentHold = ref<HoldStatus | null>(null)
const statusFailed = ref(false)
const working = ref(false)

export function useHold() {
  const devices = useDevicesStore()
  const toast = useToastStore()

  /** 非 404 的读取失败：与"未建立"区分，不把读不到伪装成没有。 */
  async function refresh(): Promise<void> {
    const deviceId = devices.deviceId
    if (!deviceId) {
      currentHold.value = null
      statusFailed.value = false
      return
    }
    try {
      const hold = await api.holdStatus(deviceId)
      if (deviceId !== devices.deviceId) return
      currentHold.value = hold
      statusFailed.value = false
    } catch (error) {
      if (deviceId !== devices.deviceId) return
      currentHold.value = null
      statusFailed.value = (error as { status?: number }).status !== 404
    }
  }

  function statusLine(): string {
    const device = devices.currentDevice
    if (!devices.deviceId) return HOLD_COPY.notSelected
    if (statusFailed.value) return HOLD_COPY.failed
    if (currentHold.value === null) return HOLD_COPY.none
    const hold = currentHold.value
    const source = HOLD_COPY.source(hold.hold_source === 'manual')
    const offline = device?.online === false ? HOLD_COPY.offlineSuffix : ''
    if (hold.state === 'applied') {
      return HOLD_COPY.applied(source, fmtFullDateTime(hold.resume_at), fmtFullDateTime(hold.arming_deadline), offline)
    }
    if (hold.state === 'arming') return HOLD_COPY.arming(source, offline)
    return HOLD_COPY.pending(source, offline)
  }

  function buttonText(): string {
    if (!devices.deviceId || statusFailed.value || currentHold.value === null) return HOLD_COPY.buttonNone
    return currentHold.value.state === 'applied' ? HOLD_COPY.buttonApplied : HOLD_COPY.buttonPending
  }

  /** 页面可能跨过恢复时刻：点击先取最新状态，确认框才不会把"已自动恢复"当成仍在延长。 */
  async function doHold(): Promise<void> {
    const deviceId = devices.deviceId
    await refresh()
    if (deviceId !== devices.deviceId) return
    const online = devices.currentDevice?.online === true
    const prompt = currentHold.value
      ? HOLD_COPY.confirmExisting(currentHold.value.state)
      : online
        ? HOLD_COPY.confirmOnline
        : HOLD_COPY.confirmOffline
    if (!(await confirmModal({ title: '今晚延长服务', message: prompt, confirmText: '延长' }))) return
    working.value = true
    try {
      const result = await api.hold(deviceId)
      if (deviceId !== devices.deviceId) {
        toast.show('设备已切换，本次结果作废', 'info')
        return
      }
      currentHold.value = result
      statusFailed.value = false
      let text: string
      if (result.state === 'applied') text = HOLD_COPY.resultApplied
      else if (result.state === 'arming') text = HOLD_COPY.resultArming
      else text = HOLD_COPY.resultPending
      if (!online) text += HOLD_COPY.resultOffline
      const kind: ToastKind = result.state === 'applied' ? 'info' : 'success'
      toast.show(text, kind)
    } catch (error) {
      if (deviceId !== devices.deviceId) return
      toast.show(problemText(error), 'error')
    } finally {
      working.value = false
    }
  }

  async function doResume(): Promise<void> {
    const deviceId = devices.deviceId
    working.value = true
    try {
      const result = await api.resume(deviceId)
      if (deviceId !== devices.deviceId) {
        toast.show('设备已切换，本次结果作废', 'info')
        return
      }
      currentHold.value = null
      statusFailed.value = false
      toast.show(HOLD_COPY.resumeOutcome[result.outcome] ?? result.outcome, result.outcome === 'not-holding' ? 'info' : 'success')
    } catch (error) {
      // 失败重拉状态，让按钮与状态行保持真实
      await refresh()
      if (deviceId !== devices.deviceId) return
      toast.show(problemText(error), 'error')
    } finally {
      working.value = false
    }
  }

  return {
    hold: currentHold,
    statusFailed,
    working,
    refresh,
    statusLine,
    buttonText,
    doHold,
    doResume,
    locksPowerRewrite: () => currentHold.value !== null,
  }
}
