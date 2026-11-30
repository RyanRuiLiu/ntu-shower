<script setup lang="ts">
import { nextTick, ref, useTemplateRef, watch } from 'vue'
import { COPY } from '@/shared/copy'
import { resolveModal, useModalStore } from '@/stores/modal'

/**
 * 全局模态：confirm（双按钮）与 prompt（带单行输入）。
 * 焦点先落输入框或确认键，Esc 取消，Enter 提交；校验不过不关。
 */
const modal = useModalStore()
const input = ref('')
const inputError = ref('')
const box = useTemplateRef<HTMLDialogElement>('box')
const confirmButton = useTemplateRef<HTMLButtonElement>('confirmButton')

watch(
  () => modal.current,
  async (req) => {
    inputError.value = ''
    input.value = req?.input?.initial ?? ''
    if (req) {
      await nextTick()
      box.value?.showModal()
      await nextTick()
      ;(req.input ? (document.getElementById('modalInput') as HTMLElement | null) : confirmButton.value)?.focus()
      return
    }
    box.value?.close()
  },
)

/** 先关原生 dialog 再回送结果：resolve 置空 state 后 watch 也兜底关一次。 */
function finish(value: string | boolean | null) {
  box.value?.close()
  resolveModal(value)
}

function submit() {
  const req = modal.current
  if (!req) return
  if (req.input) {
    const value = input.value.trim()
    const invalid = req.input.validate?.(value) ?? null
    if (invalid) {
      inputError.value = invalid
      return
    }
    finish(value)
    return
  }
  finish(true)
}

function cancel() {
  finish(modal.current?.input ? null : false)
}
</script>

<template>
  <dialog
    ref="box"
    @close="cancel"
    @keydown.esc.prevent="cancel"
  >
    <div class="dialog-title">
      {{ modal.current?.title }}
    </div>
    <p
      v-if="modal.current?.message"
      class="modal-message"
    >
      {{ modal.current.message }}
    </p>
    <div v-if="modal.current?.input">
      <div class="field">
        <label
          v-if="modal.current.input.label"
          for="modalInput"
        >{{ modal.current.input.label }}</label>
        <input
          id="modalInput"
          v-model="input"
          type="text"
          :placeholder="modal.current.input.placeholder"
          autocomplete="off"
          @keydown.enter.prevent="submit"
        >
        <p
          v-if="inputError"
          class="field-error"
          role="alert"
        >
          {{ inputError }}
        </p>
      </div>
    </div>
    <div class="btn-row">
      <button
        type="button"
        class="btn btn-ghost"
        @click="cancel"
      >
        {{ COPY.cancel }}
      </button>
      <button
        ref="confirmButton"
        type="button"
        class="btn"
        :class="{ 'btn-danger': modal.current?.danger }"
        @click="submit"
      >
        {{ modal.current?.confirmText }}
      </button>
    </div>
  </dialog>
</template>

<style scoped>
.modal-message {
  color: var(--text-secondary);
  font-size: var(--fs-body);
  margin-bottom: var(--sp-4);
  white-space: pre-line;
}
</style>
