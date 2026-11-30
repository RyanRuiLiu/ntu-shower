<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { api } from '@/api'
import type { UiKey } from '@/api/types'
import { REBOOT_CONFIRM } from '@/shared/copy'
import { confirmModal } from '@/shared/modal'
import { outcomeText, problemText } from '@/shared/outcome'
import { useDevicesStore } from '@/stores/devices'
import { useToastStore } from '@/stores/toast'
import DeviceScreen from './DeviceScreen.vue'
import type { ScreenGesture } from './DeviceScreen.vue'
import NodeProps from './NodeProps.vue'
import NodeTree from './NodeTree.vue'
import { INPUT_CHANNEL_LABELS, isAsciiOnly, UI_KEY_GROUPS, UI_KEY_LABELS, UI_KEY_TITLES } from './keys'
import { boundsOf, parseTree, type NodeBounds, type UiNode } from './tree'

/**
 * 界面检视：查看设备当前界面并对它做原始注入。
 *
 * 画面与结构都不轮询——定时拉取会让设备持续编码、挤占采集通道。操作后按
 * 两个开关决定要不要重截画面/重读树：在飞时不重发，期间的刷新并成一次
 * 尾随重取；failed/rejected 未落到界面不重取，timeout 结果未知照旧重取。
 * 进入页面/切设备的首次装载不受开关约束。操作结果走全局通知，成功且结果
 * 已在画面/树里呈现的不再额外播报。
 */
const devices = useDevicesStore()
const toast = useToastStore()

const AUTO_CAPTURE_KEY = 'ntu-shower.inspector.auto-capture'
const AUTO_TREE_KEY = 'ntu-shower.inspector.auto-tree'
const INPUT_CHANNEL_KEY = 'ntu-shower.inspector.input-channel'

const imageUrl = ref<string | null>(null)
const deviceWidth = ref(0)
const deviceHeight = ref(0)
const nodes = ref<UiNode[]>([])
const selectedIndex = ref(-1)
const treeLoaded = ref(false)
const autoCapture = ref(localStorage.getItem(AUTO_CAPTURE_KEY) !== '0')
const autoTree = ref(localStorage.getItem(AUTO_TREE_KEY) !== '0')
const inputChannel = ref<'clipboard' | 'keys'>(
  localStorage.getItem(INPUT_CHANNEL_KEY) === 'keys' ? 'keys' : 'clipboard',
)
const inputText = ref('')
const capturing = ref(false)
const treeBusy = ref(false)
const keyBusy = ref(false)
const inputBusy = ref(false)
const rebootBusy = ref(false)

const hasCurrent = computed(() => Boolean(devices.deviceId))
const selectedNode = computed(() => (selectedIndex.value >= 0 ? nodes.value[selectedIndex.value] : null))
const highlight = computed<NodeBounds | null>(() => {
  const box = selectedNode.value ? boundsOf(selectedNode.value) : null
  return box && deviceWidth.value > 0 ? box : null
})

function persistToggle(key: string, value: boolean) {
  localStorage.setItem(key, value ? '1' : '0')
}

function persistChannel() {
  localStorage.setItem(INPUT_CHANNEL_KEY, inputChannel.value)
}

function reset() {
  imageUrl.value = null
  deviceWidth.value = 0
  deviceHeight.value = 0
  nodes.value = []
  selectedIndex.value = -1
  treeLoaded.value = false
  inputText.value = ''
}

// ── 采集 ──

async function capture() {
  const deviceId = devices.deviceId
  if (!deviceId || capturing.value) return
  capturing.value = true
  try {
    const result = await api.capture(deviceId)
    if (deviceId !== devices.deviceId) return
    const image = typeof result.data?.image_base64 === 'string' ? result.data.image_base64 : null
    if (result.status !== 'ok' || !image) {
      toast.show(outcomeText(result), 'error')
      return
    }
    imageUrl.value = `data:image/jpeg;base64,${image}`
    // 设备分辨率取自图片原始像素：坐标换算与覆盖层定位的基准
    const probe = new Image()
    probe.onload = () => {
      if (deviceId !== devices.deviceId) return
      deviceWidth.value = probe.naturalWidth
      deviceHeight.value = probe.naturalHeight
    }
    probe.onerror = () => toast.show('画面解码失败', 'error')
    probe.src = imageUrl.value
  } catch (error) {
    if (deviceId !== devices.deviceId) return
    toast.show(problemText(error), 'error')
  } finally {
    capturing.value = false
  }
}

