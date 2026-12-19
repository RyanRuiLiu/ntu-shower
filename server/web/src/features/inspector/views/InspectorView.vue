<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import EmptyState from '@/components/EmptyState.vue'
import { useDevicesStore } from '@/stores/devices'
import { useSessionStore } from '@/stores/session'
import { useToastStore } from '@/stores/toast'
import DeviceScreen from '../components/DeviceScreen.vue'
import NodeProps from '../components/NodeProps.vue'
import NodeTree from '../components/NodeTree.vue'
import { INPUT_CHANNEL_LABELS, UI_KEY_GROUPS, UI_KEY_LABELS, UI_KEY_TITLES } from '../utils/keys'
import { boundsOf } from '../utils/tree'
import { useInspectorData } from '../composables/useInspectorData'
import { useInspectorInput } from '../composables/useInspectorInput'

/**
 * 界面检视：查看设备当前界面并对它做原始注入。
 *
 * 画面与结构都由按钮触发，进入页面或切设备只清空上一台的内容，不自动请求。
 * 数据面（截图/树/自动重取）与动作面（手势/按键/输入/重启）分在两个 composable；
 * 本文件只做偏好持久化、两侧编排与布局。
 */
const devices = useDevicesStore()
const session = useSessionStore()
const toast = useToastStore()

const AUTO_CAPTURE_KEY = 'ntu-shower.inspector.auto-capture'
const AUTO_TREE_KEY = 'ntu-shower.inspector.auto-tree'
const INPUT_CHANNEL_KEY = 'ntu-shower.inspector.input-channel'

const autoCapture = ref(localStorage.getItem(AUTO_CAPTURE_KEY) !== '0')
const autoTree = ref(localStorage.getItem(AUTO_TREE_KEY) !== '0')
const inputChannel = ref<'clipboard' | 'keys'>(
  localStorage.getItem(INPUT_CHANNEL_KEY) === 'keys' ? 'keys' : 'clipboard',
)

const hasCurrent = computed(() => Boolean(devices.deviceId))
const inDeviceScope = computed(
  () => Boolean(devices.deviceId) && session.inDeviceScope(devices.deviceId),
)

function persistToggle(key: string, value: boolean) {
  localStorage.setItem(key, value ? '1' : '0')
}

function persistChannel() {
  localStorage.setItem(INPUT_CHANNEL_KEY, inputChannel.value)
}

function selectChannel(channel: 'clipboard' | 'keys') {
  inputChannel.value = channel
  persistChannel()
}

const {
  imageUrl,
  deviceWidth,
  deviceHeight,
  nodes,
  selectedIndex,
  treeLoaded,
  capturing,
  treeBusy,
  selectedNode,
  highlight,
  capture,
  refreshTree,
  act,
  resetData,
} = useInspectorData(autoCapture, autoTree)

const { inputText, keyBusy, inputBusy, rebootBusy, onGesture, sendKey, sendInput, doReboot } =
  useInspectorInput(inputChannel, act)

function tapNode(index: number) {
  const node = nodes.value[index]
  if (!node) {
    toast.showFailure('选中的节点没有可用坐标')
    return
  }
  const box = boundsOf(node)
  if (!box) {
    toast.showFailure('选中的节点没有可用坐标')
    return
  }
  selectedIndex.value = index
  void onGesture({ kind: 'tap', x: box.cx, y: box.cy })
}

function longTapNode(index: number) {
  const node = nodes.value[index]
  if (!node) {
    toast.showFailure('选中的节点没有可用坐标')
    return
  }
  const box = boundsOf(node)
  if (!box) {
    toast.showFailure('选中的节点没有可用坐标')
    return
  }
  selectedIndex.value = index
  // 长按时长取 1s：菜单发起的手势没有"按住"过程，取设备端常规长按时长
  void onGesture({ kind: 'long', x: box.cx, y: box.cy, durationMs: 1000 })
}

// 切设备只清空上一台的画面与树；采集由按钮触发，不在进页时自动请求
watch(
  () => devices.deviceId,
  () => {
    resetData()
    inputText.value = ''
  },
)
</script>

<template>
  <div class="page inspector">
    <template v-if="inDeviceScope">
      <div class="inspector-stage">
        <div class="screen-side">
          <div class="inspector-tools">
            <button
              type="button"
              class="btn btn-sm tool-fixed"
              :disabled="!hasCurrent || capturing"
              @click="capture"
            >
              {{ capturing ? '截图中' : '截图' }}
            </button>
            <button
              type="button"
              class="btn btn-ghost btn-sm tool-fixed"
              :disabled="!hasCurrent || treeBusy"
              @click="refreshTree"
            >
              {{ treeBusy ? '读取中' : '界面树' }}
            </button>
            <span class="tools-sep" aria-hidden="true" />
            <template v-for="(group, gi) in UI_KEY_GROUPS" :key="group.title">
              <span v-if="gi > 0" class="tools-sep" aria-hidden="true" />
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
            <span v-if="deviceWidth > 0" class="panel-note mono"
              >{{ deviceWidth }} × {{ deviceHeight }}</span
            >
            <div class="panel-tools">
              <label class="tools-toggle" title="操作后自动重截画面">
                <input
                  v-model="autoCapture"
                  type="checkbox"
                  @change="persistToggle(AUTO_CAPTURE_KEY, autoCapture)"
                />
                自动截图
              </label>
              <label class="tools-toggle" title="操作后自动重读界面结构">
                <input
                  v-model="autoTree"
                  type="checkbox"
                  @change="persistToggle(AUTO_TREE_KEY, autoTree)"
                />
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
            <NodeProps :node="selectedNode" @tap-selected="tapNode(selectedIndex)" />
            <div class="input-bar">
              <div class="channel-group" role="group" aria-label="注入通道">
                <button
                  v-for="(meta, channel) in INPUT_CHANNEL_LABELS"
                  :key="channel"
                  type="button"
                  class="btn btn-ghost btn-sm"
                  :class="{ 'is-active': inputChannel === channel }"
                  :title="meta.title"
                  @click="selectChannel(channel)"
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
              />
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
    </template>
    <EmptyState v-else text="当前设备不在设备范围内，请在顶栏切换设备或联系管理员调整设备范围" />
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

.tools-toggle {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-1);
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

/* 截图/界面树在忙碌态换文案：固定最小宽度，点按时后续按钮不重排 */
.inspector-tools .tool-fixed {
  min-width: 5.5em;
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
