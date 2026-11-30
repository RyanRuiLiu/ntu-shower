<script setup lang="ts">
import type { Component } from 'vue'
import { AlertCircle, CheckCircle2, Info, X } from 'lucide-vue-next'
import { useToastStore, type ToastKind } from '@/stores/toast'

/**
 * 全局通知：右下角堆叠，按严重度着色，可手动关闭，悬停暂停自动关闭。
 * 错误用 role=alert 立即播报，其余走 role=status。
 */
const toast = useToastStore()

const ICONS: Record<ToastKind, Component> = {
  info: Info,
  success: CheckCircle2,
  error: AlertCircle,
}
</script>

<template>
  <TransitionGroup
    name="toast"
    tag="div"
    class="toast-region"
    aria-label="通知"
  >
    <div
      v-for="item in toast.items"
      :key="item.id"
      class="toast"
      :class="`toast-${item.kind}`"
      :role="item.kind === 'error' ? 'alert' : 'status'"
      @mouseenter="toast.pause(item.id)"
      @mouseleave="toast.resume(item.id)"
    >
      <component
        :is="ICONS[item.kind]"
        class="toast-icon"
        :size="16"
        aria-hidden="true"
      />
      <span class="toast-message">{{ item.message }}</span>
      <button
        type="button"
        class="toast-close"
        aria-label="关闭通知"
        @click="toast.dismiss(item.id)"
      >
        <X
          :size="14"
          aria-hidden="true"
        />
      </button>
    </div>
  </TransitionGroup>
</template>
