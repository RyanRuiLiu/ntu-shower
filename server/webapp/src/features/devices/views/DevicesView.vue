<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { api } from '@/api'
import { COPY, NEED_DEVICE, REBOOT_CONFIRM } from '@/shared/copy'
import { confirmModal, promptModal } from '@/stores/modal'
import { ArrowDown, ArrowUp } from 'lucide-vue-next'
import { fmtFullDateTime } from '@/shared/time'
import { serverNowMs } from '@/api/client'
import { outcomeText, problemText } from '@/shared/outcome'
import StateViews from '@/shared/StateViews.vue'
import { HOLD_COPY } from '@/features/hold/copy'
import { storeToRefs } from 'pinia'
import { useHoldStore } from '@/stores/hold'
import { PLACEHOLDER } from '@/shared/constants'
import { useDevicesStore } from '@/stores/devices'
import { useSessionStore } from '@/stores/session'
import { useToastStore } from '@/stores/toast'

/**
 * 设备：档案维护 + 日志 + 远程命令 + 今晚延长服务 + 调试通道。
 *
 * 远程命令区始终针对当前选中的设备——设备上下文在面板头部显式标出
 * （名称 + 在线徽章），看一眼就知道按钮会作用到哪台。
 */
const devices = useDevicesStore()
const session = useSessionStore()
const toast = useToastStore()
const hold = useHoldStore()
const { working: holdWorking } = storeToRefs(hold)

/** 维护动作互斥：任一进行中整组禁用，进行中的那个换标签。 */
const maintBusy = ref('')

const current = computed(() => devices.currentDevice)
const hasCurrent = computed(() => Boolean(devices.deviceId))

// ── 档案表 ──
async function rename(deviceId: string) {
  const device = devices.runtime.find((item) => item.device_id === deviceId)
  const name = await promptModal({
    title: '重命名设备',
    message: '显示名用于设备下拉与各处展示；设备 ID 不变。',
    input: { initial: device?.name || '', placeholder: '设备名称' },
  })
  if (!name) return
  try {
    await api.patchDevice(deviceId, { name })
    await devices.refreshRuntime()
    toast.show('已重命名', 'success')
  } catch (error) {
    toast.show(problemText(error), 'error')
  }
}

async function toggleTrust(deviceId: string) {
  const device = devices.runtime.find((item) => item.device_id === deviceId)
  try {
    await api.patchDevice(deviceId, { trusted: !device?.trusted })
    await devices.refreshRuntime()
    toast.show(device?.trusted ? '已撤销信任' : '已授予信任', 'success')
  } catch (error) {
    toast.show(problemText(error), 'error')
  }
}

async function toggleRetired(deviceId: string) {
  const device = devices.runtime.find((item) => item.device_id === deviceId)
  try {
    await api.patchDevice(deviceId, { retired: !device?.retired })
    await devices.refreshRuntime()
    toast.show(device?.retired ? '已恢复' : '已停用，设备不会再上报数据', 'success')
  } catch (error) {
    toast.show(problemText(error), 'error')
  }
}

/** 顺序只有一份（下拉、设备表、统计接口都按它排），每次调整都是"本地换位 + 整单保存"。 */
async function moveDevice(deviceId: string, direction: 'up' | 'down') {
  const ids = devices.runtime.map((item) => item.device_id)
  const from = ids.indexOf(deviceId)
  const to = direction === 'up' ? from - 1 : from + 1
  if (from === -1 || to < 0 || to >= ids.length) return
  ;[ids[from], ids[to]] = [ids[to], ids[from]]
  try {
    await api.saveDeviceOrder(ids)
    // 清单顺序决定两份档案的渲染顺序：只刷 runtime 会沿用旧清单顺序，行位置不动
    await devices.refresh()
    await devices.refreshRuntime()
  } catch (error) {
    toast.show(problemText(error), 'error')
  }
}

async function reloadAll() {
  try {
    await devices.refresh()
  } catch (error) {
    toast.show(problemText(error), 'error')
  }
  await devices.refreshRuntime().catch(() => {})
}

// ── 设备日志 ──
const logKind = ref<'device' | 'crash' | 'ota'>('device')
/** 标题旁的短状态；长细节进日志视口——视口高度固定，状态切换不推动下方面板。 */
const logNote = ref('')
const logBody = ref('')
const logIsState = ref(true)
const logBusy = ref(false)