async function refreshTree() {
  const deviceId = devices.deviceId
  if (!deviceId || treeBusy.value) return
  treeBusy.value = true
  try {
    const result = await api.dumpTree(deviceId)
    if (deviceId !== devices.deviceId) return
    const xml = typeof result.data?.xml === 'string' ? result.data.xml : null
    if (result.status !== 'ok' || !xml) {
      toast.show(outcomeText(result), 'error')
      return
    }
    nodes.value = parseTree(xml)
    // 默认选中根节点：属性面板从进入起就是满的，不出现"先选再看"的空档
    selectedIndex.value = nodes.value.length > 0 ? 0 : -1
    treeLoaded.value = true
  } catch (error) {
    if (deviceId !== devices.deviceId) return
    toast.show(problemText(error), 'error')
  } finally {
    treeBusy.value = false
  }
}

/** 画面与树一起刷新：只刷一边会看到不匹配的两份状态；单飞加尾随合并，连点只补一轮。
 *  跟随刷新受开关约束；进页装载走 force，不受开关约束。 */
let refreshInFlight = false
let refreshPending = false

async function refreshBoth(options?: { force?: boolean }) {
  const force = options?.force === true
  if (!force && !autoCapture.value && !autoTree.value) return
  if (refreshInFlight) {
    refreshPending = true
    return
  }
  refreshInFlight = true
  try {
    await Promise.all([
      (force || autoCapture.value) && capture(),
      (force || autoTree.value) && refreshTree(),
    ].filter(Boolean))
  } finally {
    refreshInFlight = false
    if (refreshPending) {
      refreshPending = false
      void refreshBoth(options)
    }
  }
}

// ── 注入 ──

/** 操作改变了界面才重取：failed/rejected 未落到界面，timeout 结果未知照旧重取。 */
async function act(result: { status: string }) {
  if (result.status === 'ok' || result.status === 'timeout') await refreshBoth()
}

async function onGesture(gesture: ScreenGesture) {
  const deviceId = devices.deviceId
  if (!deviceId) {
    toast.show('请先在顶栏选择设备', 'error')
    return
  }
  const body =
    gesture.kind === 'tap'
      ? { x: gesture.x, y: gesture.y }
      : gesture.kind === 'long'
        ? // 起点等于终点的滑动就是长按，设备端按有无终点分派，无需新协议
          { x: gesture.x, y: gesture.y, to_x: gesture.x, to_y: gesture.y, duration_ms: gesture.durationMs }
        : { x: gesture.x, y: gesture.y, to_x: gesture.toX, to_y: gesture.toY, duration_ms: gesture.durationMs }
  try {
    const result = await api.uiTouch(deviceId, body)
    if (deviceId !== devices.deviceId) return
    if (result.status !== 'ok') toast.show(outcomeText(result), 'error')
    await act(result)
  } catch (error) {
    if (deviceId !== devices.deviceId) return
    toast.show(problemText(error), 'error')
  }
}

async function sendKey(key: UiKey) {
  const deviceId = devices.deviceId
  if (!deviceId || keyBusy.value) return
  keyBusy.value = true
  try {
    const result = await api.uiKey(deviceId, key)
    if (deviceId !== devices.deviceId) return
    if (result.status !== 'ok') toast.show(outcomeText(result), 'error')
    await act(result)
  } catch (error) {
    if (deviceId !== devices.deviceId) return
    toast.show(problemText(error), 'error')
  } finally {
    keyBusy.value = false
  }
}

async function sendInput() {
  const deviceId = devices.deviceId
  const text = inputText.value.trim()
  if (!deviceId || inputBusy.value) return
  if (!text) {
    toast.show('请输入文本', 'error')
    return
  }
  if (inputChannel.value === 'keys' && !isAsciiOnly(text)) {
    toast.show('按键通道仅支持英文、数字与符号，中文请切换到粘贴通道', 'error')
    return
  }
  inputBusy.value = true
  try {
    const result = await api.uiInput(deviceId, text, inputChannel.value)
    if (deviceId !== devices.deviceId) return
    if (result.status !== 'ok') {
      toast.show(outcomeText(result), 'error')
      return
    }
    // 发送后清空输入框：一屏通常要连着输几次
    inputText.value = ''
    await act(result)
  } catch (error) {
    if (deviceId !== devices.deviceId) return
    toast.show(problemText(error), 'error')
  } finally {
    inputBusy.value = false
  }
}

