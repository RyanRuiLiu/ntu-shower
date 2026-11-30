<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { api } from '@/api'

import type { ConfigSpecView, ConfigValue } from '@/api/types'
import { NEED_DEVICE } from '@/shared/copy'
import { confirmModal } from '@/stores/modal'
import { problemText } from '@/shared/outcome'
import StateViews from '@/components/StateViews.vue'
import { useDevicesStore } from '@/stores/devices'
import { useToastStore } from '@/stores/toast'
import ConfigControl from '../components/ConfigControl.vue'

/**
 * 配置：全局为主、设备覆盖为辅的设置继承模式。
 *
 * 整页控件由服务端登记表（GET /config/spec）生成，键名/类型/范围/分组不在
 * 前端另抄一份。分区是大区页签；能按设备区分的分区额外出现编辑目标页签
 * （全部设备=全局默认 / 单台设备=覆盖），设备视图下每个键带 继承/覆盖 徽标。
 *
 * 载荷始终包含全部键：服务端是覆盖式写入，只提交一半会把另一半的覆盖当成已删除——
 * 因此值模型一次性装下登记表全部键，非当前分区只是不显示，不是不存在。
 */
const devices = useDevicesStore()
const toast = useToastStore()

const specs = ref<ConfigSpecView[]>([])
const sections = ref<{ key: string; title: string }[]>([])
const groupTitles = ref<Map<string, string>>(new Map())
const sectionOfGroup = ref<Map<string, string>>(new Map())
const values = ref<Record<string, ConfigValue>>({})
const overriddenKeys = ref<Set<string>>(new Set())
const section = ref('')
const target = ref<'global' | 'device'>('global')
const revision = ref(0)
const overridesCount = ref(0)
const loading = ref(true)
const loadError = ref('')
const saving = ref(false)
/** 配置值本身是否已成功装载：未装载时禁止保存，避免空值覆盖。 */
const valuesReady = ref(false)
const valuesLoading = ref(false)
const valuesError = ref('')
/** 读取请求序号：切换分区、目标或设备后，旧响应不得写回。 */
let valuesRequest = 0
/** text_map 解析未通过的键：存在时保存被拦下。 */
const invalidKeys = ref(new Set<string>())

const hasCurrent = computed(() => Boolean(devices.deviceId))
const deviceId = computed(() => devices.deviceId)

const sectionIsPerDevice = computed(() =>
  specs.value.some((spec) => sectionOfGroup.value.get(spec.group) === section.value && spec.scope === 'device'),
)

const cardGroups = computed(() => {
  const keys = [...sectionOfGroup.value.entries()].filter(([, sec]) => sec === section.value).map(([key]) => key)
  return keys
    .map((key) => ({
      key,
      title: groupTitles.value.get(key) ?? key,
      specs: specs.value.filter((spec) => spec.group === key),
    }))
    .filter((group) => group.specs.length > 0)
})

const note = computed(() => {
  if (target.value === 'device' && sectionIsPerDevice.value) {
    if (!hasCurrent.value) return ''
    return overridesCount.value > 0
      ? `${deviceId.value} · ${overridesCount.value} 项单独设置，其余跟随全局`
      : `${deviceId.value} · 全部跟随全局`
  }
  return sectionIsPerDevice.value
    ? `已保存 ${revision.value} 次 · 作用于所有设备`
    : `已保存 ${revision.value} 次 · 在服务端运行，不下发设备`
})

const saveLabel = computed(() => {
  if (target.value === 'device' && sectionIsPerDevice.value) return '保存至当前设备'
  return sectionIsPerDevice.value ? '保存并推送全部' : '保存'
})

function seedValues(config: Record<string, ConfigValue>) {
  const next: Record<string, ConfigValue> = {}
  for (const spec of specs.value) {
    const value = config[spec.key]
    next[spec.key] = value === undefined ? spec.default : value
  }
  values.value = next
}

async function loadCatalog() {
  loading.value = true
  loadError.value = ''
  valuesReady.value = false
  try {
    const catalog = await api.configSpec()
    sections.value = catalog.sections
    groupTitles.value = new Map(catalog.groups.map((group) => [group.key, group.title]))
    sectionOfGroup.value = new Map(catalog.groups.map((group) => [group.key, group.section]))
    specs.value = catalog.specs
    section.value = catalog.sections[0]?.key ?? ''
    await reloadValues()
  } catch (error) {
    loadError.value = problemText(error)
  } finally {
    loading.value = false
  }
}

