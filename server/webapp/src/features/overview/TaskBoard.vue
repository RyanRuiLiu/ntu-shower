<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'
import type { JobsStatus, ScheduledAction } from '@/api/types'
import { api } from '@/api'
import { deviceCell } from '@/shared/cells'
import { esc } from '@/shared/dom'
import { PLACEHOLDER } from '@/shared/constants'
import { problemText } from '@/shared/outcome'
import { fmtDateTime, fmtDuration, fmtFullDateTime } from '@/shared/time'
import { serverNowMs } from '@/api/client'

/**
 * 后台任务看板：四个任务各一段（开关与名单、下次执行倒计时、每条在等的动作明细）；
 * power 段是 hold 现状（状态判据只有服务端 hold.state 一处）。
 *
 * 只报告状态、不做判断：判据在服务端只有一处出处，这里把它显示出来。
 * 倒计时是锚点——每秒走字，其余一切安静；数据 30 秒重拉一次。
 */
const status = ref<JobsStatus | null>(null)
const loadError = ref('')
const loading = ref(true)
/** 每秒跳动的服务端此刻：倒计时与"到点执行中"的判定都从它推导。 */
const now = ref(serverNowMs())

const OVERVIEW_COPY = {
  empty: '当前没有设备在今晚延长服务中',
  state: (state: string) => (state === 'applied' ? '生效中' : '尚未施加'),
  pending: (state: string) => (state === 'arming' ? '布防已写入，拨钟未完成' : '等待触发窗'),
  pastClose: { yes: '恢复时刻已过', no: '恢复时刻未到' },
  idle: { yes: '喷头空闲', no: '仍有会话' },
  soon: '即将恢复',
  resumeAt: '恢复时刻',
  armingDeadline: 'MCU 布防截止',
  reassigned: '已重分配',
  pendingReassign: '待重分配',
  source: (manual: boolean) => (manual ? '手动' : '自动'),
}

function countdownText(at: string): string {
  const remaining = Math.round((Date.parse(at) - now.value) / 1000)
  if (remaining <= 0) return '到点执行中'
  return `${fmtDuration(remaining)}后`
}

function scheduledFor(data: JobsStatus, key: string): ScheduledAction[] {
  return data.scheduled.filter((row) => row.job === key)
}

async function reload() {
  try {
    status.value = await api.jobsStatus()
    loadError.value = ''
  } catch (error) {
    loadError.value = problemText(error)
  } finally {
    loading.value = false
  }
}

const tick = window.setInterval(() => {
  now.value = serverNowMs()
}, 1000)
const poll = window.setInterval(reload, 30_000)
onMounted(() => {
  void reload()
})
onUnmounted(() => {
  window.clearInterval(tick)
  window.clearInterval(poll)
})

function chainOf(row: ScheduledAction): string {
  return row.run_started_at
    ? `<span>本轮自 ${esc(fmtDateTime(row.run_started_at))}</span>` +
        (row.threshold_s !== null && row.threshold_s !== undefined
          ? `<span>上限 ${fmtDuration(row.threshold_s)}</span>`
          : '')
    : ''
}

function holdFlags(hold: JobsStatus['holds'][number]): string {
  if (hold.state !== 'applied') {
    return `<span class="task-flag no">${esc(OVERVIEW_COPY.pending(hold.state))}</span>`
  }
  const flags = [
    { ok: hold.past_close, ...OVERVIEW_COPY.pastClose },
    { ok: hold.idle, ...OVERVIEW_COPY.idle },
  ]
    .map(({ ok, yes, no }) => `<span class="task-flag ${ok ? 'ok' : 'no'}">${esc(ok ? yes : no)}</span>`)
    .join('')
  const soon =
    hold.past_close && hold.idle ? `<span class="task-flag ok">${esc(OVERVIEW_COPY.soon)}</span>` : ''
  return flags + soon
}
</script>