const LOG_ABSENT: Record<string, string> = {
  device: '设备上暂无 device.log',
  crash: '设备上暂无 crash.log：该设备自上次安装以来没有崩溃过',
  ota: '设备上暂无 ota-install.log：还没有发起过安装',
}

function setLogState(note: string, detail: string) {
  logNote.value = note
  logBody.value = detail
  logIsState.value = true
}

function setLogContent(note: string, text: string) {
  logNote.value = note
  logBody.value = text || '(空)'
  logIsState.value = false
  // 日志是追加写的，默认看最新：换内容后滚到底部
  requestAnimationFrame(() => {
    const pre = document.getElementById('deviceLogView')
    if (pre) pre.scrollTop = pre.scrollHeight
  })
}

async function loadStoredLog() {
  const deviceId = devices.deviceId
  if (logBusy.value) return
  if (!deviceId) {
    setLogState('', '未选择设备')
    return
  }
  logBusy.value = true
  const kind = logKind.value
  setLogState('正在读取上次上送…', '')
  try {
    const result = await api.deviceLogs(deviceId, kind)
    if (deviceId !== devices.deviceId) return
    setLogContent(`上次上送于 ${fmtFullDateTime(result.uploaded_at)}`, result.content)
  } catch (error) {
    if (deviceId !== devices.deviceId) return
    // 没有上送记录不是故障：与实时读取同一句话，不伪装成错误
    if ((error as { status?: number }).status === 404) {
      setLogState('', LOG_ABSENT[kind])
      return
    }
    setLogState('读取失败', problemText(error))
  } finally {
    logBusy.value = false
  }
}

async function loadLiveLog() {
  const deviceId = devices.deviceId
  if (logBusy.value) return
  if (!deviceId) {
    setLogState('', '未选择设备')
    return
  }
  logBusy.value = true
  const kind = logKind.value
  setLogState('正在从设备读取最新日志…', '')
  try {
    const result = await api.deviceLogLive(deviceId, kind)
    if (deviceId !== devices.deviceId) return
    if (!result.present) {
      setLogState('', LOG_ABSENT[kind])
      return
    }
    const suffix = result.truncated ? ` · 仅显示最近 ${result.lines} 行` : ''
    setLogContent(`设备实时 · ${fmtFullDateTime(result.read_at)}${suffix}`, result.content)
  } catch (error) {
    if (deviceId !== devices.deviceId) return
    try {
      const stored = await api.deviceLogs(deviceId, kind)
      if (deviceId !== devices.deviceId) return
      setLogContent(
        '实时读取失败 · 显示上次上送',
        `实时读取失败：${problemText(error)}\n\n${stored.content}`,
      )
    } catch (storedError) {
      if (deviceId !== devices.deviceId) return
      setLogState(
        '读取失败',
        `实时读取失败：${problemText(error)}；也没有上送记录：${problemText(storedError)}`,
      )
    }
  } finally {
    logBusy.value = false
  }
}

// ── 远程命令 ──
const command = ref('')
const execHistory: string[] = []
const historyIndex = ref(-1)
const execOutput = ref('')
const execOutputVisible = ref(false)
const execBusy = ref(false)

function recallHistory(step: number) {
  if (execHistory.length === 0) return
  historyIndex.value = Math.min(Math.max(historyIndex.value + step, -1), execHistory.length - 1)
  command.value = historyIndex.value < 0 ? '' : execHistory[execHistory.length - 1 - historyIndex.value]
}

async function runExec() {
  const deviceId = devices.deviceId
  const cmd = command.value.trim()
  if (!deviceId) {
    toast.show(NEED_DEVICE, 'error')
    return
  }
  if (!cmd) {
    toast.show('失败 · 请先填写命令', 'error')
    return
  }
  if (execHistory[execHistory.length - 1] !== cmd) execHistory.push(cmd)
  historyIndex.value = -1
  execBusy.value = true
  execOutputVisible.value = false
  try {
    const result = await api.exec(deviceId, cmd)
    if (deviceId !== devices.deviceId) return
    const output = (result.data?.output as string) ?? ''
    execOutput.value = output || outcomeText(result)
    execOutputVisible.value = true
    if (result.status === 'ok') toast.show('已完成', 'success')
    else toast.show(outcomeText(result), 'error')
  } catch (error) {
    toast.show(problemText(error), 'error')
  } finally {
    execBusy.value = false
  }
}