async function doReboot() {
  if (!devices.deviceId || rebootBusy.value) return
  if (!(await confirmModal({ title: '重启设备', message: REBOOT_CONFIRM, danger: true, confirmText: '重启' }))) return
  rebootBusy.value = true
  try {
    const result = await api.reboot(devices.deviceId)
    toast.show(outcomeText(result), result.status === 'ok' ? 'success' : 'error')
    // 设备马上要重启，紧接着重取画面只会白等一轮超时
  } catch (error) {
    toast.show(problemText(error), 'error')
  } finally {
    rebootBusy.value = false
  }
}

// ── 选中与树动作 ──

function tapNode(index: number) {
  const box = boundsOf(nodes.value[index])
  if (!box) {
    toast.show('选中的节点没有可用坐标', 'error')
    return
  }
  selectedIndex.value = index
  void onGesture({ kind: 'tap', x: box.cx, y: box.cy })
}

function longTapNode(index: number) {
  const box = boundsOf(nodes.value[index])
  if (!box) {
    toast.show('选中的节点没有可用坐标', 'error')
    return
  }
  selectedIndex.value = index
  // 长按时长取 1s：菜单发起的手势没有"按住"过程，取设备端常规长按时长
  void onGesture({ kind: 'long', x: box.cx, y: box.cy, durationMs: 1000 })
}

// ── 设备联动 ──

watch(
  () => devices.deviceId,
  () => {
    reset()
    // 进入页面或切设备先装载一次：开本页的意图就是看当前界面，不受开关约束
    void refreshBoth({ force: true })
  },
  { immediate: true },
)
</script>

<template>
  <div class="page inspector">
    <div class="inspector-stage">
      <div class="screen-side">
        <div class="inspector-tools">
          <button
            type="button"
            class="btn btn-sm"
            :disabled="!hasCurrent || capturing"
            @click="capture"
          >
            {{ capturing ? '正在截图…' : '截图' }}
          </button>
          <button
            type="button"
            class="btn btn-ghost btn-sm"
            :disabled="!hasCurrent || treeBusy"
            @click="refreshTree"
          >
            {{ treeBusy ? '正在读取…' : '界面树' }}
          </button>
          <span
            class="tools-sep"
            aria-hidden="true"
          />
          <template
            v-for="(group, gi) in UI_KEY_GROUPS"
            :key="group.title"
          >
            <span
              v-if="gi > 0"
              class="tools-sep"
              aria-hidden="true"
            />
            <button
              v-for="key in group.keys"
              :key="key"
              type="button"
              class="btn btn-ghost btn-sm"
              :class="{ 'btn-key': key.startsWith('dpad_') }"
              :disabled="!hasCurrent || keyBusy"
              :title="UI_KEY_TITLES[key]"
              :aria-label="UI_KEY_TITLES[key]"
              @click="sendKey(key)"
            >
              {{ UI_KEY_LABELS[key] }}
            </button>
          </template>
          <div class="tools-right">
            <button
              type="button"
              class="btn btn-danger btn-sm"
              :disabled="!hasCurrent || rebootBusy"
              @click="doReboot"
            >
              {{ rebootBusy ? '正在重启…' : '重启设备' }}
            </button>
          </div>
        </div>

        <section class="screen-panel">
          <DeviceScreen
            :image-url="imageUrl"
            :device-width="deviceWidth"
            :device-height="deviceHeight"
            :highlight="highlight"
            :capturing="capturing"
            @gesture="onGesture"
          />
        </section>
      </div>

      <section class="tree-panel">
        <div class="panel-head">
          <span class="panel-title">界面树</span>
          <span
            v-if="deviceWidth > 0"
            class="panel-note mono"
          >{{ deviceWidth }} × {{ deviceHeight }}</span>
          <div class="panel-tools">
            <label
              class="tools-toggle"
              title="操作后自动重截画面"
            >
              <input
                v-model="autoCapture"
                type="checkbox"
                @change="persistToggle(AUTO_CAPTURE_KEY, autoCapture)"
              >
              自动截图
            </label>
            <label
              class="tools-toggle"
              title="操作后自动重读界面结构"
            >
              <input
                v-model="autoTree"
                type="checkbox"
                @change="persistToggle(AUTO_TREE_KEY, autoTree)"
              >
              自动界面树
            </label>
          </div>
        </div>
        <div class="tree-panel-body">
          <NodeTree
            :nodes="nodes"
            :selected-index="selectedIndex"
            :loaded="treeLoaded"
            @select="selectedIndex = $event"
            @tap-node="tapNode"
            @long-tap-node="longTapNode"
          />
          <NodeProps
            :node="selectedNode"
            @tap-selected="tapNode(selectedIndex)"
          />
          <div class="input-bar">
            <div
              class="channel-group"
              role="group"
              aria-label="注入通道"
            >
              <button
                v-for="(meta, channel) in INPUT_CHANNEL_LABELS"
                :key="channel"
                type="button"
                class="btn btn-ghost btn-sm"
                :class="{ 'is-active': inputChannel === channel }"
                :title="meta.title"
                @click="inputChannel = channel; persistChannel()"
              >
                {{ meta.label }}
              </button>
            </div>
            <input
              v-model="inputText"
              type="text"
              placeholder="输入文本后按回车发送"
              aria-label="输入文本"
              :disabled="!hasCurrent"
              @keydown.enter.prevent="sendInput"
            >
            <button
              type="button"
              class="btn btn-sm"
              :disabled="!hasCurrent || inputBusy"
              @click="sendInput"
            >
              {{ inputBusy ? '正在发送…' : '发送' }}
            </button>
          </div>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
