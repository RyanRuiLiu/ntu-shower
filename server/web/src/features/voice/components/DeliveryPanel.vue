<script setup lang="ts">
import { computed } from 'vue'
import type { VoiceDeliveryView, VoiceEventView } from '@/api/types'
import EmptyState from '@/components/EmptyState.vue'
import { PLACEHOLDER } from '@/shared/constants'
import { fmtFullDateTime } from '@/shared/time'
import { deviceName } from '@/composables/useDeviceCells'
import { OUTCOME_BADGE, statusLabel } from '@/shared/outcome'
import { fmtMs } from '../utils/format'

/**
 * 最近推送：一次播报投递的事件、设备、分段摘要与执行结果。
 * 投递只有 pending（进行中）与命令结果四态——'skipped' 是后台任务的词表，
 * 从不落在投递上。
 */
const props = defineProps<{
  deliveries: VoiceDeliveryView[]
  events: VoiceEventView[]
}>()

const eventMap = computed(() => new Map<string, VoiceEventView>(props.events.map((item) => [item.value, item])))

function badgeClass(status: string): string {
  if (status === 'pending') return 'badge-amber'
  return OUTCOME_BADGE[status] ?? 'badge-red'
}

function badgeLabel(status: string): string {
  if (status === 'pending') return '进行中'
  return statusLabel(status)
}

function eventLabel(value: string): string {
  return eventMap.value.get(value)?.label ?? value
}
</script>

<template>
  <div class="panel-body">
    <EmptyState
      v-if="deliveries.length === 0"
      text="暂无播报记录；触发一次事件或使用规则推送"
    />
    <div
      v-else
      class="delivery-table"
    >
      <table class="table">
        <thead>
          <tr>
            <th>下发时刻</th>
            <th>来源</th>
            <th>设备</th>
            <th>学号</th>
            <th>事件</th>
            <th>喷头</th>
            <th>分段</th>
            <th>时长</th>
            <th>状态</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="item in deliveries"
            :key="item.id"
          >
            <td class="mono">
              {{ fmtFullDateTime(item.occurred_at) }}
            </td>
            <td>
              <span
                class="badge"
                :class="item.source === 'manual' ? 'badge-blue' : ''"
              >{{ item.source === 'manual' ? '手动推送' : '自动触发' }}</span>
            </td>
            <td>{{ deviceName(item.device_id) }}</td>
            <td class="mono">
              {{ item.cert_no || PLACEHOLDER }}
            </td>
            <td>
              <span
                class="badge badge-blue"
                :title="eventMap.get(item.event)?.description"
              >{{ eventLabel(item.event) }}</span>
            </td>
            <td class="mono">
              {{ item.door_no }}
            </td>
            <td>
              <div
                class="muted"
                :title="item.summary"
              >
                {{ item.summary }}
              </div>
            </td>
            <td class="mono">
              {{ fmtMs(item.duration_ms) }}
            </td>
            <td>
              <span
                class="badge"
                :class="badgeClass(item.status)"
                :title="item.detail || ''"
              >{{ badgeLabel(item.status) }}</span>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>

<style scoped>
/* 九列的投递表：限高内滚（横向放不下也在这块里滚），不把页面撑宽；
   容器即滚动边界，滚动条贴面板底缘 */
.delivery-table {
  max-height: 460px;
  overflow: auto;
  padding-bottom: var(--sp-2);
}

.delivery-table .table {
  margin-bottom: 0;
}

.delivery-table table {
  min-width: 980px;
}
</style>
