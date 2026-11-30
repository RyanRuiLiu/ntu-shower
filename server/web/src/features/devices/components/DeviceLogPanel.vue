<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { api } from '@/api'
import { statusOf } from '@/api/client'
import { problemText } from '@/shared/outcome'
import { fmtFullDateTime } from '@/shared/time'
import { useDevicesStore } from '@/stores/devices'

/** 设备日志：上次上送与实时读取。进入/切设备不自动读，避免无记录时反复撞提示。 */
const devices = useDevicesStore()
const hasCurrent = computed(() => Boolean(devices.deviceId))

const logKind = ref<'device' | 'crash' | 'ota'>('device')
/** 标题旁的短状态；长细节进日志视口——视口高度固定，状态切换不推动下方面板。 */
const logNote = ref('')
const logBody = ref('')
const logIsState = ref(true)
const logBusy = ref(false)

const LOG_ABSENT: Record<'device' | 'crash' | 'ota', string> = {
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
    if (statusOf(error) === 404) {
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

watch(
  () => devices.deviceId,
  () => {
    setLogState('', '尚未读取：点「上次上送」或「拉取最新」读取')
  },
  { immediate: true },
)
</script>

<template>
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
</template>

<style scoped>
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
</style>
