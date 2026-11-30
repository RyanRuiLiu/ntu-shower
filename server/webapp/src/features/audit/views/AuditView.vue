<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import type { CommandAuditRecord, JobRun, OtaInstallRow } from '@/api/types'
import { api } from '@/api'
import { deviceCell, codeCell } from '@/composables/useDeviceCells'
import { copyText } from '@/composables/copyText'
import { esc } from '@/shared/dom'
import { PLACEHOLDER } from '@/shared/constants'
import { problemText, statusLabel } from '@/shared/outcome'
import StateViews from '@/components/StateViews.vue'
import { fmtFullDateTime } from '@/shared/time'
import { useDevicesStore } from '@/stores/devices'

/**
 * 审计：五类记录共用一个骨架——差异只写在 TABS（标题、取数、列头、每格怎么显示），
 * 渲染只有一份。动作名、原因码、功能名照原样显示：读它的人要拿这些值去日志里搜。
 *
 * 表格只放关键列；点行选中，右侧详情常驻显示该行全部字段，点值即复制。
 * 行组只有一个 Tab 停靠点，行内用方向键移动、Enter 或空格查看详情。
 */
type Row = Record<string, unknown>

interface Tab {
  label: string
  title: string
  headers: string[]
  cells: (row: Row) => string[]
  load: (deviceId: string, limit: number) => Promise<Row[]>
  time: (row: Row) => string
}

const devices = useDevicesStore()

const mono = (text: unknown) => `<span class="mono">${esc(text ?? '')}</span>`
const muted = (text: unknown) => `<span class="muted">${esc(text ?? PLACEHOLDER)}</span>`

const OUTCOME_BADGE: Record<string, string> = {
  ok: 'badge-green',
  failed: 'badge-red',
  rejected: 'badge-amber',
  timeout: 'badge-amber',
}

function statusBadge(status: string | null): string {
  if (status === null || status === undefined) return PLACEHOLDER
  return `<span class="badge ${OUTCOME_BADGE[status] ?? 'badge-red'}">${esc(statusLabel(status))}</span>`
}

/** API 以 JSON 文本携带参数：解析成 k=v 平铺，超长截断（完整原文在详情面板）。 */
const paramSummary = (params: unknown) => {
  let value = params
  if (typeof value === 'string') {
    try {
      value = JSON.parse(value)
    } catch {
      return value
    }
  }
  const flat = Object.entries(value as Record<string, unknown>)
    .map(([key, item]) => `${key}=${typeof item === 'string' ? item : JSON.stringify(item)}`)
    .join(' ')
  return flat ? (flat.length > 48 ? `${flat.slice(0, 48)}…` : flat) : undefined
}

