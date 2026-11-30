<script setup lang="ts">
import { computed, watch } from 'vue'
import DoorCard from './DoorCard.vue'
import TaskBoard from './TaskBoard.vue'
import SessionActions from './SessionActions.vue'
import EmptyState from '@/shared/EmptyState.vue'
import StateViews from '@/shared/StateViews.vue'
import { useDevicesStore } from '@/stores/devices'
import { useDoorsStore } from '@/stores/doors'
import { useSessionStore } from '@/stores/session'

/**
 * 概览：喷头状态的公开展示面（KPI 六格 + 喷头卡片墙）。
 * 访客与登录者看到同一份数据；管理操作在各自的 feature 里。
 */
const doors = useDoorsStore()
const devices = useDevicesStore()
const session = useSessionStore()

// 切设备立即重拉现态：store 里的 doors 是"当前设备"的，不重拉会张冠李戴
watch(
  () => devices.deviceId,
  () => {
    void doors.refresh().catch(() => {})
  },
)

const KPI = [
  { key: 'total', label: '总喷头', tone: 'tone-gray' },
  { key: 'free', label: '空闲', tone: 'tone-green' },
  { key: 'selected', label: '已选中', tone: 'tone-purple' },
  { key: 'waiting', label: '等待开阀', tone: 'tone-blue' },
  { key: 'bathing', label: '淋浴中', tone: 'tone-amber' },
  { key: 'paused', label: '已暂停', tone: 'tone-orange' },
]

const cards = computed(() => {
  const counts: Record<string, number> = { total: doors.doors.length }
  for (const door of doors.doors) counts[door.state] = (counts[door.state] ?? 0) + 1
  const total = doors.doors.length || 1
  return KPI.map(({ key, label, tone }) => ({
    key,
    label,
    tone,
    value: counts[key] ?? 0,
    ratio: key === 'total' ? 1 : (counts[key] ?? 0) / total,
  }))
})

const sorted = computed(() => [...doors.doors].sort((a, b) => a.door_no - b.door_no))

function retry() {
  void doors.refresh().catch(() => {})
}
</script>

<template>
  <div class="page">
    <StateViews
      :status="doors.status"
      :error-text="doors.errorText"
      @retry="retry"
    >
      <div class="kpi">
        <div
          v-for="card in cards"
          :key="card.key"
          class="kpi-card"
          :class="card.tone"
        >
          <span class="kpi-label">{{ card.label }}</span>
          <span class="kpi-num">{{ card.value }}</span>
          <div class="kpi-bar">
            <div
              class="kpi-fill"
              :style="{ '--ratio': `${(card.ratio * 100).toFixed(1)}%` }"
            />
          </div>
        </div>
      </div>

      <EmptyState
        v-if="sorted.length === 0"
        text="暂无喷头数据"
      />

      <div
        v-else
        class="doors"
      >
        <DoorCard
          v-for="door in sorted"
          :key="door.door_no"
          :door="door"
        />
      </div>

      <SessionActions v-if="session.active" />

      <TaskBoard v-if="session.active" />
    </StateViews>
  </div>
</template>
