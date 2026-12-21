<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { api } from '@/api'
import type { DoorView } from '@/api/types'
import { useServerNow } from '@/composables/useServerNow'
import { COPY, NEED_DEVICE } from '@/shared/copy'
import { PLACEHOLDER } from '@/shared/constants'
import { outcomeText } from '@/shared/outcome'
import { fmtDateTime, fmtDuration, fmtTime } from '@/shared/time'
import { useToastStore } from '@/stores/toast'
import { useDevicesStore } from '@/stores/devices'
import { useSessionStore } from '@/stores/session'
import { useWaterStore } from '@/stores/water'
import { DOOR_STATE_LABELS } from '../utils/doorState'
import {
  WATER_COPY,
  canAuthorize,
  canCut,
  waterActionResult,
  waterStatusText,
  waterStatusTitle,
} from '@/features/water/copy'

/**
 * 喷头卡片：头部（编号、状态、上次使用）、水控板行（管理可见）、占用明细字段与释放按钮。
 *
 * 明细字段按状态增减：占用中的喷头显示学号、分配、开阀、关阀时刻与各项时长，
 * 时长按"当前时刻减开始时刻"每秒重新计算，仅显示状态词无法判断喷头是否异常。
 * 空闲时不渲染明细，卡片仅显示头部一行。释放按钮与水控按钮同行，按 session:release
 * 权限与设备范围显示，仅可释放状态（paused，或 waiting 且 bath_time_s = 0）可用。
 */
const props = defineProps<{ door: DoorView }>()

const OCCUPIED = new Set(['waiting', 'bathing', 'paused'])

const FIELDS: Record<string, string[]> = {
  waiting: ['open_time', 'assigned'],
  bathing: ['open_time', 'assigned', 'in_time', 'bath'],
  paused: ['open_time', 'assigned', 'in_time', 'bath', 'close_time', 'pause'],
}

const LABELS: Record<string, string> = {
  open_time: '分配时间',
  assigned: '分配时长',
  in_time: '开阀时间',
  bath: '淋浴时长',
  close_time: '关阀时间',
  pause: '暂停时长',
}

/** 时刻使用正文色，计时中的时长使用强调色，暂停计时单独配色，与淋浴时长含义不同。 */
const TONE: Record<string, string> = {
  open_time: 'time',
  in_time: 'time',
  close_time: 'time',
  assigned: 'live',
  bath: 'running',
  pause: 'warn',
}

const STATE_LABELS: Record<string, string> = DOOR_STATE_LABELS

const STATE_BADGES: Record<string, string> = {
  free: 'badge-green',
  selected: 'badge-purple',
  waiting: 'badge-blue',
  bathing: 'badge-amber',
  paused: 'badge-orange',
}

const RELEASE_COPY = {
  label: '释放喷头',
  title:
    '提前写入关阀时间，由浴室 App 超时分支完成结算或清库；已暂停可能产生费用，等待开阀不产生费用；超时未确认时提前写入的关阀时间不恢复，设备恢复后可能继续自动结算',
} as const

const devices = useDevicesStore()
const session = useSessionStore()
const water = useWaterStore()
const toast = useToastStore()

/** 每秒跳动的"服务端此刻"：时长都从它推导，不用浏览器时钟。 */
const now = useServerNow()

const occupied = computed(() => OCCUPIED.has(props.door.state))
const fields = computed(() => FIELDS[props.door.state] ?? [])
const stateLabel = computed(() => STATE_LABELS[props.door.state] ?? props.door.state)
const stateBadge = computed(() => STATE_BADGES[props.door.state] ?? '')

/** 水控状态读取与直控要求相应权限且当前设备在成员设备范围内。 */
const canReadWater = computed(
  () => session.canAccess(['water:read']) && session.inDeviceScope(devices.deviceId),
)
const canWriteWater = computed(
  () => session.canAccess(['water:write']) && session.inDeviceScope(devices.deviceId),
)
/** 释放权限与设备范围判定与水控一致，按钮常驻显示，仅可释放状态可用。 */
const canRelease = computed(
  () => session.canAccess(['session:release']) && session.inDeviceScope(devices.deviceId),
)
const releaseEnabled = computed(
  () =>
    props.door.state === 'paused' ||
    (props.door.state === 'waiting' && props.door.bath_time_s === 0),
)
const found = computed(() => water.doorFor(props.door.door_no))
const pending = ref<'' | 'open' | 'close' | 'release'>('')
const authEnabled = computed(() => canAuthorize(found.value?.door.status))
const cutEnabled = computed(() => canCut(found.value?.door.status))