const TABS: Record<string, Tab> = {
  api: {
    label: '接口调用',
    title: '每一次后台请求：谁、从哪个 IP、调了什么、结果如何',
    headers: ['调用方', '请求', '状态', '耗时', '问题'],
    time: (row) => String(row.requested_at ?? ''),
    cells: (row) => [
      `${mono(row.actor_kind)}${row.client_ip ? ` <span class="muted">${esc(row.client_ip)}</span>` : ''}`,
      `${mono(`${row.method} ${row.path}`)}${row.query ? ` <span class="muted">?${esc(row.query)}</span>` : ''}`,
      mono(row.status_code),
      mono(`${row.duration_ms} ms`),
      muted(row.problem_type),
    ],
    load: (deviceId, limit) => api.auditCalls({ device_id: deviceId || undefined, limit }),
  },
  command: {
    label: '命令流水',
    title: '每条发到设备的命令：参数、结果、设备回报',
    headers: ['设备', '动作', '参数', '状态', '原因', '耗时'],
    time: (row) => String(row.created_at ?? ''),
    cells: (row) => {
      const record = row as unknown as CommandAuditRecord
      const duration =
        record.finished_at && record.created_at
          ? String(new Date(record.finished_at).getTime() - new Date(record.created_at).getTime())
          : null
      return [
        deviceCell(record.device_id),
        mono(record.action),
        muted(record.params === null ? undefined : paramSummary(record.params)),
        statusBadge(record.status),
        muted(record.reason_code),
        mono(duration === null ? PLACEHOLDER : `${duration} ms`),
      ]
    },
    load: (deviceId, limit) => api.auditCommands({ device_id: deviceId || undefined, limit }),
  },
  job: {
    label: '后台任务',
    title: '配置好的后台任务自动替谁做了什么、为什么',
    headers: ['设备', '喷头', '学号', '功能', '动作', '结果', '阈值', '原因'],
    time: (row) => String(row.occurred_at ?? ''),
    cells: (row) => {
      const record = row as unknown as JobRun
      return [
        deviceCell(record.device_id),
        record.door_no === null ? PLACEHOLDER : mono(record.door_no),
        record.cert_no === null ? PLACEHOLDER : codeCell(record.cert_no),
        mono(record.job),
        record.action === null ? PLACEHOLDER : mono(record.action),
        mono(record.outcome),
        record.threshold_s === null ? PLACEHOLDER : mono(`${record.threshold_s} 秒`),
        muted(record.reason),
      ]
    },
    load: (deviceId, limit) => api.auditJobRuns({ device_id: deviceId || undefined, limit }),
  },
  install: {
    label: '安装记录',
    title: '逐设备的版本安装确认：安装 = 设备真实上报的事实；抑制 = 强制发布的「别再推」标记',
    headers: ['设备', '版本', '种类'],
    time: (row) => String(row.applied_at ?? ''),
    cells: (row) => {
      const record = row as unknown as OtaInstallRow
      return [deviceCell(record.device_id), mono(record.version), record.kind === 'installed' ? '安装' : muted('抑制')]
    },
    load: (deviceId, limit) => api.otaInstalls({ device_id: deviceId || undefined, limit }),
  },
  link: {
    label: '链路历史',
    title: '设备的上线与下线事件（全队，或按上方设备过滤看单台）',
    headers: ['设备', '事件', '原因'],
    time: (row) => String(row.occurred_at ?? ''),
    cells: (row) => [
      deviceCell(row.device_id as string),
      mono(row.event),
      muted(row.reason),
    ],
    load: (deviceId, limit) => api.linkEvents({ device_id: deviceId || undefined, limit }),
  },
}

type TabKey = keyof typeof TABS & string

const tab = ref<TabKey>('api')
const rows = ref<Record<string, Row[]>>({})
const selected = ref<Record<string, number>>({})
const scopeAll = ref(true)
const limit = ref(50)
const loaded = ref(new Set<TabKey>())
const loadingKey = ref<TabKey | ''>('')
const errorByTab = ref<Partial<Record<TabKey, string>>>({})
/** 请求序号：切页签或刷新后，旧响应不得写回。 */
let requestSeq = 0
const detailRow = ref<Row | null>(null)

const currentTab = computed(() => TABS[tab.value])
const currentRows = computed(() => rows.value[tab.value] ?? [])
const selectedIndex = computed(() => selected.value[tab.value] ?? -1)
const currentLoading = computed(() => loadingKey.value === tab.value)
const currentError = computed(() => errorByTab.value[tab.value] ?? '')

function activate(key: TabKey) {
  if (tab.value === key) return
  tab.value = key
  selected.value = {}
  detailRow.value = null
  ensureLoaded(key)
}

function selectRow(index: number) {
  selected.value = { ...selected.value, [tab.value]: index }
  detailRow.value = currentRows.value[index] ?? null
}

async function loadTab(key: TabKey) {
  const def = TABS[key]
  const deviceId = scopeAll.value ? '' : devices.deviceId
  const seq = ++requestSeq
  loadingKey.value = key
  const nextErrors = { ...errorByTab.value }
  delete nextErrors[key]
  errorByTab.value = nextErrors
  try {
    const data = await def.load(deviceId, limit.value)
    if (seq !== requestSeq) return
    rows.value = { ...rows.value, [key]: data }
    loaded.value = new Set(loaded.value).add(key)
  } catch (error) {
    if (seq !== requestSeq) return
    const failed = new Set(loaded.value)
    failed.delete(key)
    loaded.value = failed
    errorByTab.value = { ...errorByTab.value, [key]: problemText(error) }
  } finally {
    if (seq === requestSeq) loadingKey.value = ''
  }
}

