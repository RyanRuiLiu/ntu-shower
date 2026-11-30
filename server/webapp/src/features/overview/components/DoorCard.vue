<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { DoorView } from '@/api/types'
import { useServerNow } from '@/composables/useServerNow'
import { PLACEHOLDER } from '@/shared/constants'
import { fmtDateTime, fmtDuration, fmtTime } from '@/shared/time'
import { useToastStore } from '@/stores/toast'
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
 * 一张喷头卡：头部（编号/状态/上次使用）+ 水控板行（管理可见）+ 占用明细格。
 *
 * 明细格按状态增减——占用中的喷头给出学号、分配/开阀/关阀时刻与各项时长，
 * 时长按"当前时刻减开始时刻"每秒重算，只显示一个状态词判断不出喷头是否卡住。
 * 空闲时明细整个不渲染，卡片只剩头部一行。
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

/** 时间用正文色；正在走的时长用强调色；暂停计时单独一色——它与淋浴时长不是一回事。 */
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

const session = useSessionStore()
const water = useWaterStore()
const toast = useToastStore()

/** 每秒跳动的"服务端此刻"：时长都从它推导，不用浏览器时钟。 */
const now = useServerNow()

const occupied = computed(() => OCCUPIED.has(props.door.state))
const fields = computed(() => FIELDS[props.door.state] ?? [])
const stateLabel = computed(() => STATE_LABELS[props.door.state] ?? props.door.state)
const stateBadge = computed(() => STATE_BADGES[props.door.state] ?? '')

/** 水控行是管理面：登录后才渲染，访客不渲染，也不该看到控制按钮。 */
const admin = computed(() => session.active)
const found = computed(() => water.doorFor(props.door.door_no))
const pending = ref<'' | 'open' | 'close'>('')
const authEnabled = computed(() => canAuthorize(found.value?.door.status))
const cutEnabled = computed(() => canCut(found.value?.door.status))

async function control(action: 'open' | 'close') {
  if (pending.value) return
  pending.value = action
  const result = action === 'open' ? await water.open(props.door.door_no) : await water.close(props.door.door_no)
  pending.value = ''
  if (!result.ok) {
    toast.show(result.message, 'error')
    return
  }
  toast.show(waterActionResult(action, result.status), 'success')
}

function refreshWater() {
  if (water.loading) return
  void water.refresh().catch(() => {})
}

// 管理身份到位且本设备还没读过水控状态：拉一次
if (admin.value && !water.at) void water.refresh()

watch(
  () => admin.value,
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
    const seconds = door.state === 'paused' ? door.bath_time_s : door.bath_time_s + elapsedSince(door.in_time)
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
  <div
    class="door"
    :class="[door.state, { flash }]"
  >
    <div class="door-head">
      <span class="door-no">#{{ door.door_no }}</span>
      <span
        class="badge"
        :class="stateBadge"
      >{{ stateLabel }}</span>
      <span class="kv door-last-used">
        <span class="k">上次使用时间</span>
        <span class="v">{{ fmtDateTime(door.last_used_at) }}</span>
      </span>
    </div>

    <div
      v-if="admin"
      class="door-water"
    >
      <!-- 徽章即可重读入口：水控板状态是现场现读的硬件值，读失败点它重来 -->
      <button
        type="button"
        class="badge badge-water"
        :title="found ? waterStatusTitle(found.door.status) : water.loading ? WATER_COPY.loading : '点击重新读取水控板状态'"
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
      <div class="btn-row">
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
      </div>
    </div>

    <div
      v-if="admin"
      class="door-grid"
    >
      <div class="kv door-cell">
        <span class="k">水控板授权计时</span>
        <span class="v">{{ found ? fmtDuration(found.door.allopen_s) : PLACEHOLDER }}</span>
      </div>
      <div class="kv door-cell">
        <span class="k">水控板淋浴时长</span>
        <span class="v">{{ found ? fmtDuration(found.door.bath_s) : PLACEHOLDER }}</span>
      </div>
    </div>

    <div
      v-if="occupied"
      class="door-cert mono"
    >
      {{ door.cert_no || PLACEHOLDER }}
    </div>

    <div
      v-if="fields.length > 0"
      class="door-grid"
    >
      <div
        v-for="field in fields"
        :key="field"
        class="kv door-cell"
      >
        <span class="k">{{ LABELS[field] }}</span>
        <span
          class="v"
          :class="TONE[field]"
        >{{ valueOf(field) }}</span>
      </div>
    </div>
  </div>
</template>