async function control(action: 'open' | 'close') {
  if (pending.value) return
  pending.value = action
  const result =
    action === 'open' ? await water.open(props.door.door_no) : await water.close(props.door.door_no)
  pending.value = ''
  if (!result.ok) {
    toast.show(
      result.message.startsWith('失败 · ') ? result.message : `失败 · ${result.message}`,
      'error',
    )
    return
  }
  toast.show(`已完成 · ${waterActionResult(action, result.status)}`, 'success')
}

async function releaseDoor() {
  if (pending.value) return
  const deviceId = devices.deviceId
  if (!deviceId) {
    toast.showFailure(NEED_DEVICE)
    return
  }
  pending.value = 'release'
  try {
    const result = await api.release(deviceId, { door_no: props.door.door_no })
    if (deviceId !== devices.deviceId) {
      toast.showFailure(COPY.deviceSwitched)
      return
    }
    toast.show(outcomeText(result), result.status === 'ok' ? 'success' : 'error')
  } catch (error) {
    if (deviceId !== devices.deviceId) {
      toast.showFailure(COPY.deviceSwitched)
      return
    }
    toast.showError(error)
  } finally {
    pending.value = ''
  }
}

function refreshWater() {
  if (water.loading) return
  void water.refresh().catch(() => {})
}

// 具备水控读取权限且本设备还没读过水控状态：拉一次
if (canReadWater.value && !water.at) void water.refresh().catch(() => {})

watch(
  () => canReadWater.value,
  (active) => {
    if (active && !water.at) void water.refresh().catch(() => {})
  },
)

function elapsedSince(from: string | null | undefined): number {
  if (!from) return 0
  const at = Date.parse(from)
  return Number.isNaN(at) ? 0 : Math.max(0, (now.value - at) / 1000)
}

function durationOf(field: string): string {
  const door = props.door
  if (field === 'assigned') {
    return occupied.value ? fmtDuration(elapsedSince(door.open_time)) : ''
  }
  if (field === 'bath') {
    if (door.state !== 'bathing' && door.state !== 'paused') return ''
    // 暂停期间出水时钟停走，只算已累计的秒数
    const seconds =
      door.state === 'paused' ? door.bath_time_s : door.bath_time_s + elapsedSince(door.in_time)
    return fmtDuration(seconds)
  }
  if (field === 'pause') {
    return door.state === 'paused' ? fmtDuration(elapsedSince(door.close_time)) : ''
  }
  return ''
}

function valueOf(field: string): string {
  if (field === 'assigned' || field === 'bath' || field === 'pause') return durationOf(field)
  return fmtTime(props.door[field as 'open_time' | 'in_time' | 'close_time'])
}

/** 状态刚变化时闪现一次底色：不盯屏幕也能注意到哪台变了。 */
const flash = ref(false)
watch(
  () => props.door.state,
  () => {
    flash.value = true
    window.setTimeout(() => {
      flash.value = false
    }, 900)
  },
)
</script>

