<script setup lang="ts">
import { AlertCircle, Loader2 } from 'lucide-vue-next'
import { COPY } from '@/shared/copy'

/**
 * 异步数据面的状态壳：loading / error / ready 三态。
 *
 * 状态区是有版式的块（图标 + 标题 + 描述 + 操作），不是一行字；
 * empty 不在这里——空态的内容每个视图各不相同，视图在 ready 分支里
 * 用 [EmptyState] 自行渲染。
 */
defineProps<{
  status: 'loading' | 'ready' | 'error'
  errorText?: string
}>()

const emit = defineEmits<{ retry: [] }>()
</script>

<template>
  <div
    v-if="status === 'loading'"
    class="state-block"
    aria-live="polite"
    role="status"
  >
    <Loader2
      class="state-spinner"
      :size="22"
      aria-hidden="true"
    />
    <span class="state-title">{{ COPY.loading }}</span>
  </div>
  <div
    v-else-if="status === 'error'"
    class="state-block"
    role="alert"
  >
    <AlertCircle
      class="state-icon"
      :size="28"
      aria-hidden="true"
    />
    <span class="state-title">{{ COPY.loadFailed }}</span>
    <span
      v-if="errorText"
      class="state-desc"
    >{{ errorText }}</span>
    <button
      type="button"
      class="btn btn-ghost btn-sm"
      @click="emit('retry')"
    >
      {{ COPY.retry }}
    </button>
  </div>
  <template v-else>
    <slot />
  </template>
</template>

<style scoped>
.state-block {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: var(--sp-2);
  padding: var(--sp-6) var(--sp-5);
  text-align: center;
  /* 撑满所在容器（.page 为列向 flex）：所有页面的加载/错误块统一垂直居中 */
  flex: 1 1 auto;
  align-self: stretch;
}

.state-icon {
  color: var(--amber);
  margin-bottom: var(--sp-1);
}

.state-title {
  color: var(--text);
  font-size: var(--fs-body);
  font-weight: 600;
}

.state-desc {
  color: var(--muted);
  font-size: var(--fs-small);
  max-width: 420px;
  overflow-wrap: anywhere;
}

.state-block .btn {
  margin-top: var(--sp-2);
}

.state-spinner {
  color: var(--accent);
  animation: spin 0.8s linear infinite;
  margin-bottom: var(--sp-1);
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
