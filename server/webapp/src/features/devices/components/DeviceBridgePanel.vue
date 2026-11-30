<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { api } from '@/api'
import { problemText } from '@/shared/outcome'
import { useDevicesStore } from '@/stores/devices'
import { useToastStore } from '@/stores/toast'

/** 调试通道：查询/开启/关闭 ADB 桥，并给出本机连接命令。 */
const devices = useDevicesStore()
const toast = useToastStore()

const hasCurrent = computed(() => Boolean(devices.deviceId))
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

watch(
  () => devices.deviceId,
  () => {
    bridgeStepsVisible.value = false
    bridgeStatusText.value = ''
  },
  { immediate: true },
)
</script>

<template>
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
</template>

<style scoped>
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
