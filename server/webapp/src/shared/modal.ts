/**
 * 应用内对话框的请求与应答。
 *
 * 原生 confirm/prompt 无法与界面协调也不能定制语义着色，这里以一个
 * 全局状态承接请求：视图调用 confirmModal/promptModal 拿到 Promise，
 * App 挂载的 [AppModal] 消费 state.current 并回送结果。
 */
import { reactive } from 'vue'

export interface ModalRequest {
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

const state = reactive<{ current: ModalRequest | null }>({ current: null })
let resolver: Resolver | null = null

export function useModalState() {
  return state
}

export function confirmModal(req: {
  title: string
  message: string
  danger?: boolean
  confirmText?: string
}): Promise<boolean> {
  return new Promise((resolve) => {
    state.current = { ...req, confirmText: req.confirmText ?? '确认' }
    resolver = (value) => resolve(value === true)
  })
}

export function promptModal(req: {
  title: string
  message: string
  confirmText?: string
  input: { label?: string; initial?: string; placeholder?: string; validate?: (value: string) => string | null }
}): Promise<string | null> {
  return new Promise((resolve) => {
    state.current = { ...req, input: req.input, confirmText: req.confirmText ?? '确认' }
    resolver = (value) => resolve(typeof value === 'string' ? value : null)
  })
}

export function resolveModal(value: string | boolean | null): void {
  const done = resolver
  resolver = null
  state.current = null
  done?.(value)
}
