/**
 * 应用内对话框的请求与应答。
 *
 * 原生 confirm/prompt 无法与界面协调也不能定制语义着色，这里以 Pinia 全局状态
 * 承接请求：视图调用 confirmModal/promptModal 拿到 Promise，App 挂载的 [AppModal]
 * 消费 state.current 并回送结果。
 */
import { defineStore } from 'pinia'

interface ModalRequest {
  title: string
  message: string
  /** 破坏性操作：确认按钮用危险着色。 */
  danger?: boolean
  confirmText?: string
  /** prompt 模式：单行输入。 */
  input?: {
    label?: string
    initial?: string
    placeholder?: string
    /** 输入格式校验，不过关的 message 会显示在框下。 */
    validate?: (value: string) => string | null
  }
}

type Resolver = (value: string | boolean | null) => void

let resolver: Resolver | null = null

export const useModalStore = defineStore('modal', {
  state: () => ({ current: null as ModalRequest | null }),
  actions: {
    confirm(req: {
      title: string
      message: string
      danger?: boolean
      confirmText?: string
    }): Promise<boolean> {
      return new Promise((resolve) => {
        this.current = { ...req, confirmText: req.confirmText ?? '确认' }
        resolver = (value) => resolve(value === true)
      })
    },
    prompt(req: {
      title: string
      message: string
      confirmText?: string
      input: {
        label?: string
        initial?: string
        placeholder?: string
        validate?: (value: string) => string | null
      }
    }): Promise<string | null> {
      return new Promise((resolve) => {
        this.current = { ...req, input: req.input, confirmText: req.confirmText ?? '确认' }
        resolver = (value) => resolve(typeof value === 'string' ? value : null)
      })
    },
    resolve(value: string | boolean | null): void {
      const done = resolver
      resolver = null
      this.current = null
      done?.(value)
    },
  },
})

/** 弹出确认框；确认返回 true，取消返回 false。 */
export function confirmModal(req: {
  title: string
  message: string
  danger?: boolean
  confirmText?: string
}): Promise<boolean> {
  return useModalStore().confirm(req)
}

/** 弹出输入框；确认返回输入值，取消返回 null。 */
export function promptModal(req: {
  title: string
  message: string
  confirmText?: string
  input: {
    label?: string
    initial?: string
    placeholder?: string
    validate?: (value: string) => string | null
  }
}): Promise<string | null> {
  return useModalStore().prompt(req)
}

/** 由弹窗组件回填结果并关闭。 */
export function resolveModal(value: string | boolean | null): void {
  useModalStore().resolve(value)
}