async function doAppRestart() {
  if (!(await confirmModal({ title: '重启 NTU Shower', message: '期间设备会短暂离线。', danger: true }))) return
  maintBusy.value = 'appRestart'
  try {
    await api.appRestart(devices.deviceId)
    toast.show('已完成 · 重启指令已下发', 'success')
  } catch (error) {
    toast.show(problemText(error), 'error')
  } finally {
    maintBusy.value = ''
  }
}

async function doReboot() {
  if (hold.locksPowerRewrite) {
    toast.show(HOLD_COPY.lock, 'error')
    return
  }
  if (!(await confirmModal({ title: '重启设备', message: REBOOT_CONFIRM, danger: true, confirmText: '重启' }))) return
  maintBusy.value = 'reboot'
  try {
    const result = await api.reboot(devices.deviceId)
    toast.show(outcomeText(result), result.status === 'ok' ? 'success' : 'error')
  } catch (error) {
    toast.show(problemText(error), 'error')
  } finally {
    maintBusy.value = ''
  }
}

async function onClockSet() {
  if (hold.locksPowerRewrite) {
    toast.show(HOLD_COPY.lock, 'error')
    return
  }
  const datetime = await promptModal({
    title: '设置设备系统时间',
    message: '设备钟将被改写为下列时刻；写钟后按电源计划重布 MCU。',
    confirmText: '设置',
    input: {
      label: '设备本地时刻（YYYY-MM-DD HH:MM:SS）',
      initial: fmtFullDateTime(new Date(serverNowMs()).toISOString()),
      validate: (value) => (/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/.test(value.trim()) ? null : '时间格式应为 YYYY-MM-DD HH:MM:SS'),
    },
  })
  if (!datetime) return
  maintBusy.value = 'clock'
  try {
    const result = await api.clockSet(devices.deviceId, datetime.trim())
    toast.show(outcomeText(result), result.status === 'ok' ? 'success' : 'error')
  } catch (error) {
    toast.show(problemText(error), 'error')
  } finally {
    maintBusy.value = ''
  }
}

async function onBathRestart() {
  if (hold.locksPowerRewrite) {
    toast.show(HOLD_COPY.lock, 'error')
    return
  }
  if (!(await confirmModal({ title: '重启浴室 App', message: '进行中的会话会被中断。', danger: true, confirmText: '重启' }))) return
  maintBusy.value = 'bathRestart'
  try {
    const result = await api.bathRestart(devices.deviceId)
    toast.show(outcomeText(result), result.status === 'ok' ? 'success' : 'error')
  } catch (error) {
    toast.show(problemText(error), 'error')
  } finally {
    maintBusy.value = ''
  }
}

// ── 免费名单 ──
const freelistVisible = ref(false)
const freelistInput = ref('')

function closeFreelist() {
  freelistVisible.value = false
  freelistInput.value = ''
}

/** 先把设备上那份读成功再展开：空框看着像空名单，正是最容易按出误删的那种误判。 */
async function openFreelist() {
  const deviceId = devices.deviceId
  if (!deviceId || maintBusy.value !== '') return
  maintBusy.value = 'freelist'
  try {
    const result = await api.freelist(deviceId)
    if (deviceId !== devices.deviceId) return
    if (result.status !== 'ok') {
      toast.show(outcomeText(result), 'error')
      return
    }
    freelistVisible.value = true
    freelistInput.value = result.students.join('\n')
  } catch (error) {
    if (deviceId !== devices.deviceId) return
    toast.show(problemText(error), 'error')
  } finally {
    maintBusy.value = ''
  }
}

/** 整份替换；空名单是合法内容。空行就地滤掉，不交给服务端 422。 */
async function saveFreelist() {
  const deviceId = devices.deviceId
  if (maintBusy.value !== '') return
  maintBusy.value = 'freelist'
  const students = freelistInput.value
    .split('\n')
    .map((line) => line.trim())
    .filter((line) => line !== '')
  try {
    const result = await api.saveFreelist(deviceId, students)
    if (deviceId !== devices.deviceId) return
    toast.show(outcomeText(result), result.status === 'ok' ? 'success' : 'error')
  } catch (error) {
    if (deviceId !== devices.deviceId) return
    toast.show(problemText(error), 'error')
  } finally {
    maintBusy.value = ''
  }
}