function ensureLoaded(key: TabKey) {
  if (!loaded.value.has(key)) void loadTab(key)
}

/** 刷新按钮、范围与条数变更：清空缓存后只重载当前页签。 */
function reset() {
  requestSeq += 1
  rows.value = {}
  selected.value = {}
  loaded.value = new Set()
  errorByTab.value = {}
  loadingKey.value = ''
  detailRow.value = null
  void loadTab(tab.value)
}

onMounted(() => ensureLoaded(tab.value))

function onTableKeydown(event: KeyboardEvent) {
  const target = event.target as HTMLElement
  const row = target.closest?.('[data-row]') as HTMLElement | null
  if (!row) return
  const rowsEls = [...(row.parentElement?.querySelectorAll('[data-row]') ?? [])] as HTMLElement[]
  const position = rowsEls.indexOf(row)
  let next = -1
  if (event.key === 'ArrowDown') next = Math.min(position + 1, rowsEls.length - 1)
  else if (event.key === 'ArrowUp') next = Math.max(position - 1, 0)
  else if (event.key === 'Home') next = 0
  else if (event.key === 'End') next = rowsEls.length - 1
  else if (event.key === 'Enter' || event.key === ' ') {
    event.preventDefault()
    selectRow(Number(row.dataset.row))
    return
  }
  if (next < 0) return
  event.preventDefault()
  rowsEls.forEach((el) => (el.tabIndex = -1))
  rowsEls[next].tabIndex = 0
  rowsEls[next].focus()
}

function detailEntries(row: Row): [string, unknown][] {
  return Object.entries(row).filter(([, value]) => value !== null && value !== undefined && value !== '')
}

function detailText(value: unknown): string {
  return String(value)
}

async function copyDetail(value: string) {
  await copyText(value)
}
</script>

<template>
  <div class="page audit">
    <StateViews
      :status="currentLoading ? 'loading' : currentError ? 'error' : 'ready'"
      :error-text="currentError"
      @retry="reset"
    >
      <div class="audit-split">
        <section class="panel">
          <div class="panel-head">
            <div
              class="audit-tabs"
              role="tablist"
              aria-label="审计类别"
            >
              <button
                v-for="(def, key) in TABS"
                :key="key"
                type="button"
                class="audit-tab"
                :class="{ 'is-active': tab === key }"
                role="tab"
                :aria-selected="tab === key"
                :title="def.title"
                @click="activate(key as TabKey)"
              >
                {{ def.label }}
              </button>
            </div>
            <span class="panel-note">点击或回车查看详情</span>
            <div class="panel-tools">
              <select
                v-model="scopeAll"
                aria-label="审计范围"
                class="scope-select"
                @change="reset"
              >
                <option :value="true">
                  全部设备
                </option>
                <option :value="false">
                  当前设备
                </option>
              </select>
              <input
                v-model.number="limit"
                type="number"
                min="1"
                max="500"
                aria-label="审计条数上限"
                @change="reset"
              >
              <button
                type="button"
                class="btn btn-ghost btn-sm"
                @click="reset"
              >
                刷新
              </button>
            </div>
          </div>
          <div class="panel-body flush">
            <div
              v-if="currentRows.length === 0"
              class="empty"
            >
              暂无匹配记录
            </div>
            <!-- 单元格是受控 HTML：动态内容在 cells 内统一经 esc() 转义，此处关闭 v-html 告警 -->
            <!-- eslint-disable vue/no-v-html -->
            <table
              v-else
              class="table audit-table"
              role="tabpanel"
            >
              <thead>
                <tr>
                  <th>时间</th>
                  <th
                    v-for="title in currentTab.headers"
                    :key="title"
                  >
                    {{ title }}
                  </th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="(row, index) in currentRows"
                  :key="index"
                  class="audit-row"
                  :class="{ 'is-selected': index === selectedIndex }"
                  :data-row="index"
                  tabindex="0"
                  @click="selectRow(index)"
                  @keydown="onTableKeydown"
                >
                  <td class="mono">
                    {{ fmtFullDateTime(currentTab.time ? currentTab.time(row) : undefined) }}
                  </td>
                  <td
                    v-for="(cell, ci) in currentTab.cells(row)"
                    :key="ci"
                    v-html="cell"
                  />
                </tr>
              </tbody>
            </table>
          <!-- eslint-enable vue/no-v-html -->
          </div>
        </section>

        <section class="panel detail-panel">
          <template v-if="detailRow">
            <div class="panel-head">
              <span class="panel-title">详情</span>
            </div>
            <div class="panel-body detail-grid">
              <button
                v-for="[key, value] in detailEntries(detailRow)"
                :key="key"
                type="button"
                class="detail-card"
                :title="key"
                @click="copyDetail(detailText(value))"
              >
                <span class="k">{{ key }}</span>
                <span class="v mono">{{ detailText(value) }}</span>
              </button>
            </div>
          </template>
          <div
            v-else
            class="empty"
          >
            点击任一行查看全部字段
          </div>
        </section>
      </div>
    </StateViews>
  </div>
