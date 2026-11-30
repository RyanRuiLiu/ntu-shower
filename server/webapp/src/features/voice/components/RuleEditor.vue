<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { ArrowDown, ArrowUp } from 'lucide-vue-next'
import type {
  DoorEventKind,
  TimeWindow,
  VoiceAssetView,
  VoiceEventView,
  VoiceRuleView,
  VoiceSegment,
  VoiceSpecView,
} from '@/api/types'
import { problemText } from '@/shared/outcome'
import { useToastStore } from '@/stores/toast'
import { api } from '@/api'
import DeviceScopeEditor from '@/shared/DeviceScopeEditor.vue'
import { fmtMs } from '../format'
import { playResolved, stopPreview } from '../preview'

/**
 * 语音规则编辑器：设备作用域、学号（通配/排除）、事件勾选、生效时段、
 * 播报分段（音频/数字/停顿）、音量与启用。分段上限、音量边界、停顿边界、
 * 学号位数上限全部来自登记表；编辑既有规则与新建共用同一条表单。
 */
const props = defineProps<{
  spec: VoiceSpecView | null
  events: VoiceEventView[]
  assets: VoiceAssetView[]
  devices: { device_id: string; name?: string; online?: boolean }[]
  editingRule: VoiceRuleView | null
}>()

const emit = defineEmits<{ saved: []; cancel: [] }>()

const toast = useToastStore()

const scope = ref<string[]>([])
const certWildcard = ref(false)
const certText = ref('')
const selectedEvents = ref<DoorEventKind[]>([])
const timeUnlimited = ref(true)
const timeWindows = ref<TimeWindow[]>([])
const segments = ref<VoiceSegment[]>([])
const volume = ref<number | null>(null)
const enabled = ref(true)

const WEEKDAYS = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']

const phases = computed(() => [...new Set(props.events.map((item) => item.phase || '其它'))])

function eventsOfPhase(phase: string): VoiceEventView[] {
  return props.events.filter((item) => (item.phase || '其它') === phase)
}

/** 数字素材只读数字字符；模板提示里明确这一点，缺素材就地提醒。 */
const segmentHint = computed(() => {
  if (!props.spec) return ''
  const hasDoor = segments.value.some((item) => item.kind === 'digits' && item.source === 'door_no')
  const hasCert = segments.value.some((item) => item.kind === 'digits' && item.source === 'cert_no')
  if (!hasDoor && !hasCert) return '喷头号按数值念；学号逐位念，结尾字母不发音。'
  const digits = new Set((props.spec.digits ?? []).map(Number))
  const missing = [...Array(10).keys()].filter((digit) => !digits.has(digit))
  if (missing.length) return `数字素材缺 ${missing.join('、')}；保存前请先上传。`
  if (hasDoor) {
    const missingUnits = (props.spec.units ?? []).filter((unit) => !new Set(props.assets.filter((a) => a.unit).map((a) => a.unit)).has(unit))
    if (missingUnits.length) return `单位素材缺 ${missingUnits.join('、')}；喷头号按数值念需要这些单位。`
  }
  return '喷头号按数值念；学号逐位念，结尾字母不发音。'
})

function seedForm(rule: VoiceRuleView | null) {
  scope.value = rule ? [...rule.devices] : [props.devices[0]?.device_id ?? '*']
  certWildcard.value = rule ? rule.certs.includes('*') : false
  certText.value = rule ? (certWildcard.value ? (rule.exempt ?? []).join('\n') : rule.certs.join('\n')) : ''
  selectedEvents.value = rule ? [...rule.events] : []
  timeUnlimited.value = rule ? rule.time_windows.length === 0 : true
  timeWindows.value = rule ? rule.time_windows.map((window) => ({ ...window })) : []
  segments.value = rule ? rule.segments.map((item) => ({ ...item })) : []
  volume.value = rule ? rule.volume : (props.spec?.volume.default ?? null)
  enabled.value = rule ? rule.enabled : true
}