<template>
  <!-- 看板的动态单元格是受控 HTML：deviceCell/holdFlags 内部统一经 esc() 转义 -->
  <!-- eslint-disable vue/no-v-html -->
  <section class="panel">
    <div class="panel-head">
      <span class="panel-title">后台任务</span>
      <div class="panel-tools">
        <button
          type="button"
          class="btn btn-ghost btn-sm"
          @click="reload"
        >
          刷新
        </button>
      </div>
    </div>
    <div class="panel-body">
      <div
        v-if="loading && !status"
        class="empty"
      >
        正在加载…
      </div>
      <div
        v-else-if="loadError"
        class="empty"
      >
        {{ loadError }}
      </div>
      <template v-else-if="status">
        <div
          v-for="task in status.jobs"
          :key="task.key"
          class="task-section"
        >
          <div class="task-head">
            <span class="task-name">{{ task.title }}</span>
            <span
              class="badge"
              :class="task.enabled ? 'badge-green' : ''"
            >
              {{ task.enabled ? '启用' : '停用' }}
            </span>
            <span class="task-meta">名单 {{ task.students_count }} 人</span>
            <span
              v-if="scheduledFor(status, task.key).length > 0"
              class="task-next"
            >
              下次执行
              {{ countdownText(scheduledFor(status, task.key).map((row) => row.at).sort()[0]) }}
            </span>
          </div>

          <template v-if="task.key === 'power'">
            <div
              v-if="status.holds.length === 0"
              class="task-hint"
            >
              {{ OVERVIEW_COPY.empty }}
            </div>
            <div
              v-for="hold in status.holds"
              :key="hold.device_id"
              class="task-entry"
            >
              <div class="task-line">
                <span v-html="deviceCell(hold.device_id, 'task-dev')" />
                <span class="muted">
                  {{ OVERVIEW_COPY.state(hold.state) }}（{{ OVERVIEW_COPY.source(hold.hold_source === 'manual') }}，{{
                    fmtDateTime(hold.hold_started_at)
                  }}）
                </span>
              </div>
              <div class="task-sub">
                <span v-if="hold.state === 'applied'">
                  {{ OVERVIEW_COPY.resumeAt }} <span class="mono">{{ fmtFullDateTime(hold.resume_at) }}</span>
                </span>
                <span v-if="hold.arming_deadline">
                  {{ OVERVIEW_COPY.armingDeadline }} <span class="mono">{{ fmtFullDateTime(hold.arming_deadline) }}</span>
                </span>
                <span>{{ OVERVIEW_COPY.reassigned }} {{ hold.reassigned_count }}/{{ hold.total }}</span>
                <span v-html="holdFlags(hold)" />
              </div>
              <div
                v-if="hold.pending.length > 0"
                class="task-sub"
              >
                {{ OVERVIEW_COPY.pendingReassign }} {{ hold.pending.length }} 人：{{
                  hold.pending.map((item) => `#${item.door_no} ${item.cert_no}`).join('  ')
                }}
              </div>
            </div>
          </template>

          <template v-else>
            <div
              v-if="scheduledFor(status, task.key).length === 0"
              class="task-hint"
            >
              当前没有排定的动作
            </div>
            <div
              v-for="row in scheduledFor(status, task.key)"
              :key="row.session_id"
              class="task-entry"
            >
              <div class="task-line">
                <span v-html="deviceCell(row.device_id, 'task-dev')" />
                <span>#{{ row.door_no }}</span>
                <span class="mono">{{ row.cert_no || PLACEHOLDER }}</span>
                <span class="task-at">下次动手 {{ fmtDateTime(row.at) }}</span>
              </div>
              <div
                v-if="row.run_started_at"
                class="task-sub"
                v-html="chainOf(row)"
              />
            </div>
          </template>
        </div>
      </template>
    </div>
  </section>
  <!-- eslint-enable vue/no-v-html -->
</template>

<style scoped>
.task-section + .task-section {
  margin-top: var(--sp-4);
  padding-top: var(--sp-4);
  border-top: 1px solid var(--border);
}

.task-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--sp-3);
  margin-bottom: var(--sp-2);
}

.task-name {
  font-weight: 600;
}

.task-meta,
.task-next {
  font-size: var(--fs-small);
  color: var(--muted);
}

.task-next .mono,
.task-next {
  font-variant-numeric: tabular-nums;
}

.task-entry {
  padding: var(--sp-2) 0;
  border-top: 1px dashed var(--border);
}

.task-line {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: var(--sp-3);
}

.task-line .task-dev {
  font-weight: 600;
}

.task-at {
  margin-left: auto;
  color: var(--dim);
  font-variant-numeric: tabular-nums;
}

.task-sub {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: var(--sp-3);
  margin-top: 2px;
  font-size: var(--fs-small);
  color: var(--dim);
}

.task-hint {
  color: var(--muted);
  font-size: var(--fs-small);
  padding: var(--sp-1) 0;
}

.task-flag {
  padding: 0 var(--sp-2);
  border-radius: var(--radius-pill);
  font-size: var(--fs-micro);
}

.task-flag.ok {
  background: var(--green-bg);
  color: var(--green);
}

.task-flag.no {
  background: var(--gray-bg);
  color: var(--dim);
}
</style>
