<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { api } from '@/api'
import type {
  VoiceAssetView,
  VoiceDeliveryView,
  VoiceEventView,
  VoiceRuleView,
  VoiceSpecView,
  VoiceStatusView,
} from '@/api/types'
import { deviceLabel } from '@/composables/useDeviceCells'
import { problemText } from '@/shared/outcome'
import StateViews from '@/components/StateViews.vue'
import EmptyState from '@/components/EmptyState.vue'
import { useDevicesStore } from '@/stores/devices'
import { useSessionStore } from '@/stores/session'
import { useToastStore } from '@/stores/toast'
import AssetPanel from '../components/AssetPanel.vue'
import DeliveryPanel from '../components/DeliveryPanel.vue'
import RuleEditor from '../components/RuleEditor.vue'
import RuleListPanel from '../components/RuleListPanel.vue'
import { playResolved } from '../utils/preview'

/**
 * 语音播报：固定音频素材库 + 自定义分段规则。
 *
 * 规则是一串「音频片段 / 喷头号或学号数字 / 停顿」；服务端沿用
 * 「设备 × 学号 × 事件，具体压过通配」匹配，按事件值把分段解析成播放清单。
 * 规则保存后在线设备会预下载用到的素材。数据五路并行装载，失败走错误重试。
 */
const devices = useDevicesStore()
const toast = useToastStore()
const session = useSessionStore()

const spec = ref<VoiceSpecView | null>(null)
const events = ref<VoiceEventView[]>([])
const status = ref<VoiceStatusView | null>(null)
const assets = ref<VoiceAssetView[]>([])
const rules = ref<VoiceRuleView[]>([])
const deliveries = ref<VoiceDeliveryView[]>([])
const loading = ref(true)
const loadError = ref('')
const editingRule = ref<VoiceRuleView | null>(null)
const filterDevice = ref('')

async function reload() {
  if (!session.active) return
  try {
    const [specResult, statusResult, assetList, ruleList, deliveryList] = await Promise.all([
      api.voiceSpec(),
      api.voiceStatus(),
      api.voiceAssets(),
      api.voiceRules(),
      api.voiceDeliveries(),
    ])
    spec.value = specResult
    events.value = specResult.events ?? []
    status.value = statusResult
    assets.value = assetList
    rules.value = ruleList
    deliveries.value = deliveryList
    // 正在编辑的规则被删除后退出编辑态
    const editing = editingRule.value
    if (editing && !rules.value.some((item) => item.id === editing.id)) {
      editingRule.value = null
    }
  } catch (error) {
    loadError.value = problemText(error)
  }
}

async function initialLoad() {
  loading.value = true
  loadError.value = ''
  await reload()
  loading.value = false
}

onMounted(initialLoad)

function onEdit(rule: VoiceRuleView) {
  editingRule.value = rule
}

function onSaved() {
  editingRule.value = null
  void reload()
}

function onCancel() {
  editingRule.value = null
}

/** 清单行预览：按该规则的分段与事件解析播放，学号取示例或第一条。 */
async function previewRule(rule: VoiceRuleView) {
  if (rule.segments.length === 0) return
  try {
    const result = await api.previewVoiceRule({
      segments: rule.segments,
      event: rule.events[0],
      cert_no: rule.certs.includes('*') ? (spec.value?.sample_cert_no ?? '') : (rule.certs[0] ?? ''),
      door_no: 1,
    })
    await playResolved(result.segments)
  } catch (error) {
    toast.show(problemText(error), 'error')
  }
}
</script>

<template>
  <div class="page">
    <StateViews
      :status="session.active ? (loading ? 'loading' : loadError ? 'error' : 'ready') : 'ready'"
      :error-text="loadError"
      @retry="initialLoad"
    >
      <template v-if="!session.active">
        <section class="panel">
          <EmptyState text="语音素材与规则需要登录，请在顶栏登录" />
        </section>
      </template>
      <template v-else>
        <div class="voice-top">
          <AssetPanel
            :assets="assets"
            :status="status"
            :spec="spec"
            @reload="reload"
          />
        </div>

        <div class="voice-main">
          <section class="panel">
            <div class="panel-head">
              <span class="panel-title">语音规则</span>
              <span
                v-if="rules.length > 0"
                class="panel-note"
              >共 {{ rules.length }} 条</span>
              <div class="panel-tools">
                <select
                  v-model="filterDevice"
                  aria-label="按设备筛选语音规则"
                >
                  <option value="">
                    全部规则
                  </option>
                  <option value="*">
                    仅全部设备（通配）
                  </option>
                  <option
                    v-for="device in devices.devices"
                    :key="device.device_id"
                    :value="device.device_id"
                  >
                    {{ deviceLabel(device) }}
                  </option>
                </select>
              </div>
            </div>
            <RuleListPanel
              :rules="rules"
              :events="events"
              :editing-id="editingRule?.id ?? null"
              :filter="filterDevice"
              @edit="onEdit"
              @preview="previewRule"
              @changed="reload"
            />
          </section>

          <section class="panel">
            <div class="panel-head">
              <span class="panel-title">{{ editingRule ? '编辑语音规则' : '新增语音规则' }}</span>
            </div>
            <RuleEditor
              :spec="spec"
              :events="events"
              :assets="assets"
              :devices="devices.devices"
              :editing-rule="editingRule"
              @saved="onSaved"
              @cancel="onCancel"
            />
          </section>
        </div>

        <section class="panel">
          <div class="panel-head">
            <span class="panel-title">最近推送</span>
            <span
              v-if="deliveries.length > 0"
              class="panel-note"
            >最近 {{ deliveries.length }} 条</span>
          </div>
          <DeliveryPanel
            :deliveries="deliveries"
            :events="events"
          />
        </section>
      </template>
    </StateViews>
  </div>
</template>

<style scoped>
.voice-top {
  /* 区块间距全站统一走 .page 的 gap，这里不再另加 margin */
}

/* 列表与表单并排：空间不足时列表折到全宽（表格列多，压不得） */
.voice-main {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-4);
  align-items: stretch;
}

.voice-main > .panel {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.voice-main > .panel:first-child {
  flex: 2 1 840px;
}

.voice-main > .panel:last-child {
  flex: 1 1 420px;
  max-width: 560px;
}

/* 两个面板换行后，规则列表限高内滚，编辑器不被长列表推到末尾 */
@media (max-width: 1300px) {
  .voice-main > .panel:first-child {
    max-height: 55vh;
  }
}
</style>