watch(
  () => props.editingRule,
  (rule) => {
    seedForm(rule)
  },
  { immediate: true },
)

watch(
  () => props.devices,
  () => {
    // 设备清单变化（含切换选中设备）且处于未编辑默认态：默认作用域跟到当前设备
    if (!props.editingRule) scope.value = [props.devices[0]?.device_id ?? '*']
  },
)

// ── 学号 ──

const certHint = computed(() =>
  certWildcard.value
    ? '排除名单：一行一个学号，这些人不播这条规则（可能命中其它规则）。'
    : '一行一个学号；这些学号都会播这条规则。',
)

/** 学号框按空白与常见分隔符切分（「一行一个」是主形状，贴进逗号分隔也能认）。 */
function readCertLines(): string[] {
  const seen = new Set<string>()
  const lines: string[] = []
  for (const raw of certText.value.split(/[\s,，;；、]+/)) {
    const item = raw.trim()
    if (item && !seen.has(item)) {
      seen.add(item)
      lines.push(item)
    }
  }
  return lines
}

// ── 生效时段 ──

function addTimeWindow() {
  if (!props.spec || timeWindows.value.length >= props.spec.max_time_windows) {
    // props.spec 的收窄不跨语句：这里只做判断，不重复取值
    toast.show(`失败 · 最多 ${props.spec?.max_time_windows ?? 0} 个时段`, 'error')
    return
  }
  timeWindows.value = [...timeWindows.value, { days: [1, 2, 3, 4, 5, 6, 7], start: '', end: '' }]
}

function removeTimeWindow(index: number) {
  timeWindows.value = timeWindows.value.filter((_, i) => i !== index)
}

function readTimeWindows(): TimeWindow[] {
  if (timeUnlimited.value) return []
  if (timeWindows.value.length === 0) throw new Error('请至少添加一个时段，或勾选不限时段')
  for (const window of timeWindows.value) {
    if (window.days.length === 0) throw new Error('每个时段至少选择一天')
    if (!window.start || !window.end) throw new Error('每个时段都要填写开始和结束时刻')
    if (window.start === window.end) throw new Error('时段的开始和结束时刻不能相同')
  }
  return timeWindows.value
}

// ── 分段 ──

function addSegment(kind: 'asset' | 'digits' | 'pause') {
  const maxSegments = props.spec?.max_segments ?? 0
  if (segments.value.length >= maxSegments) {
    toast.show(`失败 · 分段最多 ${maxSegments} 个`, 'error')
    return
  }
  if (kind === 'asset') {
    if (props.assets.length === 0) {
      toast.show('失败 · 先在「音频素材」里上传音频', 'error')
      return
    }
    segments.value = [...segments.value, { kind: 'asset', asset_id: props.assets[0].asset_id }]
  } else if (kind === 'digits') {
    segments.value = [...segments.value, { kind: 'digits', source: 'door_no', length: null }]
  } else {
    segments.value = [...segments.value, { kind: 'pause', ms: 500 }]
  }
}

function moveSegment(index: number, delta: -1 | 1) {
  const next = [...segments.value]
  const target = index + delta
  if (target < 0 || target >= next.length) return
  ;[next[index], next[target]] = [next[target], next[index]]
  segments.value = next
}

function removeSegment(index: number) {
  segments.value = segments.value.filter((_, i) => i !== index)
}

function onSegmentChange(index: number, patch: Partial<VoiceSegment>) {
  segments.value = segments.value.map((item, i) => (i === index ? ({ ...item, ...patch } as VoiceSegment) : item))
}

// ── 校验与提交 ──

