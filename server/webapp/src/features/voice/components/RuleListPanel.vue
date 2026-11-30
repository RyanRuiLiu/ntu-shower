<script setup lang="ts">
import { computed } from 'vue'
import type { VoiceEventView, VoiceRuleView } from '@/api/types'
import { confirmModal, promptModal } from '@/stores/modal'
import { problemText } from '@/shared/outcome'
import { deviceName } from '@/composables/useDeviceCells'
import { useDevicesStore } from '@/stores/devices'
import { useToastStore } from '@/stores/toast'
import { api } from '@/api'

/**
 * 语音规则清单：按设备筛选（全部/仅通配/单台），行操作 启用停用/编辑/
 * 预览/推送/删除。推送目标取规则作用域内的在线设备，多台时让使用者挑一台。
 */
const props = defineProps<{
  rules: VoiceRuleView[]
  events: VoiceEventView[]
  editingId: number | null
  /** 按设备筛选：'' 全部、'*' 仅通配、其余为设备 id。选择器由面板头渲染。 */
  filter: string
}>()

const emit = defineEmits<{
  edit: [rule: VoiceRuleView]
  preview: [rule: VoiceRuleView]
  changed: []
}>()

const devices = useDevicesStore()
const toast = useToastStore()

const WILDCARD = '*'

const visible = computed(() => {
  if (!props.filter) return props.rules
  return props.rules.filter((rule) => rule.devices.includes(props.filter))
})

const summary = (rule: VoiceRuleView) => rule.summary || ''

async function toggle(rule: VoiceRuleView) {
  try {
    await api.patchVoiceRule(rule.id, { enabled: !rule.enabled })
    emit('changed')
  } catch (error) {
    toast.show(problemText(error), 'error')
  }
}

async function remove(rule: VoiceRuleView) {
  if (
    !(await confirmModal({
      title: '删除语音规则',
      message: `删除这条规则？\n${rule.summary}`,
      danger: true,
      confirmText: '删除',
    }))
  ) {
    return
  }
  try {
    await api.deleteVoiceRule(rule.id)
    toast.show('已删除', 'success')
    emit('changed')
  } catch (error) {
    toast.show(problemText(error), 'error')
  }
}

async function push(rule: VoiceRuleView) {
  const allowed = rule.devices.includes(WILDCARD)
    ? devices.devices
    : devices.devices.filter((device) => rule.devices.includes(device.device_id))
  const online = allowed.filter((device) => device.online)
  if (online.length === 0) {
    toast.show('失败 · 没有在线设备可推送', 'error')
    return
  }
  let deviceId = online[0].device_id
  if (online.length > 1) {
    const picked = await pickDevice(online)
    if (picked === null) return
    deviceId = picked
  }
  try {
    const result = await api.pushVoiceRule(rule.id, deviceId)
    const name = devices.devices.find((item) => item.device_id === deviceId)?.name || deviceId
    toast.show(
      result.status === 'ok'
        ? `已在 ${name} 上播放（${result.segment_count} 段）`
        : `设备返回：${result.detail || result.status}`,
      result.status === 'ok' ? 'success' : 'error',
    )
    emit('changed')
  } catch (error) {
    toast.show(problemText(error), 'error')
  }
}

/** 多台在线时让使用者挑一台：输入序号。 */
async function pickDevice(online: { device_id: string; name?: string }[]): Promise<string | null> {
  const list = online.map((device, index) => `${index + 1}. ${device.name || device.device_id}`).join('\n')
  const picked = await promptModal({
    title: '推送到哪台设备',
    message: `这条规则作用于多台在线设备：\n${list}`,
    input: { initial: '1', placeholder: '输入序号' },
    confirmText: '推送',
  })
  if (picked === null) return null
  const chosen = online[Number(picked) - 1]
  if (!chosen) {
    toast.show('失败 · 序号无效', 'error')
    return null
  }
  return chosen.device_id
}
</script>

