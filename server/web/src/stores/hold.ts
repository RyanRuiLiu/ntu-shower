/**
 * 今晚延长服务的状态与动作：状态行、按钮文案与确认流程的唯一实现。
 *
 * 状态判据仅来自服务端 hold.state（applied、arming、pending），前端不进行推断。
 * hold 存在时（含尚未施加）修改时间或重启会被服务端以 409 拒绝；此处提前拦截，
 * 避免先弹出确认框再被拒绝的无效步骤。操作结果通过全局通知展示，状态行就地常驻。
 */
import { defineStore } from 'pinia'
import { api } from '@/api'
import { statusOf } from '@/api/client'
import type { HoldStatus } from '@/api/types'
import { COPY } from '@/shared/copy'
import { HOLD_COPY } from '@/features/hold/copy'
import { confirmModal } from '@/stores/modal'
import { fmtFullDateTime } from '@/shared/time'
import { useDevicesStore } from '@/stores/devices'
import { useToastStore, type ToastKind } from '@/stores/toast'

export const useHoldStore = defineStore('hold', {
  state: () => ({
    current: null as HoldStatus | null,
    statusFailed: false,
    working: false,
  }),
  getters: {
    statusLine(state): string {
      const devices = useDevicesStore()
      const device = devices.currentDevice
      if (!devices.deviceId) return HOLD_COPY.notSelected
      if (state.statusFailed) return HOLD_COPY.failed
      if (state.current === null) return HOLD_COPY.none
      const hold = state.current
      const source = HOLD_COPY.source(hold.hold_source === 'manual')
      const offline = device?.online === false ? HOLD_COPY.offlineSuffix : ''
      if (hold.state === 'applied') {
        return HOLD_COPY.applied(
          source,
          fmtFullDateTime(hold.resume_at),
          fmtFullDateTime(hold.arming_deadline),
          offline,
        )
      }
      if (hold.state === 'arming') return HOLD_COPY.arming(source, offline)
      return HOLD_COPY.pending(source, offline)
    },
    buttonText(state): string {
      const devices = useDevicesStore()
      if (!devices.deviceId || state.statusFailed || state.current === null)
        return HOLD_COPY.buttonNone
      return state.current.state === 'applied' ? HOLD_COPY.buttonApplied : HOLD_COPY.buttonPending
    },
    locksPowerRewrite(state): boolean {
      return state.current !== null
    },
  },
  actions: {
    /** 非 404 的读取失败：与"未建立"区分，不把读不到伪装成没有。 */
    async refresh(): Promise<void> {
      const devices = useDevicesStore()
      const deviceId = devices.deviceId
      if (!deviceId) {
        this.current = null
        this.statusFailed = false
        return
      }
      try {
        const hold = await api.holdStatus(deviceId)
        if (deviceId !== devices.deviceId) return
        this.current = hold
        this.statusFailed = false
      } catch (error) {
        if (deviceId !== devices.deviceId) return
        this.current = null
        this.statusFailed = statusOf(error) !== 404
      }
    },
    /** 页面可能跨过恢复时刻：点击时先获取最新状态，避免确认框将已自动恢复误判为仍在延长。 */
    async doHold(): Promise<void> {
      const devices = useDevicesStore()
      const toast = useToastStore()
      const deviceId = devices.deviceId
      await this.refresh()
      if (deviceId !== devices.deviceId) return
      const online = devices.currentDevice?.online === true
      const prompt = this.current
        ? HOLD_COPY.confirmExisting(this.current.state)
        : online
          ? HOLD_COPY.confirmOnline
          : HOLD_COPY.confirmOffline
      if (!(await confirmModal({ title: '今晚延长服务', message: prompt, confirmText: '延长' })))
        return
      this.working = true
      try {
        const result = await api.hold(deviceId)
        if (deviceId !== devices.deviceId) {
          toast.show(COPY.deviceSwitched, 'info')
          return
        }
        this.current = result
        this.statusFailed = false
        let text: string
        if (result.state === 'applied') text = HOLD_COPY.resultApplied
        else if (result.state === 'arming') text = HOLD_COPY.resultArming
        else text = HOLD_COPY.resultPending
        if (!online) text += HOLD_COPY.resultOffline
        const kind: ToastKind = result.state === 'applied' ? 'info' : 'success'
        toast.show(text, kind)
      } catch (error) {
        if (deviceId !== devices.deviceId) return
        toast.showError(error)
      } finally {
        this.working = false
      }
    },
    async doResume(): Promise<void> {
      const devices = useDevicesStore()
      const toast = useToastStore()
      const deviceId = devices.deviceId
      this.working = true
      try {
        const result = await api.resume(deviceId)
        if (deviceId !== devices.deviceId) {
          toast.show(COPY.deviceSwitched, 'info')
          return
        }
        this.current = null
        this.statusFailed = false
        toast.show(
          HOLD_COPY.resumeOutcome[result.outcome],
          result.outcome === 'not-holding' ? 'info' : 'success',
        )
      } catch (error) {
        // 失败重拉状态，让按钮与状态行保持真实
        await this.refresh()
        if (deviceId !== devices.deviceId) return
        toast.showError(error)
      } finally {
        this.working = false
      }
    },
  },
})