function buildPayload() {
  const deviceIds = scope.value.filter((item) => item !== '*')
  const wildcard = scope.value.includes('*')
  const certs = certWildcard.value ? ['*'] : readCertLines()
  const exempt = certWildcard.value ? readCertLines() : []
  if (!wildcard && deviceIds.length === 0) {
    toast.show('失败 · 请选择设备（或勾选全部设备）', 'error')
    return null
  }
  if (certs.length === 0) {
    toast.show('失败 · 请填写学号（或勾选全部学号）', 'error')
    return null
  }
  const selected = selectedEvents.value
  if (selected.length === 0) {
    toast.show('失败 · 请勾选至少一个事件', 'error')
    return null
  }
  let timeWindowsPayload: TimeWindow[]
  try {
    timeWindowsPayload = readTimeWindows()
  } catch (error) {
    toast.show(`失败 · ${(error as Error).message}`, 'error')
    return null
  }
  if (segments.value.length === 0) {
    toast.show('失败 · 请至少添加一个分段', 'error')
    return null
  }
  return {
    devices: wildcard ? ['*'] : deviceIds,
    certs,
    events: selected,
    time_windows: timeWindowsPayload,
    segments: segments.value.map((item) => ({ ...item })),
    volume: Number(volume.value),
    enabled: enabled.value,
    exempt_cert_nos: exempt,
  }
}

const saving = ref(false)

async function save() {
  if (saving.value) return
  const payload = buildPayload()
  if (!payload) return
  saving.value = true
  try {
    if (props.editingRule) {
      await api.updateVoiceRule(props.editingRule.id, payload)
      toast.show('已保存；在线目标设备已排入素材预下载', 'success')
    } else {
      await api.createVoiceRule(payload)
      toast.show('已新建；在线目标设备已排入素材预下载', 'success')
    }
    emit('saved')
  } catch (error) {
    toast.show(problemText(error), 'error')
  } finally {
    saving.value = false
  }
}

function cancel() {
  emit('cancel')
}

// ── 预览 ──

function sampleCert(): string {
  const certs = certWildcard.value ? ['*'] : readCertLines()
  if (!props.spec) return ''
  return certs.includes('*') ? (props.spec.sample_cert_no ?? '') : (certs[0] ?? '')
}

async function preview() {
  if (segments.value.length === 0) {
    toast.show('失败 · 请至少添加一个分段', 'error')
    return
  }
  try {
    const result = await api.previewVoiceRule({
      segments: segments.value,
      event: selectedEvents.value[0] ?? props.events[0]?.value,
      cert_no: sampleCert(),
      door_no: 1,
    })
    toast.show(`预览：${result.summary}（共 ${fmtMs(result.total_ms)}）`)
    await playResolved(result.segments)
  } catch (error) {
    toast.show(problemText(error), 'error')
  }
}

// 离开页面即停：试听音频不能在组件卸载后继续响
onUnmounted(stopPreview)
</script>

