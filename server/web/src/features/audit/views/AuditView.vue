<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import type { CommandAuditRecord, JobRun, OtaInstallRow } from '@/api/types'
import { api } from '@/api'
import { deviceCell, codeCell } from '@/composables/useDeviceCells'
import { copyText } from '@/composables/copyText'
import { esc } from '@/shared/dom'
import { PLACEHOLDER } from '@/shared/constants'
import { OUTCOME_BADGE, problemText, statusLabel } from '@/shared/outcome'
import EmptyState from '@/components/EmptyState.vue'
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

interface AuditQuery {
  deviceId: string
  limit: number
  authMethod: string
  subjectType: string
  subjectId: string
  clientId: string
}

interface Tab {
  label: string
  title: string
  headers: string[]
  cells: (row: Row) => string[]
  load: (query: AuditQuery) => Promise<Row[]>
  time: (row: Row) => string
}

const devices = useDevicesStore()

const mono = (text: unknown) => `<span class="mono">${esc(text ?? '')}</span>`
const muted = (text: unknown) => `<span class="muted">${esc(text ?? PLACEHOLDER)}</span>`
const badge = (text: string) => `<span class="badge">${esc(text)}</span>`

function textOf(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function requesterCell(row: Row): string {
  const origin = textOf(row.origin)
  if (origin && origin !== 'api') {
    return [badge('system'), mono(origin)].join(' ')
  }
  const name = textOf(row.name)
  const username = textOf(row.username)
  const subjectId = textOf(row.subject_id)
  const subjectType = textOf(row.subject_type)
  const authMethod = textOf(row.auth_method)
  const parts: string[] = []
  if (name && username && name !== username) {
    parts.push(`<span>${esc(name)}</span>`, muted(`(${username})`))
  } else if (name || username) {
    parts.push(`<span>${esc(name || username)}</span>`)
  } else if (subjectId) {
    parts.push(mono(subjectId))
  }
  if (subjectType) parts.push(badge(subjectType))
  if (authMethod) parts.push(badge(authMethod))
  if (row.client_ip) parts.push(muted(row.client_ip))
  return parts.join(' ') || PLACEHOLDER
}

function clip(html: string, title = '', narrow = false): string {
  const className = narrow ? 'audit-clip is-narrow' : 'audit-clip'
  const titleAttr = title ? ` title="${esc(title)}"` : ''
  return `<span class="${className}"${titleAttr}>${html}</span>`
}

function traceCell(value: unknown): string {
  const trace = textOf(value)
  if (!trace) return PLACEHOLDER
  return `<span class="mono" title="${esc(trace)}">${esc(trace.slice(0, 8))}…</span>`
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

type TabKey = 'api' | 'command' | 'job' | 'install' | 'link'

const TABS: Record<TabKey, Tab> = {
  api: {
    label: '接口调用',
    title: '每一次后台请求：谁、经哪个 OAuth 客户端、何种认证方式、从哪个 IP、调了什么、结果如何',
    headers: ['调用方', '请求', '状态', '耗时', '问题'],
    time: (row) => String(row.requested_at ?? ''),
    cells: (row) => [
      requesterCell(row),
      clip(
        `${mono(`${row.method} ${row.path}`)}${row.query ? ` <span class="muted">?${esc(row.query)}</span>` : ''}`,
        `${String(row.method ?? '')} ${String(row.path ?? '')}${row.query ? `?${String(row.query)}` : ''}`,
      ),
      mono(row.status_code),
      mono(`${row.duration_ms} ms`),
      muted(row.problem_type),
    ],
    load: (query) =>
      api.auditCalls({
        auth_method: query.authMethod || undefined,
        subject_type: query.subjectType || undefined,
        subject_id: query.subjectId || undefined,
        client_id: query.clientId || undefined,
        limit: query.limit,
      }),
  },
  command: {
    label: '命令流水',
    title: '每条发到设备的命令：发起来源、参数、结果、设备回报与关联追踪标识',
    headers: ['设备', '调用方', '动作', '参数', '状态', '原因', '耗时', '追踪'],
    time: (row) => String(row.created_at ?? ''),
    cells: (row) => {
      const record = row as unknown as CommandAuditRecord
      const duration =
        record.finished_at && record.created_at
          ? String(new Date(record.finished_at).getTime() - new Date(record.created_at).getTime())
          : null
      const params = record.params === null ? undefined : paramSummary(record.params)
      return [
        deviceCell(record.device_id),
        requesterCell(row),
        mono(record.action),
        params === undefined ? muted(undefined) : clip(muted(params)),
        statusBadge(record.status),
        muted(record.reason_code),
        mono(duration === null ? PLACEHOLDER : `${duration} ms`),
        traceCell(record.trace_id),
      ]
    },
    load: (query) =>
      api.auditCommands({ device_id: query.deviceId || undefined, limit: query.limit }),
  },
  job: {
    label: '后台任务',
    title: '配置好的后台任务自动执行了什么、为什么，以及关联的追踪标识',
    headers: ['设备', '喷头', '学号', '功能', '动作', '结果', '阈值', '原因', '追踪'],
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
        record.reason ? clip(muted(record.reason), record.reason, true) : muted(undefined),
        traceCell(record.trace_id),
      ]
    },
    load: (query) =>
      api.auditJobRuns({ device_id: query.deviceId || undefined, limit: query.limit }),
  },
  install: {
    label: '安装记录',
    title: '逐设备的版本安装确认：安装 = 设备真实上报的事实；抑制 = 强制发布的「别再推」标记',
    headers: ['设备', '版本', '种类'],
    time: (row) => String(row.applied_at ?? ''),
    cells: (row) => {
      const record = row as unknown as OtaInstallRow
      return [
        deviceCell(record.device_id),
        mono(record.version),
        record.kind === 'installed' ? '安装' : muted('抑制'),
      ]
    },
    load: (query) =>
      api.otaInstalls({ device_id: query.deviceId || undefined, limit: query.limit }),
  },
  link: {
    label: '链路历史',
    title: '设备的上线与下线事件（全队，或按上方设备过滤看单台）',
    headers: ['设备', '事件', '原因'],
    time: (row) => String(row.occurred_at ?? ''),
    cells: (row) => {
      const reason = textOf(row.reason)
      return [
        deviceCell(row.device_id as string),
        mono(row.event),
        reason ? clip(muted(reason), reason, true) : muted(undefined),
      ]
    },
    load: (query) => api.linkEvents({ device_id: query.deviceId || undefined, limit: query.limit }),
  },
}

