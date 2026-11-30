import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import AppModal from './AppModal.vue'
import { confirmModal, resolveModal } from '@/stores/modal'

beforeEach(() => {
  setActivePinia(createPinia())
  HTMLDialogElement.prototype.showModal = vi.fn(function (this: HTMLDialogElement) {
    this.open = true
  })
  HTMLDialogElement.prototype.close = vi.fn(function (this: HTMLDialogElement) {
    this.open = false
  })
})

afterEach(() => {
  resolveModal(false)
})

describe('全局对话框', () => {
  it('确认框的初始焦点落在确认按钮而不是取消按钮', async () => {
    const wrapper = mount(AppModal, { attachTo: document.body })
    void confirmModal({ title: '删除', message: '确认删除？', confirmText: '删除' })
    await flushPromises()

    expect(document.activeElement?.textContent?.trim()).toBe('删除')

    wrapper.unmount()
  })
})