<template>
  <div class="panel-body">
    <div class="field">
      <span class="field-label">设备</span>
      <DeviceScopeEditor
        :devices="devices"
        :model-value="scope"
        @update="scope = $event"
      />
    </div>
    <div class="field">
      <label for="voiceCert">学号</label>
      <label class="check-line">
        <input
          v-model="certWildcard"
          type="checkbox"
        >
        <span>全部学号（不限学号；下方名单变成排除名单）</span>
      </label>
      <textarea
        id="voiceCert"
        v-model="certText"
        rows="3"
        placeholder="一行一个学号"
      />
      <div class="hint">
        {{ certHint }}
      </div>
    </div>
    <div class="field">
      <span class="field-label">事件（可勾多个）</span>
      <div
        v-for="phase in phases"
        :key="phase"
        class="event-group"
        role="group"
        :aria-label="phase"
      >
        <span class="muted">{{ phase }}</span>
        <div class="event-rows">
          <label
            v-for="item in eventsOfPhase(phase)"
            :key="item.value"
            class="event-option"
            :title="item.description"
          >
            <input
              v-model="selectedEvents"
              type="checkbox"
              :value="item.value"
            >
            <span>{{ item.label }}</span>
          </label>
        </div>
      </div>
    </div>
    <div class="field">
      <span class="field-label">生效时段</span>
      <label class="check-line">
        <input
          v-model="timeUnlimited"
          type="checkbox"
        >
        <span>不限时段</span>
      </label>
      <template v-if="!timeUnlimited">
        <div
          v-for="(window, index) in timeWindows"
          :key="index"
          class="time-window"
        >
          <div class="weekday-group">
            <label
              v-for="(label, dayIndex) in WEEKDAYS"
              :key="label"
              class="weekday-option"
            >
              <input
                v-model="window.days"
                type="checkbox"
                :value="dayIndex + 1"
              >
              <span>{{ label }}</span>
            </label>
          </div>
          <div class="btn-row">
            <input
              v-model="window.start"
              type="time"
              aria-label="开始时刻"
            >
            <span class="muted">至</span>
            <input
              v-model="window.end"
              type="time"
              aria-label="结束时刻"
            >
            <button
              type="button"
              class="btn btn-danger btn-sm"
              @click="removeTimeWindow(index)"
            >
              移除
            </button>
          </div>
        </div>
        <div class="btn-row">
          <button
            type="button"
            class="btn btn-ghost btn-sm"
            @click="addTimeWindow"
          >
            添加时段
          </button>
        </div>
      </template>
      <div class="hint">
        跨天按开始日算；结束时刻不含。按服务端当地时间判断。
      </div>
    </div>
    <div class="hint">
      匹配优先级：设备具体 → 学号具体 → 同档集合更小 → 时段更紧。完全同优先级且目标与时段都重叠的规则不能保存。
    </div>
    <div class="field">
      <span class="field-label">播报分段</span>
      <div class="seg-editor">
        <div
          v-if="segments.length === 0"
          class="empty"
        >
          还没有分段；用下方按钮添加音频、数字或停顿
        </div>
        <div
          v-for="(segment, index) in segments"
          :key="index"
          class="seg-row"
        >
          <template v-if="segment.kind === 'asset'">
            <span class="seg-kind">音频</span>
            <select
              :value="segment.asset_id"
              :aria-label="`第 ${index + 1} 段的音频素材`"
              @change="onSegmentChange(index, { asset_id: ($event.target as HTMLSelectElement).value })"
            >
              <option
                v-for="asset in assets"
                :key="asset.asset_id"
                :value="asset.asset_id"
                :selected="asset.asset_id === segment.asset_id"
              >
                {{ asset.name }}
              </option>
            </select>
          </template>
          <template v-else-if="segment.kind === 'digits'">
            <span class="seg-kind">数字</span>
            <select
              :value="segment.source"
              :aria-label="`第 ${index + 1} 段的数字来源`"
              @change="
                onSegmentChange(index, {
                  source: ($event.target as HTMLSelectElement).value as 'door_no' | 'cert_no',
                  length: null,
                })
              "
            >
              <option value="door_no">
                喷头号（按数值）
              </option>
              <option value="cert_no">
                学号（逐位）
              </option>
            </select>
            <input
              v-if="segment.source === 'cert_no'"
              type="number"
              min="1"
              :max="spec?.max_digits_length ?? undefined"
              :value="segment.length ?? undefined"
              placeholder="全部位数"
              :aria-label="`第 ${index + 1} 段取学号的位数（留空为全部位数）`"
              @input="
                onSegmentChange(index, {
                  length: ($event.target as HTMLInputElement).value ? Number(($event.target as HTMLInputElement).value) : null,
                })
              "
            >
            <span
              v-else
              class="muted"
            >按数值</span>
          </template>
          <template v-else>
            <span class="seg-kind">停顿</span>
            <input
              type="number"
              :min="spec?.min_pause_ms ?? 0"
              :max="spec?.max_pause_ms ?? undefined"
              step="100"
              :value="segment.ms"
              :aria-label="`第 ${index + 1} 段停顿时长（毫秒）`"
              @input="onSegmentChange(index, { ms: Number(($event.target as HTMLInputElement).value) })"
            >
            <span class="muted">毫秒</span>
          </template>
          <div class="btn-row">
            <button
              type="button"
              class="btn btn-ghost btn-sm"
              :disabled="index === 0"
              :aria-label="`上移第 ${index + 1} 段`"
              @click="moveSegment(index, -1)"
            >
              <ArrowUp
                :size="14"
                aria-hidden="true"
              />
            </button>
            <button
              type="button"
              class="btn btn-ghost btn-sm"
              :disabled="index === segments.length - 1"
              :aria-label="`下移第 ${index + 1} 段`"
              @click="moveSegment(index, 1)"
            >
              <ArrowDown
                :size="14"
                aria-hidden="true"
              />
            </button>
            <button
              type="button"
              class="btn btn-danger btn-sm"
              :aria-label="`移除第 ${index + 1} 段`"
              @click="removeSegment(index)"
            >
              移除
            </button>
          </div>
        </div>
      </div>
      <div class="btn-row">
        <button
          type="button"
          class="btn btn-ghost btn-sm"
          @click="addSegment('asset')"
        >
          加音频
        </button>
        <button
          type="button"
          class="btn btn-ghost btn-sm"
          @click="addSegment('digits')"
        >
          加数字
        </button>
        <button
          type="button"
          class="btn btn-ghost btn-sm"
          @click="addSegment('pause')"
        >
          加停顿
        </button>
      </div>
      <div class="hint">
        {{ segmentHint }}
      </div>
    </div>
    <div class="field">
      <label for="voiceVolume">音量<span
        v-if="spec"
        class="muted"
      >（{{ spec.volume.minimum }}–{{ spec.volume.maximum }}）</span></label>
      <input
        id="voiceVolume"
        v-model.number="volume"
        type="number"
        step="1"
        :min="spec?.volume.minimum ?? undefined"
        :max="spec?.volume.maximum ?? undefined"
      >
      <div class="muted">
        0 为静音；播放结束后恢复设备原音量。
      </div>
    </div>
    <div class="field">
      <label class="check-line">
        <input
          v-model="enabled"
          type="checkbox"
        >
        <span>启用</span>
      </label>
    </div>
    <div class="btn-row">
      <button
        type="button"
        class="btn btn-sm"
        :disabled="saving"
        @click="save"
      >
        {{ saving ? '正在保存…' : editingRule ? '保存修改' : '新增' }}
      </button>
      <button
        v-if="editingRule"
        type="button"
        class="btn btn-ghost btn-sm"
        @click="cancel"
      >
        取消编辑
      </button>
      <button
        type="button"
        class="btn btn-ghost btn-sm"
        @click="preview"
      >
        预览
      </button>
    </div>
  </div>
</template>

<style scoped>
.check-line {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-1);
  color: var(--text);
  cursor: pointer;
}

.event-group {
  display: flex;
  flex-direction: column;
  gap: var(--sp-1);
  padding: var(--sp-1) 0;
}

.event-rows {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-1) var(--sp-3);
}

.event-option {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-1);
  color: var(--dim);
  font-size: var(--fs-small);
  cursor: pointer;
}

.time-window {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
  padding: var(--sp-2);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  margin-bottom: var(--sp-2);
}

.seg-editor {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
}

.seg-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--sp-2);
  padding: var(--sp-2);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
}

.seg-kind {
  flex: none;
  color: var(--muted);
  font-size: var(--fs-small);
}

.seg-row select,
.seg-row input {
  flex: 0 1 160px;
  min-width: 0;
  height: var(--control-h-sm);
  font-size: var(--fs-small);
}

.seg-row .btn-row {
  margin-left: auto;
}
</style>
