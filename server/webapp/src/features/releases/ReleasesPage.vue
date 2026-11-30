<script setup lang="ts">
import { computed, onMounted, ref, useTemplateRef } from 'vue'
import type { ReleaseRecord } from '@/api/types'
import { api } from '@/api'
import { NEED_DEVICE } from '@/shared/copy'
import { confirmModal } from '@/shared/modal'
import { problemText } from '@/shared/outcome'
import { PLACEHOLDER } from '@/shared/constants'
import { fmtFullDateTime } from '@/shared/time'
import StateViews from '@/shared/StateViews.vue'
import { useDevicesStore } from '@/stores/devices'
import { useToastStore } from '@/stores/toast'

const devices = useDevicesStore()

/**
 * 发布：OTA 的登记与下架。上传是 multipart，Content-Type 由浏览器按 boundary
 * 生成，不能预设。下架是紧急止损；「清除安装确认」只在强制发布的行上出现——
 * 普通发布靠版本号判定，清确认不改变任何行为。
 */
const toast = useToastStore()

const releases = ref<ReleaseRecord[]>([])
const version = ref('')
const versionCode = ref('')
const force = ref(false)
const target = ref('')
const uploading = ref(false)
const loadError = ref('')
const loading = ref(true)
const fileInput = useTemplateRef<HTMLInputElement>('apkFile')

async function reload() {
  loading.value = true
  loadError.value = ''
  try {
    releases.value = await api.releases()
  } catch (error) {
    loadError.value = problemText(error)
  } finally {
    loading.value = false
  }
}

/** 首装转圈、刷新静默：已有内容时不整块闪烁成加载态。 */
const viewStatus = computed(() => {
  if (loadError.value) return 'error'
  if (loading.value && releases.value.length === 0) return 'loading'
  return 'ready'
})

async function upload() {
  const file = fileInput.value?.files?.[0]
  if (!file || !version.value.trim() || !versionCode.value) {
    toast.show('请选择 APK 文件，并填写版本名与版本号', 'error')
    return
  }
  const form = new FormData()
  form.set('version', version.value.trim())
  form.set('version_code', String(versionCode.value))
  form.set('file', file)
  if (force.value) form.set('force', 'true')
  if (target.value.trim()) form.set('target', target.value.trim())

  uploading.value = true
  try {
    const result = await api.uploadRelease(form)
    toast.show(`已发布 ${result.version}，已通知 ${result.notified_devices.length} 台设备`, 'success')
    version.value = ''
    versionCode.value = ''
    force.value = false
    if (fileInput.value) fileInput.value.value = ''
    await reload()
  } catch (error) {
    toast.show(problemText(error), 'error')
  } finally {
    uploading.value = false
  }
}

async function remove(version: string) {
  if (!(await confirmModal({ title: '下架发布', message: `下架 ${version}？安装途中的设备将不再接收该版本。`, danger: true, confirmText: '下架' }))) return
  try {
    await api.deleteRelease(version)
    toast.show('已下架', 'success')
    await reload()
  } catch (error) {
    toast.show(problemText(error), 'error')
  }
}

async function rearm(item: ReleaseRecord) {
  if (!devices.deviceId) {
    toast.show(NEED_DEVICE, 'error')
    return
  }
  try {
    const result = await api.rearmRelease(item.version, devices.deviceId)
    toast.show(result.rearmed ? '已清除该设备的安装确认，该强制发布将对其重新生效' : '该设备无安装确认记录', result.rearmed ? 'success' : 'info')
  } catch (error) {
    toast.show(problemText(error), 'error')
  }
}

onMounted(reload)
</script>

<template>
  <div class="page">
    <StateViews
      :status="viewStatus"
      :error-text="loadError"
      @retry="reload"
    >
      <section class="panel">
        <div class="panel-head">
          <span class="panel-title">已发布版本</span>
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
        <div class="panel-body flush">
          <div
            v-if="releases.length === 0"
            class="empty"
          >
            暂无发布记录
          </div>
          <div
            v-else
            class="release-table"
          >
            <table
              class="table"
            >
              <thead>
                <tr>
                  <th>版本名</th>
                  <th>版本号</th>
                  <th>标记</th>
                  <th>目标</th>
                  <th>摘要</th>
                  <th>发布时间</th>
                  <th class="col-actions">
                    操作
                  </th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="item in releases"
                  :key="item.version"
                >
                  <td class="mono">
                    {{ item.version }}
                  </td>
                  <td class="mono">
                    {{ item.version_code }}
                  </td>
                  <td>
                    <span
                      v-if="item.force"
                      class="badge badge-amber"
                    >强制</span>
                    <span
                      v-else
                      class="muted"
                    >{{ PLACEHOLDER }}</span>
                  </td>
                  <td :title="item.target.join('、')">
                    {{ item.target.join('、') }}
                  </td>
                  <td
                    class="mono"
                    :title="item.sha256"
                  >
                    {{ item.sha256.slice(0, 12) }}
                  </td>
                  <td class="mono">
                    {{ fmtFullDateTime(item.created_at) }}
                  </td>
                  <td class="col-actions">
                    <div class="btn-row">
                      <button
                        v-if="item.force"
                        type="button"
                        class="btn btn-ghost btn-sm"
                        @click="rearm(item)"
                      >
                        清除安装确认
                      </button>
                      <button
                        type="button"
                        class="btn btn-danger btn-sm"
                        @click="remove(item.version)"
                      >
                        下架
                      </button>
                    </div>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </section>

      <section class="panel">
        <div class="panel-head">
          <span class="panel-title">上传新版本</span>
        </div>
        <div class="panel-body">
          <form @submit.prevent="upload">
            <div class="grid-3">
              <div class="field">
                <label for="inVersion">版本名（形如 0.3.16）</label>
                <input
                  id="inVersion"
                  v-model="version"
                  type="text"
                >
              </div>
              <div class="field">
                <label for="inVersionCode">版本号（整数，必须递增）</label>
                <input
                  id="inVersionCode"
                  v-model="versionCode"
                  type="number"
                  min="1"
                >
              </div>
              <div class="field">
                <label for="apkFile">APK 文件</label>
                <input
                  id="apkFile"
                  ref="apkFile"
                  type="file"
                  accept=".apk"
                >
              </div>
            </div>
            <div class="field">
              <label for="inTarget">目标设备（留空表示全部设备，或填写设备 ID）</label>
              <input
                id="inTarget"
                v-model="target"
                type="text"
                placeholder="留空表示全部设备"
              >
            </div>
            <label class="check-line">
              <input
                v-model="force"
                type="checkbox"
              >
              <span>强制推送<span class="muted"> · 忽略版本号，仅用于调试</span></span>
            </label>
            <div class="btn-row">
              <button
                type="submit"
                class="btn"
                :disabled="uploading"
              >
                {{ uploading ? '正在上传…' : '发布' }}
              </button>
            </div>
          </form>
        </div>
      </section>
    </StateViews>
  </div>
</template>

<style scoped>
.release-table {
  overflow-x: auto;
}

/* 文件输入是复合控件：套用 32px 定高会把内部「选择文件」按钮压偏，恢复其自然高度 */
input[type='file'] {
  height: auto;
  padding: 4px;
  font-size: var(--fs-small);
}

.grid-3 {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(200px, 100%), 1fr));
  gap: var(--sp-3);
}

.check-line {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  margin-bottom: var(--sp-3);
}
</style>
