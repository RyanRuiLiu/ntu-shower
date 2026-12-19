<script setup lang="ts">
import { ArrowDown, ArrowUp } from '@lucide/vue'
import { api } from '@/api'
import { deviceName } from '@/composables/useDeviceCells'
import { COPY } from '@/shared/copy'
import { PLACEHOLDER } from '@/shared/constants'
import StateViews from '@/components/StateViews.vue'
import EmptyState from '@/components/EmptyState.vue'
import { promptModal } from '@/stores/modal'
import { useDevicesStore } from '@/stores/devices'
import { useSessionStore } from '@/stores/session'
import { useToastStore } from '@/stores/toast'
import { computed, watch } from 'vue'

/**
 * 设备档案：清单、排序、重命名、信任与停用。
 *
 * 只负责"档案"这一件事；远程命令、调试通道、日志各有独立面板。
 * 清单与档案均只请求当前成员设备范围内的设备，范围外设备不发起读取。
 */
const devices = useDevicesStore()
const session = useSessionStore()
const toast = useToastStore()

const canRead = computed(() => session.canAccess(['device:read']))
const canWrite = computed(() => session.canAccess(['device:write']))
const canReorder = computed(() => canWrite.value && session.deviceScope.all_devices)
const scopedDevices = computed(() =>
  devices.devices.filter((device) => session.inDeviceScope(device.device_id)),
)
const scopedDeviceIds = computed(() => scopedDevices.value.map((device) => device.device_id))

async function patch(
  deviceId: string,
  body: { name?: string; trusted?: boolean; retired?: boolean },
  successText: string,
) {
  try {
    await api.patchDevice(deviceId, body)
    await devices.refreshRuntime(scopedDeviceIds.value)
    toast.show(successText, 'success')
  } catch (error) {
    toast.showError(error)
  }
}

async function rename(deviceId: string) {
  const device = devices.runtime.find((item) => item.device_id === deviceId)
  const name = await promptModal({
    title: '重命名设备',
    message: '显示名用于设备下拉与各处展示；设备 ID 不变。',
    input: { initial: device?.name || '', placeholder: '设备名称' },
  })
  if (!name) return
  await patch(deviceId, { name }, '已重命名')
}

async function toggleTrust(deviceId: string) {
  const device = devices.runtime.find((item) => item.device_id === deviceId)
  await patch(
    deviceId,
    { trusted: !device?.trusted },
    device?.trusted ? '已撤销信任' : '已授予信任',
  )
}

async function toggleRetired(deviceId: string) {
  const device = devices.runtime.find((item) => item.device_id === deviceId)
  await patch(
    deviceId,
    { retired: !device?.retired },
    device?.retired ? '已恢复' : '已停用，设备不会再上报数据',
  )
}

/** 顺序只有一份（下拉、设备表、统计接口都按它排），每次调整都是"本地换位 + 整单保存"。 */
async function moveDevice(deviceId: string, direction: 'up' | 'down') {
  if (!canReorder.value) return
  const ids = devices.runtime.map((item) => item.device_id)
  const from = ids.indexOf(deviceId)
  const to = direction === 'up' ? from - 1 : from + 1
  if (from === -1 || to < 0 || to >= ids.length) return
  const fromId = ids[from]
  const toId = ids[to]
  if (fromId === undefined || toId === undefined) return
  ids[from] = toId
  ids[to] = fromId
  try {
    await api.saveDeviceOrder(ids)
    // 清单顺序决定两份档案的渲染顺序：只刷 runtime 会沿用旧清单顺序，行位置不动
    await devices.refresh()
    await devices.refreshRuntime(scopedDeviceIds.value)
  } catch (error) {
    toast.showError(error)
  }
}

async function reloadAll() {
  try {
    await devices.refresh()
  } catch (error) {
    toast.showError(error)
  }
  await devices.refreshRuntime(scopedDeviceIds.value).catch(() => {})
}

watch(
  [canRead, scopedDeviceIds],
  ([active, ids]) => {
    if (active) void devices.refreshRuntime(ids).catch(() => {})
  },
  { immediate: true },
)
</script>

<template>
  <section class="panel">
    <div class="panel-head">
      <span class="panel-title">设备档案</span>
      <div class="panel-tools">
        <button type="button" class="btn btn-ghost btn-sm" @click="reloadAll">刷新</button>
      </div>
    </div>
    <div class="panel-body flush">
      <div
        v-if="devices.runtimeStatus === 'ready' && devices.runtimeFailures.length > 0"
        class="empty"
        role="alert"
      >
        <span
          :title="
            devices.runtimeFailures
              .map((item) => `${deviceName(item.device_id)}：${item.message}`)
              .join('\n')
          "
          >以下设备档案读取失败：{{
            devices.runtimeFailures.map((item) => deviceName(item.device_id)).join('、')
          }}</span
        >
        <button type="button" class="btn btn-ghost btn-sm" @click="reloadAll">重试</button>
      </div>
      <StateViews
        :status="devices.runtimeStatus"
        :error-text="devices.runtimeError"
        @retry="reloadAll"
      >
        <EmptyState v-if="!canRead" text="运维档案需要登录" />
        <EmptyState v-else-if="scopedDevices.length === 0" text="当前设备范围内没有可用设备" />
        <EmptyState v-else-if="devices.runtime.length === 0" :text="COPY.noDevices" />
        <div v-else class="table-scroll is-tall">
          <table class="table">
            <thead>
              <tr>
                <th>设备</th>
                <th>应用版本</th>
                <th>系统版本</th>
                <th>状态</th>
                <th>信任</th>
                <th>设备动作</th>
                <th>顺序</th>
                <th v-if="canWrite || canReorder" class="col-actions">操作</th>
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
                  <span class="badge" :class="device.online ? 'badge-green' : 'badge-red'">
                    {{ device.online ? COPY.deviceOnline : COPY.deviceOffline }}
                  </span>
                </td>
                <td>
                  <span class="badge" :class="device.trusted ? 'badge-green' : 'badge-amber'">
                    {{ device.trusted ? '已信任' : '未信任' }}
                  </span>
                  <span v-if="device.retired" class="badge badge-red">已停用</span>
                </td>
                <td class="mono" :title="(device.capabilities || []).join(', ')">
                  {{
                    (device.capabilities || []).length > 0 ? device.capabilities.length : '未声明'
                  }}
                </td>
                <td class="mono">
                  {{ index + 1 }}
                </td>
                <td v-if="canWrite || canReorder" class="col-actions">
                  <div class="btn-row">
                    <template v-if="canReorder">
                      <button
                        type="button"
                        class="btn btn-ghost btn-sm"
                        aria-label="上移"
                        title="上移"
                        :disabled="index === 0"
                        @click="moveDevice(device.device_id, 'up')"
                      >
                        <ArrowUp :size="14" aria-hidden="true" />
                      </button>
                      <button
                        type="button"
                        class="btn btn-ghost btn-sm"
                        aria-label="下移"
                        title="下移"
                        :disabled="index === devices.runtime.length - 1"
                        @click="moveDevice(device.device_id, 'down')"
                      >
                        <ArrowDown :size="14" aria-hidden="true" />
                      </button>
                    </template>
                    <template v-if="canWrite">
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
                    </template>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </StateViews>
    </div>
  </section>
</template>