const tab = ref<TabKey>('api')
const rows = ref<Record<string, Row[]>>({})
const selected = ref<Record<string, number>>({})
const scopeAll = ref(true)
const authMethod = ref('')
const subjectType = ref('')
const subjectId = ref('')
const clientId = ref('')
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
    const data = await def.load({
      deviceId,
      limit: limit.value,
      authMethod: authMethod.value,
      subjectType: subjectType.value,
      subjectId: subjectId.value,
      clientId: clientId.value,
    })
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
  const nextRow = rowsEls[next]
  if (!nextRow) return
  nextRow.tabIndex = 0
  nextRow.focus()
}

/** 详情字段顺序：时间 → 标识与来源 → 主体与客户端 → 认证 → 设备与请求 → 结果 → 载荷；未列出的字段按响应原序追加。 */
const DETAIL_FIELD_ORDER = [
  'requested_at',
  'occurred_at',
  'applied_at',
  'created_at',
  'finished_at',
  'request_id',
  'trace_id',
  'origin',
  'command_id',
  'subject_type',
  'subject_id',
  'client_id',
  'username',
  'name',
  'auth_method',
  'credential_hash',
  'client_ip',
  'user_agent',
  'device_id',
  'door_no',
  'session_id',
  'cert_no',
  'method',
  'path',
  'query',
  'action',
  'job',
  'version',
  'kind',
  'event',
  'status_code',
  'status',
  'outcome',
  'duration_ms',
  'threshold_s',
  'problem_type',
  'reason_code',
  'reason',
  'terminal_message',
  'detail',
  'params',
  'request_body',
  'response_body',
  'data',
]

const DETAIL_FIELD_ORDER_INDEX = new Map(DETAIL_FIELD_ORDER.map((key, index) => [key, index]))

