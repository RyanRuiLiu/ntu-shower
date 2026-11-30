<script setup lang="ts">
import { computed, ref, useTemplateRef } from 'vue'
import type { VoiceAssetView, VoiceSpecView, VoiceStatusView } from '@/api/types'
import { confirmModal } from '@/stores/modal'
import { promptModal } from '@/stores/modal'
import { problemText } from '@/shared/outcome'
import { useToastStore } from '@/stores/toast'
import { api } from '@/api'
import { fmtMs, fmtSize } from '../format'

/**
 * 音频素材库：素材状态（ffmpeg/数字/单位）、素材表（试听/改名/删除）与上传。
 * 数字与单位素材各 0–9 / 词表一段，互斥绑定；被引用的素材不能删除（服务端管）。
 */
const props = defineProps<{
  assets: VoiceAssetView[]
  status: VoiceStatusView | null
  spec: VoiceSpecView | null
}>()

const emit = defineEmits<{ reload: [] }>()

const toast = useToastStore()

const name = ref('')
const fileInput = useTemplateRef<HTMLInputElement>('file')
const digitValue = ref('')
const unitValue = ref('')
const uploading = ref(false)

const usedDigits = computed(() => new Set(props.assets.filter((item) => item.digit !== null).map((item) => item.digit)))
const usedUnits = computed(() => new Set(props.assets.filter((item) => item.unit).map((item) => item.unit)))

function onFilePicked() {
  const file = fileInput.value?.files?.[0]
  if (file && !name.value.trim()) name.value = file.name.replace(/\.[^.]+$/, '')
}

function onDigitPicked(event: Event) {
  digitValue.value = (event.target as HTMLSelectElement).value
  if (digitValue.value) unitValue.value = ''
}

function onUnitPicked(event: Event) {
  unitValue.value = (event.target as HTMLSelectElement).value
  if (unitValue.value) digitValue.value = ''
}

async function upload() {
  const file = fileInput.value?.files?.[0]
  if (!name.value.trim()) {
    toast.show('失败 · 请填写素材名称', 'error')
    return
  }
  if (!file) {
    toast.show('失败 · 请选择音频文件', 'error')
    return
  }
  const form = new FormData()
  form.append('name', name.value.trim())
  form.append('file', file)
  form.append('digit', digitValue.value)
  form.append('unit', unitValue.value)
  uploading.value = true
  try {
    await api.uploadVoiceAsset(form)
    name.value = ''
    if (fileInput.value) fileInput.value.value = ''
    digitValue.value = ''
    unitValue.value = ''
    toast.show('素材已入库；创建规则后在线设备会预下载', 'success')
    emit('reload')
  } catch (error) {
    toast.show(problemText(error), 'error')
  } finally {
    uploading.value = false
  }
}

function audition(asset: VoiceAssetView) {
  const clip = new Audio(asset.url)
  clip.play().catch(() => toast.show('失败 · 音频无法播放', 'error'))
}

async function rename(asset: VoiceAssetView) {
  const picked = await promptModal({
    title: '改名素材',
    message: `素材「${asset.name}」的新名称`,
    input: { initial: asset.name, placeholder: '素材名称' },
    confirmText: '改名',
  })
  if (picked === null) return
  const trimmed = picked.trim()
  if (!trimmed || trimmed === asset.name) return
  try {
    await api.renameVoiceAsset(asset.asset_id, trimmed)
    toast.show('已改名', 'success')
    emit('reload')
  } catch (error) {
    toast.show(problemText(error), 'error')
  }
}

async function remove(asset: VoiceAssetView) {
  if (!(await confirmModal({ title: '删除素材', message: `删除素材「${asset.name}」？`, danger: true, confirmText: '删除' }))) return
  try {
    await api.deleteVoiceAsset(asset.asset_id)
    toast.show('已删除', 'success')
    emit('reload')
  } catch (error) {
    toast.show(problemText(error), 'error')
  }
}
</script>

