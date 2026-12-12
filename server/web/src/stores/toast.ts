/** 全局通知：瞬时结果的展示、自动消失与手动关闭。 */
import { defineStore } from 'pinia'
import { problemText } from '@/shared/outcome'

export type ToastKind = 'info' | 'success' | 'error'

interface ToastItem {
  id: number
  kind: ToastKind
  message: string
}

const AUTO_DISMISS_MS = 4000
const ERROR_DISMISS_MS = 8000
const MAX_VISIBLE = 4

let nextId = 1

interface ToastTimer {
  timer: ReturnType<typeof setTimeout>
  remaining: number
  startedAt: number
}

const timers = new Map<number, ToastTimer>()

function clearTimer(id: number) {
  const entry = timers.get(id)
  if (!entry) return
  clearTimeout(entry.timer)
  timers.delete(id)
}

/** 全局通知：操作的瞬时结果走这里；字段校验与持久状态留在各自的界面上。 */
export const useToastStore = defineStore('toast', {
  state: () => ({
    items: [] as ToastItem[],
  }),
  actions: {
    show(message: string, kind: ToastKind = 'info') {
      const id = nextId++
      this.items.push({ id, kind, message })
      if (this.items.length > MAX_VISIBLE) this.items.splice(0, this.items.length - MAX_VISIBLE)
      this.schedule(id, kind === 'error' ? ERROR_DISMISS_MS : AUTO_DISMISS_MS)
    },
    /** 异常统一走「失败 · 说明」口径；调用方不再各自拼 problemText。 */
    showError(error: unknown) {
      this.show(problemText(error), 'error')
    },
    /** 本端校验失败：统一加「失败 · 」前缀，避免各调用方手写。 */
    showFailure(message: string) {
      this.show(`失败 · ${message}`, 'error')
    },
    dismiss(id: number) {
      clearTimer(id)
      this.items = this.items.filter((item) => item.id !== id)
    },
    /** 悬停暂停自动关闭，移出后按剩余时长继续计时。 */
    pause(id: number) {
      const entry = timers.get(id)
      if (!entry) return
      clearTimeout(entry.timer)
      entry.remaining -= Date.now() - entry.startedAt
    },
    resume(id: number) {
      const entry = timers.get(id)
      if (!entry) return
      entry.startedAt = Date.now()
      entry.timer = setTimeout(() => this.dismiss(id), Math.max(entry.remaining, 0))
    },
    schedule(id: number, ms: number) {
      clearTimer(id)
      timers.set(id, {
        timer: setTimeout(() => this.dismiss(id), ms),
        remaining: ms,
        startedAt: Date.now(),
      })
    },
  },
})