/* 工具型布局：恰好占满顶栏之下的剩余高度——页面不滚动、底部不留空，
   截图在画布内按 contain 贴合，比例差带来的留白属于画布本身 */
.inspector {
  flex: 1 1 0;
  min-height: 0;
  gap: 0;
  overflow: hidden;
}

.inspector-stage {
  display: flex;
  flex: 1;
  min-height: 0;
  overflow: hidden;
}

/* 左列：工具条 + 画面画布；工具条只属于这一列，不做通栏色带 */
.screen-side {
  display: flex;
  flex-direction: column;
  flex: 1;
  min-width: 0;
  min-height: 0;
}

.inspector-tools {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  flex-shrink: 0;
  gap: var(--sp-1);
  padding: 5px 8px;
  border-bottom: 1px solid var(--border);
}

.tools-sep {
  width: 1px;
  height: var(--control-h-sm);
  margin: 0 2px;
  background: var(--border);
}

.tools-right {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--sp-2);
  margin-left: auto;
}

.tools-size {
  color: var(--muted);
  font-size: var(--fs-small);
}

.tools-toggle {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  color: var(--dim);
  font-size: var(--fs-small);
  cursor: pointer;
  white-space: nowrap;
}

.tools-toggle input {
  width: 14px;
  height: 14px;
  padding: 0;
  accent-color: var(--accent);
}

/* 方向键钮是图形符号：收紧内边距，整条工具条才排得进单行 */
.inspector-tools .btn-key {
  padding: 0 8px;
  min-width: 28px;
}

/* 左画面：无边框画布，截图按设备宽高比在画布里取最大可容纳尺寸 */
.screen-panel {
  position: relative;
  display: flex;
  flex: 1;
  min-width: 0;
  min-height: 0;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  background: var(--bg);
  /* 尺寸容器：画面框用容器查询单位在画布里取最大可容纳尺寸 */
  container-type: size;
}

/* 右树：与画布同高，只用一条左边框与画面分隔 */
.tree-panel {
  display: flex;
  flex-direction: column;
  flex-shrink: 0;
  width: 400px;
  min-width: 320px;
  overflow: hidden;
  border-left: 1px solid var(--border);
  background: var(--surface);
}

.tree-panel-body {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  padding: var(--sp-2) var(--sp-3) var(--sp-3);
}

.input-bar {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  margin-top: var(--sp-2);
}

.channel-group {
  display: flex;
  flex: none;
}

.channel-group .btn {
  border-radius: 0;
}

.channel-group .btn:first-child {
  border-radius: var(--radius-sm) 0 0 var(--radius-sm);
}

.channel-group .btn:last-child {
  border-radius: 0 var(--radius-sm) var(--radius-sm) 0;
}

.channel-group .btn.is-active {
  background: var(--accent-bg-strong);
  color: var(--accent);
  border-color: var(--accent);
}

.input-bar input {
  flex: 1;
  min-width: 0;
}

/* 窄于两栏布局能容纳单行工具条的宽度时上下堆叠；页面回到文档滚动，
   画布与树各给一块固定高度 */
@media (max-width: 1200px) {
  /* 退回普通文档流：页面随内容自然滚动（堆叠内容高于视口） */
  .inspector {
    flex: none;
    overflow: visible;
  }

  .inspector-stage {
    flex: none;
    flex-direction: column;
    overflow: visible;
  }

  .screen-side {
    flex: none;
  }

  .screen-panel {
    flex: none;
    height: min(64vh, 560px);
  }

  .tree-panel {
    width: auto;
    min-width: 0;
    flex: none;
    border-left: none;
    border-top: 1px solid var(--border);
  }

  .tree-panel :deep(.tree-content) {
    flex: none;
    height: 320px;
  }
}
</style>