<template>
  <div class="panel">
    <div class="panel-head">
      <span class="panel-title">音频素材</span>
      <span
        v-if="assets.length > 0"
        class="panel-note"
      >共 {{ assets.length }} 个</span>
      <template v-if="status">
        <span
          class="badge"
          :class="status.digits.length === 10 ? 'badge-green' : 'badge-amber'"
        >{{ status.digits.length === 10 ? '数字素材齐全' : `数字素材缺 ${10 - status.digits.length} 个` }}</span>
        <span
          class="badge"
          :class="status.units.length === 4 ? 'badge-green' : 'badge-amber'"
        >{{ status.units.length === 4 ? '单位素材齐全' : `单位素材缺 ${4 - status.units.length} 个` }}</span>
      </template>
      <div class="panel-tools">
        <button
          type="button"
          class="btn btn-ghost btn-sm"
          @click="emit('reload')"
        >
          刷新
        </button>
      </div>
    </div>
    <div class="panel-body asset-body">
      <div class="asset-table">
        <div
          v-if="assets.length === 0"
          class="empty"
        >
          还没有素材；先上传一段固定音频
        </div>
        <table
          v-else
          class="table"
        >
          <thead>
            <tr>
              <th>名称</th>
              <th>数字 / 单位</th>
              <th>时长</th>
              <th>大小</th>
              <th class="col-actions">
                操作
              </th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="asset in assets"
              :key="asset.asset_id"
            >
              <td>{{ asset.name }}</td>
              <td>
                <span
                  v-if="asset.digit !== null"
                  class="badge badge-blue"
                >数字 {{ asset.digit }}</span>
                <span
                  v-else-if="asset.unit"
                  class="badge badge-purple"
                >单位 {{ asset.unit }}</span>
                <span
                  v-else
                  class="muted"
                >—</span>
              </td>
              <td class="mono">
                {{ fmtMs(asset.duration_ms) }}
              </td>
              <td class="mono">
                {{ fmtSize(asset.size_bytes) }}
              </td>
              <td class="col-actions">
                <div class="btn-row">
                  <button
                    type="button"
                    class="btn btn-ghost btn-sm"
                    @click="audition(asset)"
                  >
                    试听
                  </button>
                  <button
                    type="button"
                    class="btn btn-ghost btn-sm"
                    @click="rename(asset)"
                  >
                    改名
                  </button>
                  <button
                    type="button"
                    class="btn btn-danger btn-sm"
                    @click="remove(asset)"
                  >
                    删除
                  </button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <div class="upload-form">
        <div class="field">
          <label for="voiceAssetName">上传固定音频（MP3/WAV/OGG/M4A 等，服务端统一转 MP3）</label>
          <input
            id="voiceAssetName"
            v-model="name"
            type="text"
            maxlength="40"
            placeholder="素材名称，例如：请使用"
          >
          <div class="btn-row">
            <input
              ref="file"
              type="file"
              accept="audio/*"
              aria-label="音频文件"
              @change="onFilePicked"
            >
            <select
              aria-label="数字素材"
              :value="digitValue"
              @change="onDigitPicked"
            >
              <option value="">
                不作为数字
              </option>
              <option
                v-for="digit in 10"
                :key="digit"
                :value="String(digit - 1)"
                :disabled="usedDigits.has(digit - 1)"
              >
                {{ digit - 1 }}{{ usedDigits.has(digit - 1) ? '（已有）' : '' }}
              </option>
            </select>
            <select
              aria-label="单位素材"
              :value="unitValue"
              @change="onUnitPicked"
            >
              <option value="">
                不作为单位
              </option>
              <option
                v-for="unit in spec?.units ?? []"
                :key="unit"
                :value="unit"
                :disabled="usedUnits.has(unit)"
              >
                {{ unit }}{{ usedUnits.has(unit) ? '（已有）' : '' }}
              </option>
            </select>
            <button
              type="button"
              class="btn btn-sm"
              :disabled="uploading"
              @click="upload"
            >
              {{ uploading ? '正在上传…' : '上传' }}
            </button>
          </div>
          <div class="hint">
            数字素材用于规则里的「喷头号/学号」；0–9 各一段。上传后可改名，被规则引用时不能删除。
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* 左列表右上传：表体并排，各自内滚，面板高度不叠加 */
.asset-body {
  display: flex;
  gap: var(--sp-4);
  align-items: flex-start;
}

.asset-table {
  flex: 1 1 auto;
  min-width: 0;
  max-height: 380px;
  overflow: auto;
}

.asset-table table {
  min-width: 760px;
  table-layout: fixed;
}

.asset-table th:nth-child(2),
.asset-table td:nth-child(2) {
  width: 110px;
}

.asset-table th:nth-child(3),
.asset-table td:nth-child(3) {
  width: 90px;
}

.asset-table th:nth-child(4),
.asset-table td:nth-child(4) {
  width: 80px;
}

.asset-table th:nth-child(5),
.asset-table td:nth-child(5) {
  width: 240px;
}

.upload-form {
  flex: 0 0 340px;
  max-width: 340px;
}

@media (max-width: 760px) {
  .asset-body {
    flex-direction: column;
  }

  .upload-form {
    flex: none;
    max-width: none;
    width: 100%;
  }
}

.upload-form .btn-row {
  flex-wrap: wrap;
}

.upload-form input[type='file'] {
  padding: 4px;
  height: auto;
  font-size: var(--fs-small);
}
</style>
