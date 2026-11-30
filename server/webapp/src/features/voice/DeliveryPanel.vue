<script setup lang="ts">
import type { VoiceDeliveryView, VoiceEventView } from '@/api/types'
import { fmtFullDateTime } from '@/shared/time'
import { deviceName } from '@/shared/cells'
import { fmtMs } from './format'

/**
 * 最近推送：一次播报投递的事件、设备、分段摘要与执行结果。
 * 投递只有 pending（进行中）与命令结果四态——'skipped' 是后台任务的词表，
 * 从不落在投递上。
 */
const props = defineProps<{
  deliveries: VoiceDeliveryView[]
  events: VoiceEventView[]
}>()


const OUTCOME_CLASS: Record<string, string> = {
  ok: 'badge-green',
  failed: 'badge-red',
  rejected: 'badge-amber',
  timeout: 'badge-amber',
}
const OUTCOME_LABEL: Record<string, string> = {
  ok: '成功',
  failed: '失败',
  rejected: '被拒',
  timeout: '超时',
}

function badgeClass(status: string): string {
  if (status === 'pending') return 'badge-amber'
  return OUTCOME_CLASS[status] ?? 'badge-red'
}

function badgeLabel(status: string): string {
  if (status === 'pending') return '进行中'
  return OUTCOME_LABEL[status] ?? status
}

function eventLabel(value: string): string {
  return props.events.find((item) => item.value === value)?.label ?? value
}
</script>

<template>
  <div class="panel-body">
    <div
      v-if="deliveries.length === 0"
      class="empty"
    >
      暂无播报记录；触发一次事件或使用规则推送
    </div>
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
              {{ item.cert_no || '—' }}
            </td>
            <td>
              <span
                class="badge badge-blue"
                :title="events.find((item2) => item2.value === item.event)?.description"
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
/* 九列的投递表：限高内滚（横向放不下也在这块里滚），不把页面撑宽 */
.delivery-table {
  max-height: 460px;
  overflow: auto;
}

.delivery-table table {
  min-width: 980px;
}
</style>