</template>

<style scoped>
/* 工具型布局（路由 meta.flush）：恰好占满顶栏之下的剩余高度——
   页面不滚动，表格与详情各自内滚；窄屏改为上下两栏（表格上、详情下），
   详情不需要滚到表格底部才能看到 */
.audit {
  flex: 1 1 0;
  min-height: 0;
  overflow: hidden;
  /* 面板卡片型工具页：保留与顶栏和视口边缘的呼吸间距（画布贴边型如检视页不在此列） */
  padding: var(--sp-4);
}

.audit-split {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(280px, 380px);
  gap: var(--sp-4);
  flex: 1 1 0;
  min-height: 0;
}

.audit-split > .panel {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
}

.audit-split > .panel > .panel-body {
  flex: 1 1 0;
  min-height: 0;
  overflow: auto;
  padding-bottom: var(--sp-2);
}

/* 审计行一律单行：列内不折行，超宽走容器横向滚动；请求列过长省略，
   完整原文在详情面板 */
.audit-table th,
.audit-table td {
  white-space: nowrap;
}

/* 表格内徽章压到与行文本同高：命令流水的状态徽章不再把本页签行高撑到
   与其他页签不一致 */
.audit-table :deep(.badge) {
  height: 18px;
  padding: 0 var(--sp-1);
  font-size: var(--fs-micro);
}

.audit-table td:nth-child(3) {
  max-width: 460px;
  overflow: hidden;
  text-overflow: ellipsis;
}

.audit-tabs {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-1);
}

.audit-tab {
  padding: 4px 10px;
  border: 1px solid transparent;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--dim);
  font-size: var(--fs-small);
  cursor: pointer;
}

.audit-tab:hover {
  color: var(--text);
}

.audit-tab.is-active {
  background: var(--accent-bg-strong);
  color: var(--accent);
}

.scope-select {
  height: var(--control-h-sm);
  font-size: var(--fs-small);
}

/* 详情面板空态在定高列内垂直居中，不再孤零零顶在一角 */
.detail-panel > .empty {
  display: flex;
  flex: 1;
  flex-direction: column;
  justify-content: center;
}

.detail-grid {
  display: grid;
  grid-template-columns: 1fr;
  gap: var(--sp-2);
  /* 卡片按内容堆叠：字段少的行不被 grid 拉伸成离谱高度 */
  align-content: start;
}

.detail-card {
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 2px;
  padding: var(--sp-2) var(--sp-3);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--bg);
  color: var(--text);
  text-align: left;
  cursor: copy;
}

.detail-card .k {
  font-size: var(--fs-micro);
  color: var(--muted);
}

.detail-card .v {
  overflow-wrap: anywhere;
}

@media (max-width: 1080px) {
  .audit-split {
    grid-template-columns: 1fr;
    grid-template-rows: minmax(0, 1.2fr) minmax(0, 0.8fr);
  }
}
</style>