// ── 调试通道 ──
/** 通道现态一行：查询/开关后更新，未查询时显示占位符。 */
const bridgeStatusText = ref('')
const bridgeStepsVisible = ref(false)
const bridgeTunnelCmd = ref('')
const bridgeAdbCmd = ref('')
const bridgeBusy = ref('')

function showConnectSteps(status: { port?: number; ssh_target?: string }) {
  if (typeof status.port !== 'number') {
    bridgeStepsVisible.value = false
    return
  }
  bridgeTunnelCmd.value = `ssh -N -L ${status.port}:127.0.0.1:${status.port} ${status.ssh_target ?? ''}`
  bridgeAdbCmd.value = `adb connect 127.0.0.1:${status.port}`
  bridgeStepsVisible.value = true
}

async function refreshBridge(deviceId: string) {
  const status = await api.bridgeStatus(deviceId)
  if (deviceId !== devices.deviceId) return
  if (!status.open) {
    bridgeStatusText.value = '通道未开启'
    bridgeStepsVisible.value = false
    return
  }
  const parts = [`世代 ${status.generation}`]
  if (!status.device_connected) parts.push('设备端未接入')
  if (!status.adb_client_connected) parts.push('本机 ADB 未连接')
  parts.push(`${status.expires_in_s} 秒后到期`)
  bridgeStatusText.value = `通道已开启 · ${parts.join(' · ')}`
  showConnectSteps(status)
}

async function bridgeStatus() {
  const deviceId = devices.deviceId
  if (!deviceId || bridgeBusy.value !== '') return
  bridgeBusy.value = 'status'
  try {
    await refreshBridge(deviceId)
  } catch (error) {
    if (deviceId !== devices.deviceId) return
    toast.show(problemText(error), 'error')
  } finally {
    bridgeBusy.value = ''
  }
}

async function bridgeOpen() {
  const deviceId = devices.deviceId
  if (!deviceId || bridgeBusy.value !== '') return
  bridgeBusy.value = 'open'
  try {
    await api.bridgeOpen(deviceId)
    if (deviceId !== devices.deviceId) return
    toast.show('通道已开启', 'success')
    await refreshBridge(deviceId)
  } catch (error) {
    if (deviceId !== devices.deviceId) return
    toast.show(problemText(error), 'error')
  } finally {
    bridgeBusy.value = ''
  }
}

async function bridgeClose() {
  const deviceId = devices.deviceId
  if (!deviceId || bridgeBusy.value !== '') return
  bridgeBusy.value = 'close'
  try {
    await api.bridgeClose(deviceId)
    if (deviceId !== devices.deviceId) return
    toast.show('通道已关闭', 'success')
    await refreshBridge(deviceId)
  } catch (error) {
    if (deviceId !== devices.deviceId) return
    toast.show(problemText(error), 'error')
  } finally {
    bridgeBusy.value = ''
  }
}

function copyFrom(id: string) {
  const el = document.getElementById(id) as HTMLInputElement | null
  if (!el) return
  navigator.clipboard.writeText(el.value).then(
    () => toast.show('已复制', 'success'),
    () => toast.show('复制失败', 'error'),
  )
}

// ── 切设备联动 ──
const currentLabel = computed(() => {
  const device = devices.currentDevice
  return device ? device.name || device.device_id : '未选择设备'
})

const holdStatusLine = computed(() => hold.statusLine)
const holdButtonText = computed(() => hold.buttonText)

/** 挂载即装载一次；切设备：命令、名单、桥全部回到"新设备的未操作态"。
 *  日志不随进入/切设备自动读取——设备上没有上送记录时每次都会撞出一次提示；
 *  读哪份、何时读，交给面板上的按钮。 */
watch(
  () => devices.deviceId,
  () => {
    void hold.refresh()
    bridgeStepsVisible.value = false
    execOutputVisible.value = false
    closeFreelist()
    bridgeStatusText.value = ''
    setLogState('', '尚未读取：点「上次上送」或「拉取最新」读取')
  },
  { immediate: true },
)

watch(
  () => session.active,
  (active) => {
    if (active) {
      void devices.refreshRuntime().catch(() => {})
      void hold.refresh()
    }
  },
  { immediate: true },
)
</script>