<template>
  <div class="door" :class="[door.state, { flash }]">
    <div class="door-head">
      <span class="door-no">#{{ door.door_no }}</span>
      <span class="badge" :class="stateBadge">{{ stateLabel }}</span>
      <span class="kv door-last-used">
        <span class="k">上次使用时间</span>
        <span class="v">{{ fmtDateTime(door.last_used_at) }}</span>
      </span>
    </div>

    <div v-if="canReadWater || canWriteWater || canRelease" class="door-water">
      <!-- 徽章即可重读入口：水控板状态是现场现读的硬件值，读失败点它重来 -->
      <button
        v-if="canReadWater"
        type="button"
        class="badge badge-water"
        :title="
          found
            ? waterStatusTitle(found.door.status)
            : water.loading
              ? WATER_COPY.loading
              : '点击重新读取水控板状态'
        "
        @click="refreshWater()"
      >
        水控板
        {{
          water.loading && !found
            ? WATER_COPY.loading
            : found
              ? waterStatusText(found.door.status)
              : water.error
                ? WATER_COPY.failed
                : WATER_COPY.notRead
        }}
      </button>
      <div v-if="canWriteWater || canRelease" class="btn-row">
        <template v-if="canWriteWater">
          <button
            type="button"
            class="btn btn-sm"
            :disabled="pending !== '' || !authEnabled"
            :title="WATER_COPY.authorizeTitle"
            @click="control('open')"
          >
            {{ WATER_COPY.authorize }}
          </button>
          <button
            type="button"
            class="btn btn-ghost btn-sm"
            :disabled="pending !== '' || !cutEnabled"
            :title="WATER_COPY.cutTitle"
            @click="control('close')"
          >
            {{ WATER_COPY.cut }}
          </button>
        </template>
        <button
          v-if="canRelease"
          type="button"
          class="btn btn-ghost btn-sm"
          :disabled="pending !== '' || !releaseEnabled"
          :title="RELEASE_COPY.title"
          @click="releaseDoor"
        >
          {{ RELEASE_COPY.label }}
        </button>
      </div>
    </div>

    <div v-if="canReadWater" class="door-grid">
      <div class="kv door-cell">
        <span class="k">水控板授权计时</span>
        <span class="v">{{ found ? fmtDuration(found.door.allopen_s) : PLACEHOLDER }}</span>
      </div>
      <div class="kv door-cell">
        <span class="k">水控板淋浴时长</span>
        <span class="v">{{ found ? fmtDuration(found.door.bath_s) : PLACEHOLDER }}</span>
      </div>
    </div>

    <div v-if="occupied" class="door-cert mono">
      {{ door.cert_no || PLACEHOLDER }}
    </div>

    <div v-if="fields.length > 0" class="door-grid">
      <div v-for="field in fields" :key="field" class="kv door-cell">
        <span class="k">{{ LABELS[field] }}</span>
        <span class="v" :class="TONE[field]">{{ valueOf(field) }}</span>
      </div>
    </div>
  </div>
</template>

<style scoped>
.door {
  position: relative;
  padding: var(--sp-3) var(--sp-4);
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  transition: border-color var(--t-fast);
}

.door:hover {
  border-color: var(--muted);
}

/* 状态由头部彩色药丸表达，不再另画左侧色条 */
.door-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sp-1) var(--sp-3);
}

.door-no {
  font-family: var(--font-mono);
  font-size: var(--fs-title);
  font-weight: 600;
}

.door-last-used {
  margin-left: auto;
  text-align: right;
}

.door-last-used .k {
  display: block;
  padding: 0;
}

.door-last-used .k,
.door-last-used .v {
  white-space: nowrap;
}

.door-last-used .v {
  color: var(--dim);
  font-family: var(--font-mono);
  font-size: var(--fs-small);
}

/* ── 占用明细：两列网格；数值一律等宽，时间用正文色，正在走的时长用强调色 ── */
.door-cert {
  margin-top: var(--sp-2);
  color: var(--text);
  font-family: var(--font-mono);
  font-size: var(--fs-body);
  letter-spacing: 0.3px;
}

.door-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--sp-1) var(--sp-3);
  margin-top: var(--sp-2);
}

/* 窄屏单列卡片放不下两列明细时改为单列，避免标签与值挤压 */
@media (max-width: 400px) {
  .door-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}

.door-cell .k,
.door-cell .v {
  white-space: nowrap;
}

.door-cell .v {
  font-family: var(--font-mono);
  font-size: var(--fs-small);
}

.door-cell .v.time {
  color: var(--text);
}

.door-cell .v.live,
.door-cell .v.running {
  color: var(--accent);
}

.door-cell .v.warn {
  color: var(--amber);
}

/* 状态刚变化的一次性闪现：底色脉冲一下再退去 */
.door.flash {
  animation: door-flash 900ms ease-out;
}

@keyframes door-flash {
  0% {
    background: var(--elevated);
  }

  100% {
    background: var(--surface);
  }
}

/* ── 水控行（管理可见）：徽章与按钮同行，按钮靠右；窄卡片整行按钮折到下一行 ── */
.door-water {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sp-2) var(--sp-3);
  margin-top: var(--sp-2);
}

.door-water .btn-row {
  flex-wrap: nowrap;
  margin-left: auto;
}

.door-water + .door-grid {
  margin-top: var(--sp-2);
}
</style>