<template>
  <div class="panel-body rule-body">
    <div class="rule-table">
      <div
        v-if="visible.length === 0"
        class="empty"
      >
        暂无匹配的语音规则；调整筛选或新建规则
      </div>
      <table
        v-else
        class="table"
      >
        <thead>
          <tr>
            <th>设备</th>
            <th>学号</th>
            <th>事件</th>
            <th>分段</th>
            <th>音量</th>
            <th>启用</th>
            <th class="col-actions">
              操作
            </th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="rule in visible"
            :key="rule.id"
            :class="{ 'is-selected': rule.id === editingId }"
          >
            <td>
              <span
                v-if="rule.devices.includes(WILDCARD)"
                class="badge badge-blue"
              >全部设备</span>
              <span
                v-else
                class="cell-wrap"
              >{{ rule.devices.map(deviceName).join('、') }}</span>
            </td>
            <td>
              <span
                v-if="rule.certs.includes(WILDCARD)"
                class="badge badge-blue"
              >全部学号</span>
              <span
                v-else
                class="mono cell-wrap"
              >{{ rule.certs.join('、') }}</span>
              <div
                v-if="rule.exempt && rule.exempt.length > 0"
                class="muted"
                :title="rule.exempt.join('、')"
              >
                排除 {{ rule.exempt.length }} 人
              </div>
            </td>
            <td>
              <div class="event-badges">
                <span
                  v-for="value in rule.events"
                  :key="value"
                  class="badge badge-blue"
                  :title="events.find((item) => item.value === value)?.description"
                >{{ events.find((item) => item.value === value)?.label ?? value }}</span>
              </div>
              <div class="rule-time">
                时段：{{ rule.time_summary || '不限' }}
              </div>
            </td>
            <td class="cell-summary">
              <div
                class="muted"
                :title="summary(rule)"
              >
                {{ summary(rule) }}
              </div>
            </td>
            <td class="mono">
              {{ rule.volume }}
            </td>
            <td>
              <span
                class="badge"
                :class="rule.enabled ? 'badge-green' : ''"
              >{{ rule.enabled ? '启用' : '停用' }}</span>
            </td>
            <td class="col-actions">
              <div class="btn-row">
                <button
                  type="button"
                  class="btn btn-ghost btn-sm"
                  @click="toggle(rule)"
                >
                  {{ rule.enabled ? '停用' : '启用' }}
                </button>
                <button
                  type="button"
                  class="btn btn-ghost btn-sm"
                  @click="emit('edit', rule)"
                >
                  编辑
                </button>
                <button
                  type="button"
                  class="btn btn-ghost btn-sm"
                  :disabled="rule.segments.length === 0"
                  :title="rule.segments.length === 0 ? '该规则还没有分段' : undefined"
                  @click="emit('preview', rule)"
                >
                  预览
                </button>
                <button
                  type="button"
                  class="btn btn-ghost btn-sm"
                  @click="push(rule)"
                >
                  推送
                </button>
                <button
                  type="button"
                  class="btn btn-danger btn-sm"
                  @click="remove(rule)"
                >
                  删除
                </button>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>

<style scoped>

.panel-body {
  display: flex;
  flex-direction: column;
}

.rule-table {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding-bottom: var(--sp-2);
}

.rule-table table {
  min-width: 1080px;
  /* 列宽按内容配比：分段摘要最长吃剩余空间，操作列固定放下五个按钮 */
  table-layout: fixed;
}

/* fixed 定宽列内恢复折行：多徽章与长名单在列内折行展示（行高随内容） */
.rule-table td {
  white-space: normal;
}

.rule-table th:nth-child(1),
.rule-table td:nth-child(1) {
  width: 96px;
}

.rule-table th:nth-child(2),
.rule-table td:nth-child(2) {
  width: 140px;
}

.rule-table th:nth-child(3),
.rule-table td:nth-child(3) {
  width: 168px;
}

.rule-table th:nth-child(5),
.rule-table td:nth-child(5) {
  width: 64px;
}

.rule-table th:nth-child(6),
.rule-table td:nth-child(6) {
  width: 56px;
}

.rule-table th:nth-child(7),
.rule-table td:nth-child(7) {
  width: 330px;
}

/* 分段摘要是行内最长的话：给它保底宽度，列宽算法才不会把它压成一字一行 */
.rule-table .cell-summary {
  min-width: 170px;
}

.rule-time {
  color: var(--muted);
  font-size: var(--fs-micro);
  margin-top: 2px;
}

/* 定宽列内的长名单：折行展示，行高随内容 */
.cell-wrap {
  display: block;
  white-space: normal;
}

/* 多事件徽章折行排列，不越出列界压相邻列 */
.event-badges {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-1);
}

tbody tr.is-selected {
  background: var(--accent-bg-strong);
}
</style>