async function reloadValues() {
  // 换分区/换目标/重载都是新的编辑起点：上一视图的格式错误不跨视图拦截保存
  const request = ++valuesRequest
  invalidKeys.value = new Set()
  valuesReady.value = false
  valuesLoading.value = true
  valuesError.value = ''
  try {
    if (sectionIsPerDevice.value && target.value === 'device') {
      if (!hasCurrent.value) {
        values.value = {}
        overriddenKeys.value = new Set()
        overridesCount.value = 0
        valuesReady.value = true
        return
      }
      const view = await api.deviceConfig(deviceId.value)
      if (request !== valuesRequest) return
      overriddenKeys.value = new Set(Object.keys(view.overrides ?? {}))
      overridesCount.value = overriddenKeys.value.size
      seedValues(view.config)
      valuesReady.value = true
      return
    }
    const view = await api.globalConfig()
    if (request !== valuesRequest) return
    overriddenKeys.value = new Set()
    overridesCount.value = 0
    revision.value = view.revision
    seedValues(view.config)
    valuesReady.value = true
  } catch (error) {
    if (request !== valuesRequest) return
    values.value = {}
    overriddenKeys.value = new Set()
    overridesCount.value = 0
    valuesError.value = problemText(error)
  } finally {
    if (request === valuesRequest) valuesLoading.value = false
  }
}

function setSection(next: string) {
  if (section.value === next) return
  section.value = next
  // 切到不按设备区分的分区时把编辑目标收回全局
  if (!specs.value.some((spec) => sectionOfGroup.value.get(spec.group) === next && spec.scope === 'device')) {
    target.value = 'global'
  }
  void reloadValues()
}

function setTarget(next: 'global' | 'device') {
  if (target.value === next) return
  target.value = next
  void reloadValues()
}

function resetOne(spec: ConfigSpecView) {
  values.value = { ...values.value, [spec.key]: spec.default }
  toast.show(`已将「${spec.title}」恢复为默认值（尚未保存）`)
}

function resetGroup(groupKey: string) {
  const next = { ...values.value }
  for (const spec of specs.value.filter((item) => item.group === groupKey)) {
    next[spec.key] = spec.default
  }
  values.value = next
  toast.show('已将该模块恢复为默认值（尚未保存）')
}

async function resetAll() {
  if (
    !(await confirmModal({
      title: '全部恢复默认',
      message: '将表单中的全部配置项恢复为默认值？（仍需点击「保存」方可生效）',
    }))
  ) {
    return
  }
  const next: Record<string, ConfigValue> = {}
  for (const spec of specs.value) next[spec.key] = spec.default
  values.value = next
  toast.show('已将全部配置项恢复为默认值（尚未保存）')
}

async function save() {
  if (saving.value || valuesLoading.value) return
  if (!valuesReady.value) {
    toast.show('失败 · 配置尚未成功加载，请先重试', 'error')
    return
  }
  if (invalidKeys.value.size > 0) {
    toast.show('存在格式错误的配置项，请先修正', 'error')
    return
  }
  saving.value = true
  try {
    if (sectionIsPerDevice.value && target.value === 'device') {
      if (!hasCurrent.value) {
        toast.show(NEED_DEVICE, 'error')
        return
      }
      const result = await api.saveDeviceConfig(deviceId.value, values.value)
      toast.show(result.applied ? '已保存，设备已生效' : `已保存，${result.reason || '设备暂未生效'}`, 'success')
    } else {
      const result = await api.saveGlobalConfig(values.value)
      const notified = result.notified ?? []
      const applied = notified.filter((item) => item.applied).length
      // 服务端在设备侧没有变化时不推送，通知文案照实区分
      toast.show(
        notified.length === 0
          ? '已保存 · 设备侧没有变化，未推送'
          : `已保存并推送：${notified.length} 台设备已接收，${applied} 台已生效`,
        'success',
      )
    }
    await reloadValues()
  } catch (error) {
    toast.show(problemText(error), 'error')
  } finally {
    saving.value = false
  }
}