<template>
  <div class="page">
    <section class="panel">
      <div class="panel-head">
        <span class="panel-title">设备档案</span>
        <div class="panel-tools">
          <button
            type="button"
            class="btn btn-ghost btn-sm"
            @click="reloadAll"
          >
            刷新
          </button>
        </div>
      </div>
      <div class="panel-body flush">
        <StateViews
          :status="devices.runtimeStatus"
          :error-text="devices.runtimeError"
          @retry="reloadAll"
        >
          <div
            v-if="!session.active"
            class="empty"
          >
            运维档案需要登录
          </div>
          <div
            v-else-if="devices.runtime.length === 0"
            class="empty"
          >
            暂无设备接入
          </div>
          <div
            v-else
            class="table-scroll device-table-scroll"
          >
            <table
              class="table"
            >
              <thead>
                <tr>
                  <th>设备</th>
                  <th>应用版本</th>
                  <th>系统版本</th>
                  <th>状态</th>
                  <th>信任</th>
                  <th>设备动作</th>
                  <th>顺序</th>
                  <th class="col-actions">
                    操作
                  </th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="(device, index) in devices.runtime"
                  :key="device.device_id"
                  :data-id="device.device_id"
                >
                  <td>
                    <div class="nowrap">
                      {{ device.name || PLACEHOLDER }}
                    </div>
                    <code class="nowrap">{{ device.device_id }}</code>
                  </td>
                  <td class="mono">
                    {{ device.app_version }} <span class="muted">({{ device.version_code }})</span>
                  </td>
                  <td class="mono">
                    {{ device.os_version }}
                  </td>
                  <td>
                    <span
                      class="badge"
                      :class="device.online ? 'badge-green' : 'badge-red'"
                    >
                      {{ device.online ? '在线' : '离线' }}
                    </span>
                  </td>
                  <td>
                    <span
                      class="badge"
                      :class="device.trusted ? 'badge-green' : 'badge-amber'"
                    >
                      {{ device.trusted ? '已信任' : '未信任' }}
                    </span>
                    <span
                      v-if="device.retired"
                      class="badge badge-red"
                    >已停用</span>
                  </td>
                  <td
                    class="mono"
                    :title="(device.capabilities || []).join(', ')"
                  >
                    {{ (device.capabilities || []).length > 0 ? device.capabilities.length : '未声明' }}
                  </td>
                  <td class="mono">
                    {{ index + 1 }}
                  </td>
                  <td class="col-actions">
                    <div class="btn-row">
                      <button
                        type="button"
                        class="btn btn-ghost btn-sm"
                        :disabled="index === 0"
                        @click="moveDevice(device.device_id, 'up')"
                      >
                        <ArrowUp
                          :size="14"
                          aria-hidden="true"
                        />
                      </button>
                      <button
                        type="button"
                        class="btn btn-ghost btn-sm"
                        :disabled="index === devices.runtime.length - 1"
                        @click="moveDevice(device.device_id, 'down')"
                      >
                        <ArrowDown
                          :size="14"
                          aria-hidden="true"
                        />
                      </button>
                      <button
                        type="button"
                        class="btn btn-ghost btn-sm"
                        @click="rename(device.device_id)"
                      >
                        重命名
                      </button>
                      <button
                        type="button"
                        class="btn btn-ghost btn-sm"
                        @click="toggleTrust(device.device_id)"
                      >
                        {{ device.trusted ? '撤销信任' : '授予信任' }}
                      </button>
                      <button
                        type="button"
                        class="btn btn-ghost btn-sm"
                        @click="toggleRetired(device.device_id)"
                      >
                        {{ device.retired ? '恢复' : '停用' }}
                      </button>
                    </div>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </StateViews>
      </div>
    </section>

    <section class="panel">
      <div class="panel-head">
        <span class="panel-title">远程命令</span>
        <span class="panel-note">作用于 <span class="nowrap">{{ currentLabel }}</span></span>
        <span
          v-if="current"
          class="badge"
          :class="current.online ? 'badge-green' : 'badge-red'"
        >
          {{ current.online ? COPY.deviceOnline : COPY.deviceOffline }}
        </span>
      </div>
      <div class="panel-body">
        <div class="cmd-groups">
          <div class="cmd-group">
            <div class="cmd-group-label">
              今晚延长服务
            </div>
            <div class="btn-row">
              <button
                type="button"
                class="btn btn-sm"
                :disabled="!hasCurrent || holdWorking"
                @click="hold.doHold"
              >
                {{ holdButtonText }}
              </button>
              <button
                type="button"
                class="btn btn-ghost btn-sm"
                :disabled="!hasCurrent || holdWorking"
                @click="hold.doResume"
              >
                {{ HOLD_COPY.buttonResume }}
              </button>
            </div>
            <div class="cmd-status">
              {{ holdStatusLine }}
            </div>
          </div>

          <div class="cmd-group">
            <div class="cmd-group-label">
              维护
            </div>
            <div class="btn-row">
              <button
                type="button"
                class="btn btn-ghost btn-sm"
                :disabled="!hasCurrent || maintBusy !== ''"
                @click="onClockSet"
              >
                {{ maintBusy === 'clock' ? '正在设置…' : '修改设备端时间' }}
              </button>
              <button
                type="button"
                class="btn btn-ghost btn-sm"
                :disabled="!hasCurrent || maintBusy !== ''"
                @click="openFreelist"
              >
                {{ maintBusy === 'freelist' ? '正在读取…' : '免费名单' }}
              </button>
              <button
                type="button"
                class="btn btn-ghost btn-sm"
                :disabled="!hasCurrent || maintBusy !== ''"
                @click="doAppRestart"
              >
                {{ maintBusy === 'appRestart' ? '正在重启…' : '重启 NTU Shower' }}
              </button>
              <button
                type="button"
                class="btn btn-ghost btn-sm"
                :disabled="!hasCurrent || maintBusy !== ''"
                @click="onBathRestart"
              >
                {{ maintBusy === 'bathRestart' ? '正在重启…' : '重启浴室 App' }}
              </button>
              <button
                type="button"
                class="btn btn-danger btn-sm"
                :disabled="!hasCurrent || maintBusy !== ''"
                @click="doReboot"
              >
                {{ maintBusy === 'reboot' ? '正在重启…' : '重启设备' }}
              </button>
            </div>
          </div>
        </div>

        <div
          v-if="freelistVisible"
          class="freelist"
        >
          <div class="field">
            <label for="freelistInput">免费名单<span class="muted"> · 一行一个学号，名单里的人不收费</span></label>
            <textarea
              id="freelistInput"
              v-model="freelistInput"
              rows="8"
              spellcheck="false"
            />
            <div class="hint">
              改动在浴室 App 下次启动时生效。
            </div>
          </div>
          <div class="btn-row">
            <button
              type="button"
              class="btn btn-sm"
              :disabled="maintBusy !== ''"
              @click="saveFreelist"
            >
              {{ maintBusy === 'freelist' ? '正在保存…' : '保存' }}
            </button>
            <button
              type="button"
              class="btn btn-ghost btn-sm"
              @click="closeFreelist"
            >
              收起
            </button>
          </div>
        </div>

        <div class="terminal">
          <div class="terminal-input">
            <span
              class="terminal-prompt"
              aria-hidden="true"
            >#</span>
            <input
              v-model="command"
              class="mono"
              type="text"
              autocomplete="off"
              spellcheck="false"
              :disabled="!hasCurrent"
              placeholder="以 root 身份执行，回车发送；↑↓ 翻历史"
              @keydown.enter.prevent="runExec"
              @keydown.up.prevent="recallHistory(1)"
              @keydown.down.prevent="recallHistory(-1)"
            >
            <button
              type="button"
              class="btn btn-sm"
              :disabled="!hasCurrent || execBusy"
              @click="runExec"
            >
              {{ execBusy ? '正在执行…' : '执行' }}
            </button>
          </div>
          <pre
            v-if="execOutputVisible"
            class="terminal-output"
          >{{ execOutput }}</pre>
        </div>
      </div>
    </section>

    <section class="panel">
      <div class="panel-head">
        <span class="panel-title">调试通道</span>
        <span class="panel-note">将设备的 ADB 端口转发至本机</span>
      </div>
      <div class="panel-body">
        <div class="btn-row">
          <button
            type="button"
            class="btn btn-ghost btn-sm"
            :disabled="!hasCurrent || bridgeBusy !== ''"
            @click="bridgeStatus"
          >
            {{ bridgeBusy === 'status' ? '正在查询…' : '查询状态' }}
          </button>
          <button
            type="button"
            class="btn btn-sm"
            :disabled="!hasCurrent || bridgeBusy !== ''"
            @click="bridgeOpen"
          >
            {{ bridgeBusy === 'open' ? '正在开启…' : '开启通道' }}
          </button>
          <button
            type="button"
            class="btn btn-ghost btn-sm"
            :disabled="!hasCurrent || bridgeBusy !== ''"
            @click="bridgeClose"
          >
            {{ bridgeBusy === 'close' ? '正在关闭…' : '关闭通道' }}
          </button>
        </div>
        <div class="cmd-status bridge-status">
          {{ bridgeStatusText || '—' }}
        </div>
        <div class="hint bridge-hint">
          点击「开启通道」，然后在本机执行此处给出的连接命令。连接成功后，<code class="mono">adb devices</code>
          中将出现该设备。
        </div>
        <div
          v-if="bridgeStepsVisible"
          class="field bridge-steps"
        >
          <span class="field-label">在本机执行以下两条命令</span>
          <div class="field-row">
            <input
              id="bridgeTunnelCmd"
              v-model="bridgeTunnelCmd"
              class="mono"
              type="text"
              readonly
              aria-label="SSH 隧道命令"
            >
            <button
              type="button"
              class="btn btn-ghost btn-sm"
              @click="copyFrom('bridgeTunnelCmd')"
            >
              复制
            </button>
          </div>
          <div class="field-row">
            <input
              id="bridgeAdbCmd"
              v-model="bridgeAdbCmd"
              class="mono"
              type="text"
              readonly
              aria-label="ADB 连接命令"
            >
            <button
              type="button"
              class="btn btn-ghost btn-sm"
              @click="copyFrom('bridgeAdbCmd')"
            >
              复制
            </button>
          </div>
        </div>
      </div>
    </section>

    <section class="panel">
      <div class="panel-head">
        <span class="panel-title">设备日志</span>
        <span
          v-if="logNote"
          class="panel-note"
        >{{ logNote }}</span>
        <div class="panel-tools">
          <select
            id="inLogKind"
            v-model="logKind"
            aria-label="日志种类"
            :disabled="!hasCurrent || logBusy"
            @change="loadStoredLog"
          >
            <option value="device">
              device.log
            </option>
            <option value="crash">
              crash.log
            </option>
            <option value="ota">
              ota-install.log
            </option>
          </select>
          <button
            type="button"
            class="btn btn-ghost btn-sm"
            :disabled="!hasCurrent || logBusy"
            @click="loadStoredLog"
          >
            上次上送
          </button>
          <button
            type="button"
            class="btn btn-sm"
            :disabled="!hasCurrent || logBusy"
            @click="loadLiveLog"
          >
            拉取最新
          </button>
        </div>
      </div>
      <div class="panel-body">
        <pre
          id="deviceLogView"
          class="log-view"
          :class="{ 'is-state': logIsState }"
        >{{ logBody }}</pre>
      </div>
    </section>
  </div>
