<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { ConfigSpecView, ConfigValue } from '@/api/types'

/**
 * 配置控件：形态由登记表的 kind 决定（bool/int/text/time/weekdays/text_map），
 * 键名、取值范围、默认值都来自登记表，这里不持有任何键表。
 *
 * text_map 的编辑草稿是组件内的原始文本：解析成功才向父级发值，格式错误
 * 就地提示并上报 error，保存被父级拦下。
 */
const props = defineProps<{
  spec: ConfigSpecView
  value: ConfigValue | undefined
  /** 设备覆盖视图下显示 继承/覆盖 徽标。 */
  showBadge: boolean
  overridden: boolean
}>()

const emit = defineEmits<{
  update: [value: ConfigValue | undefined]
  error: [hasError: boolean]
  reset: []
}>()

/** 星期的唯一取值表：ISO 1=周一……7=周日。 */
const WEEKDAY_OPTIONS = [
  { value: '1', label: '周一' },
  { value: '2', label: '周二' },
  { value: '3', label: '周三' },
  { value: '4', label: '周四' },
  { value: '5', label: '周五' },
  { value: '6', label: '周六' },
  { value: '7', label: '周日' },
]

const controlId = computed(() => `cfg-${props.spec.key}`)

const checked = computed(() => props.value === true)

const weekdays = computed(() => new Set(String(props.value ?? '').split(',').filter(Boolean)))

function toggleWeekday(day: string, on: boolean) {
  const next = new Set(weekdays.value)
  if (on) next.add(day)
  else next.delete(day)
  emit('update', [...next].sort().join(','))
}

function onNumber(event: Event) {
  const raw = (event.target as HTMLInputElement).value
  const parsed = Number(raw)
  // 清空 = 保留现值：载荷始终含全部键（覆盖式写入，缺键会被当成删除覆盖）
  emit('update', raw !== '' && Number.isFinite(parsed) ? parsed : undefined)
}

// ── text_map ──

const mapDraft = ref('')
const mapError = ref('')

function seedMapDraft() {
  const value = props.value
  mapDraft.value =
    value && typeof value === 'object' && !Array.isArray(value)
      ? Object.entries(value)
          .map(([k, v]) => `${k}=${v}`)
          .join('\n')
      : ''
  mapError.value = ''
}

watch(() => props.value, seedMapDraft, { immediate: true })

function onMapInput(event: Event) {
  const text = (event.target as HTMLTextAreaElement).value
  mapDraft.value = text
  const result: { [key: string]: string } = {}
  for (const line of text.split('\n')) {
    const trimmed = line.trim()
    if (!trimmed) continue
    const eq = trimmed.indexOf('=')
    if (eq <= 0) {
      mapError.value = `格式错误：${trimmed}（应为「学号=密码」）`
      emit('error', true)
      return
    }
    result[trimmed.slice(0, eq).trim()] = trimmed.slice(eq + 1).trim()
  }
  mapError.value = ''
  emit('error', false)
  emit('update', result)
}
</script>

<template>
  <div class="cfg-field">
    <div class="cfg-field-head">
      <label
        v-if="spec.kind === 'bool'"
        class="cfg-label"
        :for="controlId"
      >
        <input
          :id="controlId"
          type="checkbox"
          :checked="checked"
          @change="emit('update', ($event.target as HTMLInputElement).checked)"
        >
        <span>{{ spec.title }}</span>
      </label>
      <label
        v-else
        class="cfg-label"
        :for="controlId"
      >
        <span>{{ spec.title }}<span
          v-if="spec.unit"
          class="muted"
        >（{{ spec.unit }}）</span></span>
      </label>
      <span
        v-if="showBadge"
        class="cfg-badge"
        :class="overridden ? 'is-override' : 'is-inherit'"
      >{{ overridden ? '覆盖' : '继承' }}</span>
      <button
        type="button"
        class="btn btn-ghost btn-sm cfg-reset"
        title="恢复这一项为默认值"
        @click="emit('reset')"
      >
        恢复默认
      </button>
    </div>

    <input
      v-if="spec.kind === 'int'"
      :id="controlId"
      type="number"
      :min="spec.minimum ?? undefined"
      :max="spec.maximum ?? undefined"
      :value="typeof value === 'number' ? value : undefined"
      @input="onNumber"
    >
    <input
      v-else-if="spec.kind === 'time'"
      :id="controlId"
      type="time"
      step="60"
      :value="String(value ?? '')"
      @input="emit('update', ($event.target as HTMLInputElement).value)"
    >
    <select
      v-else-if="spec.kind === 'text' && spec.choices && spec.choices.length > 0"
      :id="controlId"
      :value="String(value ?? '')"
      @change="emit('update', ($event.target as HTMLSelectElement).value)"
    >
      <option
        v-for="choice in spec.choices"
        :key="choice"
        :value="choice"
        :selected="choice === value"
      >
        {{ choice }}
      </option>
    </select>
    <input
      v-else-if="spec.kind === 'text'"
      :id="controlId"
      type="text"
      spellcheck="false"
      :value="String(value ?? '')"
      @input="emit('update', ($event.target as HTMLInputElement).value)"
    >
    <div
      v-else-if="spec.kind === 'weekdays'"
      :id="controlId"
      class="weekday-group"
      role="group"
      :aria-label="spec.title"
    >
      <label
        v-for="option in WEEKDAY_OPTIONS"
        :key="option.value"
        class="weekday-option"
      >
        <input
          type="checkbox"
          :value="option.value"
          :checked="weekdays.has(option.value)"
          @change="toggleWeekday(option.value, ($event.target as HTMLInputElement).checked)"
        >
        {{ option.label }}
      </label>
    </div>
    <textarea
      v-else-if="spec.kind === 'text_map'"
      :id="controlId"
      v-model="mapDraft"
      rows="3"
      spellcheck="false"
      placeholder="学号=密码"
      @input="onMapInput"
    />
    <p
      v-if="mapError"
      class="field-error"
    >
      {{ mapError }}
    </p>
    <div class="cfg-desc">
      {{ spec.description }}
    </div>
  </div>
</template>

<style scoped>
.cfg-field {
  display: flex;
  flex-direction: column;
  gap: var(--sp-1);
}

.cfg-field-head {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  min-height: 28px;
}

.cfg-label {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-1);
  color: var(--text);
  font-size: var(--fs-body);
  cursor: pointer;
  min-width: 0;
}

.cfg-label input[type='checkbox'] {
  flex: none;
}

.cfg-badge {
  flex: none;
  padding: 0 var(--sp-2);
  border-radius: var(--radius-pill);
  font-size: var(--fs-micro);
  line-height: 16px;
}

.cfg-badge.is-override {
  background: var(--amber-bg);
  color: var(--amber);
}

.cfg-badge.is-inherit {
  background: var(--gray-bg);
  color: var(--dim);
}

.cfg-reset {
  margin-left: auto;
}

.cfg-desc {
  color: var(--muted);
  font-size: var(--fs-micro);
}

.weekday-group {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-1);
}

.weekday-option {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-1);
  padding: 2px 8px;
  border: 1px solid var(--border);
  border-radius: var(--radius-pill);
  color: var(--dim);
  font-size: var(--fs-small);
  cursor: pointer;
}

.weekday-option:hover {
  color: var(--text);
}

.weekday-option input {
  width: 13px;
  height: 13px;
}
</style>