watch(
  () => devices.deviceId,
  () => {
    // 设备覆盖视图跟随顶栏选择
    if (sectionIsPerDevice.value && target.value === 'device') void reloadValues()
  },
)

/** 数值清空 = 控件发 undefined，这里不更新——载荷里保持现值。 */
function setConfigValue(key: string, value: ConfigValue | undefined) {
  if (value === undefined) return
  values.value = { ...values.value, [key]: value }
}

loadCatalog()
</script>

<template>
  <div class="page">
    <StateViews
      :status="loading ? 'loading' : loadError ? 'error' : 'ready'"
      :error-text="loadError"
      @retry="loadCatalog"
    >
      <section class="panel">
        <div class="panel-head">
          <div
            class="cfg-tabs"
            role="group"
            aria-label="配置分区"
          >
            <button
              v-for="item in sections"
              :key="item.key"
              type="button"
              class="tab"
              :class="{ 'is-active': section === item.key }"
              :aria-pressed="section === item.key"
              @click="setSection(item.key)"
            >
              {{ item.title }}
            </button>
          </div>
          <div
            v-if="sectionIsPerDevice"
            class="cfg-tabs"
            role="group"
            aria-label="编辑目标"
          >
            <button
              type="button"
              class="tab"
              :class="{ 'is-active': target === 'global' }"
              :aria-pressed="target === 'global'"
              @click="setTarget('global')"
            >
              全部设备（全局默认）
            </button>
            <button
              type="button"
              class="tab"
              :class="{ 'is-active': target === 'device' }"
              :aria-pressed="target === 'device'"
              @click="setTarget('device')"
            >
              单台设备（覆盖）
            </button>
          </div>
          <span class="panel-note">{{ note }}</span>
          <div class="panel-tools">
            <button
              type="button"
              class="btn btn-ghost btn-sm"
              @click="resetAll"
            >
              全部恢复默认
            </button>
            <button
              type="button"
              class="btn btn-sm"
              :disabled="saving || valuesLoading || !valuesReady || (target === 'device' && sectionIsPerDevice && !hasCurrent)"
              @click="save"
            >
              {{ saving ? '正在保存…' : saveLabel }}
            </button>
          </div>
        </div>
        <div class="panel-body">
          <div
            v-if="valuesError"
            class="empty"
            role="alert"
          >
            <span>{{ valuesError }}</span>
            <button
              type="button"
              class="btn btn-ghost btn-sm"
              @click="reloadValues"
            >
              重试
            </button>
          </div>
          <div
            v-else-if="valuesLoading"
            class="empty"
          >
            正在加载配置…
          </div>
          <div
            v-else-if="sectionIsPerDevice && target === 'device' && !hasCurrent"
            class="empty"
          >
            {{ NEED_DEVICE }}
          </div>
          <template v-else>
            <div
              v-for="item in sections"
              v-show="item.key === section"
              :key="item.key"
              class="cfg-grid"
            >
              <section
                v-for="group in cardGroups"
                :key="group.key"
                class="cfg-card"
              >
                <div class="cfg-card-title">
                  {{ group.title }}
                  <button
                    type="button"
                    class="btn btn-ghost btn-sm"
                    title="将该模块的全部配置项恢复为默认值"
                    @click="resetGroup(group.key)"
                  >
                    恢复默认
                  </button>
                </div>
                <ConfigControl
                  v-for="spec in group.specs"
                  :key="spec.key"
                  :spec="spec"
                  :value="values[spec.key]"
                  :show-badge="target === 'device'"
                  :overridden="overriddenKeys.has(spec.key)"
                  @update="setConfigValue(spec.key, $event)"
                  @error="
                    (hasError) => {
                      const next = new Set(invalidKeys)
                      if (hasError) next.add(spec.key)
                      else next.delete(spec.key)
                      invalidKeys = next
                    }
                  "
                  @reset="resetOne(spec)"
                />
              </section>
            </div>
          </template>
        </div>
      </section>
    </StateViews>
  </div>
</template>

<style scoped>
.cfg-tabs {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--sp-1);
}

.cfg-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(300px, 100%), 1fr));
  gap: var(--sp-3);
}

.cfg-card {
  border: 1px solid var(--border);
  border-radius: var(--radius);
  background: var(--bg);
  padding: var(--sp-3);
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
}

.cfg-card-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-2);
  font-weight: 600;
}
</style>
