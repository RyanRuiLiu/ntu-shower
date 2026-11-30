<script setup lang="ts">
import { computed } from 'vue'
import DoorCard from '../components/DoorCard.vue'
import JobsBoard from '../components/JobsBoard.vue'
import SessionActions from '../components/SessionActions.vue'
import EmptyState from '@/components/EmptyState.vue'
import StateViews from '@/components/StateViews.vue'
import { useDoorsStore } from '@/stores/doors'
import { useSessionStore } from '@/stores/session'
import '../overview.css'

/**
 * 概览：喷头状态的公开展示面（KPI 六格 + 喷头卡片墙）。
 * 访客与登录者看到同一份数据；管理操作在各自的 feature 里。
 *
 * 设备切换后的门状态重拉在 App 层统一处理：顶栏切设备在任何页面都可用，
 * 本页在别的页面切完再进入时不会收到一次新的 deviceId 变化。
 */
const doors = useDoorsStore()
const session = useSessionStore()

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

      <JobsBoard v-if="session.active" />
    </StateViews>
  </div>
</template>