</template>

<style scoped>
/* 设备多时表内滚动：远程命令与日志面板不被推到列表底部 */
.device-table-scroll {
  max-height: 50vh;
  overflow: auto;
}

.cmd-groups {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(320px, 100%), 1fr));
  gap: var(--sp-4);
}

.cmd-group-label {
  font-size: var(--fs-small);
  color: var(--muted);
  margin-bottom: var(--sp-2);
}

.cmd-status {
  margin-top: var(--sp-2);
  font-size: var(--fs-body);
  color: var(--text);
}

.freelist {
  margin-top: var(--sp-4);
  padding-top: var(--sp-4);
  border-top: 1px dashed var(--border);
}

.terminal {
  margin-top: var(--sp-4);
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: var(--sp-3);
}

.terminal-input {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
}

.terminal-prompt {
  color: var(--green);
  font-family: var(--font-mono);
  font-weight: 600;
}

.terminal-input input {
  flex: 1;
}

.terminal-output {
  margin-top: var(--sp-2);
  padding: var(--sp-3);
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  font-family: var(--font-mono);
  font-size: var(--fs-small);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  max-height: 320px;
  overflow-y: auto;
}

.log-view {
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: var(--sp-3);
  font-family: var(--font-mono);
  font-size: var(--fs-small);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  /* 视口高度固定：读取中、失败、就绪之间切换不改变文档流高度 */
  height: 320px;
  overflow-y: auto;
}

.log-view.is-state {
  color: var(--muted);
}

.bridge-hint {
  margin-top: var(--sp-2);
}

.bridge-steps {
  margin-top: var(--sp-3);
}

.bridge-steps .field-row {
  margin-bottom: var(--sp-2);
}
</style>
