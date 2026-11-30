<script setup lang="ts">
import { computed } from 'vue'
import { deviceLabel } from '@/composables/useDeviceCells'

/**
 * 设备作用域编辑器：「全部设备」开关 + 按名勾选，登记与编辑共用同一形状。
 * 开关切到全部设备时勾选框整体禁用（等效全选）；指定模式下一台都没选
 * 视为未填写，由调用方报错。
 */
const props = defineProps<{
  devices: { device_id: string; name?: string; online?: boolean }[]
  modelValue: string[]
}>()

const emit = defineEmits<{ update: [value: string[]] }>()

const wildcard = computed(() => props.modelValue.includes('*'))

function setWildcard(on: boolean) {
  emit('update', on ? ['*'] : [])
}

function toggleDevice(id: string, on: boolean) {
  const next = new Set(props.modelValue.filter((item) => item !== '*'))
  if (on) next.add(id)
  else next.delete(id)
  emit('update', [...next])
}
</script>

<template>
  <div
    class="scope-group"
    role="group"
    aria-label="设备作用域"
  >
    <label class="scope-wildcard">
      <input
        type="checkbox"
        :checked="wildcard"
        @change="setWildcard(($event.target as HTMLInputElement).checked)"
      >
      <span>全部设备</span>
    </label>
    <div class="scope-devices">
      <label
        v-for="device in devices"
        :key="device.device_id"
        class="scope-device"
      >
        <input
          type="checkbox"
          :value="device.device_id"
          :checked="wildcard || modelValue.includes(device.device_id)"
          :disabled="wildcard"
          @change="toggleDevice(device.device_id, ($event.target as HTMLInputElement).checked)"
        >
        <span>{{ deviceLabel(device) }}</span>
      </label>
      <span
        v-if="devices.length === 0"
        class="muted"
      >暂无设备</span>
    </div>
  </div>
</template>

<style scoped>
.scope-group {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
}

.scope-wildcard {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-1);
  color: var(--text);
  cursor: pointer;
}

.scope-devices {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-1) var(--sp-3);
}

.scope-device {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-1);
  color: var(--dim);
  font-size: var(--fs-small);
  cursor: pointer;
}

.scope-device:has(input:disabled) {
  color: var(--muted);
  cursor: not-allowed;
}
</style>