function detailEntries(row: Row): [string, unknown][] {
  return Object.entries(row)
    .filter(([, value]) => value !== null && value !== undefined && value !== '')
    .sort(([a], [b]) => {
      const ai = DETAIL_FIELD_ORDER_INDEX.get(a) ?? DETAIL_FIELD_ORDER.length
      const bi = DETAIL_FIELD_ORDER_INDEX.get(b) ?? DETAIL_FIELD_ORDER.length
      return ai - bi
    })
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
            <div class="tabs" role="tablist" aria-label="审计类别">
              <button
                v-for="(def, key) in TABS"
                :key="key"
                type="button"
                class="tab"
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
              <template v-if="tab === 'api'">
                <select
                  v-model="subjectType"
                  aria-label="主体类型"
                  class="scope-select"
                  @change="reset"
                >
                  <option value="">全部 subject_type</option>
                  <option value="user">user</option>
                  <option value="application">application</option>
                </select>
                <input
                  v-model.trim="subjectId"
                  type="text"
                  aria-label="主体标识"
                  class="scope-select"
                  placeholder="subject_id"
                  autocomplete="off"
                  @change="reset"
                />
                <select
                  v-model="authMethod"
                  aria-label="认证方式"
                  class="scope-select"
                  @change="reset"
                >
                  <option value="">全部 auth_method</option>
                  <option value="session">session</option>
                  <option value="bearer">bearer</option>
                  <option value="device_enrollment">device_enrollment</option>
                  <option value="authorization_code">authorization_code</option>
                  <option value="logout_token">logout_token</option>
                  <option value="none">none</option>
                </select>
                <input
                  v-model.trim="clientId"
                  type="text"
                  aria-label="客户端标识"
                  class="scope-select"
                  placeholder="client_id"
                  autocomplete="off"
                  @change="reset"
                />
              </template>
              <select
                v-else
                v-model="scopeAll"
                aria-label="审计范围"
                class="scope-select"
                @change="reset"
              >
                <option :value="true">全部设备</option>
                <option :value="false">当前设备</option>
              </select>
              <input
                v-model.number="limit"
                type="number"
                min="1"
                max="500"
                aria-label="审计条数上限"
                @change="reset"
              />
              <button type="button" class="btn btn-ghost btn-sm" @click="reset">刷新</button>
            </div>
          </div>
          <div class="panel-body flush">
            <EmptyState v-if="currentRows.length === 0" text="暂无匹配记录" />
            <!-- eslint-disable vue/no-v-html -- 单元格是受控 HTML：动态内容在 cells 内统一经 esc() 转义 -->
            <table v-else class="table audit-table" role="tabpanel">
              <thead>
                <tr>
                  <th>时间</th>
                  <th v-for="title in currentTab.headers" :key="title">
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
                  :tabindex="index === (selectedIndex >= 0 ? selectedIndex : 0) ? 0 : -1"
                  @click="selectRow(index)"
                  @keydown="onTableKeydown"
                >
                  <td class="mono">
                    {{ fmtFullDateTime(currentTab.time ? currentTab.time(row) : undefined) }}
                  </td>
                  <td v-for="(cell, ci) in currentTab.cells(row)" :key="ci" v-html="cell" />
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
                @click="copyText(String(value))"
              >
                <span class="k">{{ key }}</span>
                <span class="v mono">{{ String(value) }}</span>
              </button>
            </div>
          </template>
          <EmptyState v-else text="点击任一行查看全部字段" />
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

/* 审计行一律单行：列内不折行，超宽走容器横向滚动；请求/参数与原因列在单元内
   限定宽度并省略，完整原文在详情面板 */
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

.audit-table :deep(.audit-clip) {
  display: inline-block;
  max-width: 460px;
  overflow: hidden;
  text-overflow: ellipsis;
  vertical-align: bottom;
}

.audit-table :deep(.audit-clip.is-narrow) {
  max-width: 180px;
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

/* 窄屏或矮视口：不再把页面锁在视口高度内；表格区保底可用高度并允许页面滚动 */
@media (max-width: 1080px), (max-height: 520px) {
  .audit {
    flex: 0 0 auto;
    overflow: visible;
  }

  .audit-split {
    display: flex;
    flex: 0 0 auto;
    flex-direction: column;
    min-height: auto;
  }

  .audit-split > .panel > .panel-body {
    flex: 0 0 auto;
    max-height: max(200px, 55vh);
  }
}
</style>
