<script setup lang="ts">
import { computed } from 'vue'
import DoorCard from '../components/DoorCard.vue'
import JobsBoard from '../components/JobsBoard.vue'
import SessionActions from '../components/SessionActions.vue'
import EmptyState from '@/components/EmptyState.vue'
import StateViews from '@/components/StateViews.vue'
import { COPY } from '@/shared/copy'
import { problemText } from '@/shared/outcome'
import { useDevicesStore } from '@/stores/devices'
import { useDoorsStore } from '@/stores/doors'
import { useSessionStore } from '@/stores/session'
import { KPI_STATES } from '../utils/doorState'

/**
 * 概览：喷头状态的公开展示面（KPI 六格 + 喷头卡片墙）。
 * 访客与登录者看到同一份数据；管理操作在各自的 feature 里。
 *
 * 设备切换后的喷头状态重新加载在 App 层统一处理：顶栏切设备在任何页面都可用，
 * 本页在别的页面切完再进入时不会收到一次新的 deviceId 变化。
 */
const doors = useDoorsStore()
const session = useSessionStore()
const devices = useDevicesStore()
const showSessionActions = computed(() => {
  const actions = devices.currentDevice?.actions ?? []
  return actions.some(
    (action) =>
      action === 'assign' || action === 'settle' || action === 'release' || action === 'photo',
  )
})

const cards = computed(() => {
  const counts: Record<string, number> = { total: doors.doors.length }
  for (const door of doors.doors) counts[door.state] = (counts[door.state] ?? 0) + 1
  const total = doors.doors.length || 1
  return KPI_STATES.map(({ key, label, tone }) => ({
    key,
    label,
    tone,
    value: counts[key] ?? 0,
    ratio: key === 'total' ? 1 : (counts[key] ?? 0) / total,
  }))
})

const sorted = computed(() => [...doors.doors].sort((a, b) => a.door_no - b.door_no))

async function retry() {
  if (devices.devices.length === 0) {
    try {
      await devices.refresh()
    } catch (error) {
      doors.fail(problemText(error))
      return
    }
  }
  void doors.refresh().catch(() => {})
}
</script>

<template>
  <div class="page">
    <StateViews :status="doors.status" :error-text="doors.errorText" @retry="retry">
      <div class="kpi">
        <div v-for="card in cards" :key="card.key" class="kpi-card" :class="card.tone">
          <span class="kpi-label">{{ card.label }}</span>
          <span class="kpi-num">{{ card.value }}</span>
          <div class="kpi-bar">
            <div class="kpi-fill" :style="{ '--ratio': `${(card.ratio * 100).toFixed(1)}%` }" />
          </div>
        </div>
      </div>

      <EmptyState v-if="sorted.length === 0" :text="COPY.noDoors" />

      <div v-else class="doors">
        <DoorCard v-for="door in sorted" :key="door.door_no" :door="door" />
      </div>

      <SessionActions v-if="showSessionActions" />

      <JobsBoard v-if="session.canAccess(['job:read'])" />
    </StateViews>
  </div>
</template>

<style scoped>
.kpi {
  display: grid;
  /* auto-fit：卡片数固定为 6，空轨收缩后每行排满，右侧不留死区 */
  grid-template-columns: repeat(auto-fit, minmax(min(150px, 100%), 1fr));
  gap: var(--sp-3);
}

.kpi-card {
  display: flex;
  flex-direction: column;
  gap: var(--sp-1);
  padding: var(--sp-3) var(--sp-4);
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
}

.kpi-label {
  color: var(--dim);
  font-size: var(--fs-small);
  font-weight: 500;
}

/* 数字与占比条共用卡片上的 tone 类着色 */
.kpi-num {
  color: var(--tone, var(--text));
  font: 700 var(--fs-kpi) var(--font-mono);
  line-height: var(--lh-tight);
}

.kpi-bar {
  height: 3px;
  margin-top: var(--sp-1);
  overflow: hidden;
  background: var(--elevated);
  border-radius: var(--radius-xs);
}

.kpi-fill {
  width: var(--ratio, 0);
  height: 100%;
  background: var(--tone, var(--text));
  transition: width var(--t-med);
}

.tone-green {
  --tone: var(--green);
}

.tone-blue {
  --tone: var(--blue);
}

.tone-purple {
  --tone: var(--purple);
}

.tone-amber {
  --tone: var(--amber);
}

.tone-orange {
  --tone: var(--orange);
}

.tone-gray {
  --tone: var(--text);
}

/* ── 喷头卡片墙 ── */
.doors {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(300px, 100%), 1fr));
  gap: var(--sp-3);
}
</style>
