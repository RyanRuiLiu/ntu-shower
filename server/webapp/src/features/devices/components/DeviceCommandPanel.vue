<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { api } from '@/api'
import { deviceLabel } from '@/composables/useDeviceCells'
import { COPY, NEED_DEVICE, REBOOT_CONFIRM } from '@/shared/copy'
import { fmtFullDateTime } from '@/shared/time'
import { serverNowMs } from '@/api/client'
import { outcomeText, problemText } from '@/shared/outcome'
import { HOLD_COPY } from '@/features/hold/copy'
import { confirmModal, promptModal } from '@/stores/modal'
import { useHoldStore } from '@/stores/hold'
import { useDevicesStore } from '@/stores/devices'
import { useSessionStore } from '@/stores/session'
import { useToastStore } from '@/stores/toast'

/**
 * 远程命令：今晚延长服务、维护动作、免费名单与 root 终端。
 *
 * 维护动作互斥：任一进行中整组禁用，进行中的那个换标签。
 * 远程命令区始终针对当前选中的设备——设备上下文在面板头部显式标出。
 */
const devices = useDevicesStore()
const session = useSessionStore()
const toast = useToastStore()
const hold = useHoldStore()
const { working: holdWorking } = storeToRefs(hold)

const maintBusy = ref('')
const current = computed(() => devices.currentDevice)
const hasCurrent = computed(() => Boolean(devices.deviceId))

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

const currentLabel = computed(() => {
  const device = devices.currentDevice
  return device ? deviceLabel(device) : '未选择设备'
})

const holdStatusLine = computed(() => hold.statusLine)
const holdButtonText = computed(() => hold.buttonText)

watch(
  () => devices.deviceId,
  () => {
    void hold.refresh()
    execOutputVisible.value = false
    closeFreelist()
  },
  { immediate: true },
)

watch(
  () => session.active,
  (active) => {
    if (active) void hold.refresh()
  },
  { immediate: true },
)
</script>

<template>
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
            aria-label="设备命令"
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
</template>

<style scoped>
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
</style>
