<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, useTemplateRef, watch } from 'vue'
import { Loader2 } from 'lucide-vue-next'
import type { NodeBounds } from '../composables/tree'


/**
 * 设备画面与手势层：截图按设备宽高比缩放显示（尺寸由本组件量测宿主后
 * 精确计算，不依赖容器查询单位），覆盖层提供节点高亮、十字线坐标、
 * 长按进度环、滑动箭头与落点涟漪。
 *
 * 手势判定：左键按下即松为点击；按住超过长按界线为长按；按住拖动为滑动；
 * 右键取消进行中的手势。时长一律照实上报（取实际按住时间），坐标换算到
 * 设备像素并夹到画面边缘——拖出画面也要能结束滑动。
 */
const props = defineProps<{
  imageUrl: string | null
  deviceWidth: number
  deviceHeight: number
  highlight: NodeBounds | null
  capturing: boolean
}>()

export interface ScreenGesture {
  kind: 'tap' | 'long' | 'swipe'
  x: number
  y: number
  toX?: number
  toY?: number
  durationMs?: number
}

const emit = defineEmits<{ gesture: [gesture: ScreenGesture] }>()

/** 按住多久算长按而不是单击：取 Android 系统判长按的标准值，比它短会被设备当成点击。 */
const TAP_MAX_MS = 500
/** 移动超过这个像素就不再算点击，转为滑动。 */
const DRAG_THRESHOLD = 5
/** 滑动距离小于这个值不算数（只是手抖）。 */
const SWIPE_MIN = 8

const frame = useTemplateRef<HTMLDivElement>('frame')
const host = useTemplateRef<HTMLDivElement>('host')

/** 画面框尺寸：在宿主（画布）内按设备宽高比取最大可容纳矩形。 */
const fit = ref<{ w: number; h: number } | null>(null)

function measureFit() {
  const el = host.value
  if (!el || !props.deviceWidth || !props.deviceHeight) {
    fit.value = null
    return
  }
  const scale = Math.min(el.clientWidth / props.deviceWidth, el.clientHeight / props.deviceHeight)
  fit.value = {
    w: Math.max(1, Math.floor(props.deviceWidth * scale)),
    h: Math.max(1, Math.floor(props.deviceHeight * scale)),
  }
}

let hostObserver: ResizeObserver | null = null

onMounted(() => {
  hostObserver = new ResizeObserver(() => measureFit())
  if (host.value) hostObserver.observe(host.value)
  window.addEventListener('resize', measureFit)
})

onUnmounted(() => {
  hostObserver?.disconnect()
  window.removeEventListener('resize', measureFit)
})

watch(
  () => [props.imageUrl, props.deviceWidth, props.deviceHeight],
  async () => {
    await nextTick()
    measureFit()
  },
)

const fitStyle = computed(() => (fit.value ? { '--fit-w': `${fit.value.w}px`, '--fit-h': `${fit.value.h}px` } : undefined))

interface Point {
  x: number
  y: number
  cx: number
  cy: number
  vw: number
  vh: number
}

interface PressState {
  at: Point
}

const press = ref<PressState | null>(null)
/** 手势起点时刻：转拖动时不清空，时长照实算到抬手。 */
const pressStartedAt = ref(0)
const heldMs = ref(0)
const drag = ref<{ from: Point; to: Point } | null>(null)
const cross = ref<(Point & { flipX: boolean; flipY: boolean }) | null>(null)
const tip = ref('')
const ripples = ref<{ id: number; x: number; y: number; tone: string }[]>([])

let rippleId = 0
let pressTicker: number | null = null

const highlightStyle = computed(() => {
  const box = props.highlight
  if (!box || !props.deviceWidth || !props.deviceHeight) return null
  return {
    '--left': `${(box.left / props.deviceWidth) * 100}%`,
    '--top': `${(box.top / props.deviceHeight) * 100}%`,
    '--width': `${((box.right - box.left) / props.deviceWidth) * 100}%`,
    '--height': `${((box.bottom - box.top) / props.deviceHeight) * 100}%`,
  }
})

const pressStyle = computed(() => {
  const at = press.value?.at
  if (!at) return null
  return { '--x': `${at.cx}px`, '--y': `${at.cy}px` }
})

/** 进度环走满一圈代表到了长按的界线；秒数照实显示按了多久。 */
const pressProgress = computed(() => {
  const size = 46
  const radius = size / 2 - 3
  const circumference = 2 * Math.PI * radius
  return {
    size,
    radius,
    circumference,
    offset: circumference * (1 - Math.min(heldMs.value / TAP_MAX_MS, 1)),
    held: heldMs.value >= TAP_MAX_MS,
  }
})

const swipePath = computed(() => {
  const state = drag.value
  if (!state) return null
  const angle = Math.atan2(state.to.cy - state.from.cy, state.to.cx - state.from.cx)
  const head = 12
  return {
    x1: state.from.cx,
    y1: state.from.cy,
    x2: state.to.cx,
    y2: state.to.cy,
    head: `${state.to.cx},${state.to.cy} ${state.to.cx - head * Math.cos(angle - 0.45)},${state.to.cy - head * Math.sin(angle - 0.45)} ${state.to.cx - head * Math.cos(angle + 0.45)},${state.to.cy - head * Math.sin(angle + 0.45)}`,
  }
})

/** 屏幕坐标 → 设备坐标；越界夹到边缘。 */
function toDevice(clientX: number, clientY: number): Point | null {
  const el = frame.value
  if (!el || !props.deviceWidth) return null
  const rect = el.getBoundingClientRect()
  if (!rect.width) return null
  const cx = Math.max(0, Math.min(rect.width, clientX - rect.left))
  const cy = Math.max(0, Math.min(rect.height, clientY - rect.top))
  return {
    x: Math.round((cx / rect.width) * props.deviceWidth),
    y: Math.round((cy / rect.height) * props.deviceHeight),
    cx,
    cy,
    vw: rect.width,
    vh: rect.height,
  }
}

function stopPressTicker() {
  if (pressTicker !== null) {
    cancelAnimationFrame(pressTicker)
    pressTicker = null
  }
}

function addRipple(at: Point, tone: string) {
  const id = ++rippleId
  ripples.value.push({ id, x: at.cx, y: at.cy, tone })
  window.setTimeout(() => {
    ripples.value = ripples.value.filter((dot) => dot.id !== id)
  }, 500)
}

function onPointerDown(event: PointerEvent) {
  if (event.button === 2) {
    // 右键取消：手势中途改主意时，不该把已经按下的那一下发出去
    cancelGesture()
    return
  }
  if (event.button !== 0) return
  const at = toDevice(event.clientX, event.clientY)
  if (!at) return
  // 捕获指针让移出画布的抬手也能收到；pointerId 未激活（如合成事件）时静默略过
  try {
    frame.value?.setPointerCapture(event.pointerId)
  } catch {
    /* pointerId 未激活时无法捕获，手势照常走元素上的事件 */
  }
  pressStartedAt.value = performance.now()
  press.value = { at }
  heldMs.value = 0
  const tick = () => {
    if (!press.value) return
    heldMs.value = performance.now() - pressStartedAt.value
    pressTicker = requestAnimationFrame(tick)
  }
  pressTicker = requestAnimationFrame(tick)
}

function onPointerMove(event: PointerEvent) {
  const at = toDevice(event.clientX, event.clientY)
  if (!at) {
    cross.value = null
    tip.value = ''
    return
  }
  // 坐标提示贴右缘翻到光标左侧、贴顶缘翻到光标下方，不溢出画布
  cross.value = {
    ...at,
    flipX: at.cx + 16 + 78 > at.vw,
    flipY: at.cy - 28 < 0,
  }
  tip.value = `${at.x}, ${at.y}`

  // 按住后移动超过阈值：这一下不再是点击/长按，转为滑动
  if (press.value) {
    const dx = Math.abs(at.cx - press.value.at.cx)
    const dy = Math.abs(at.cy - press.value.at.cy)
    if (dx > DRAG_THRESHOLD || dy > DRAG_THRESHOLD) {
      drag.value = { from: press.value.at, to: at }
      press.value = null
      stopPressTicker()
    }
  }
  if (drag.value) drag.value = { from: drag.value.from, to: at }
}

function onPointerUp(event: PointerEvent) {
  if (event.button === 2) return
  settle(event.clientX, event.clientY)
}

/** 抬手时按实际按住时长分派：太短是点击，够久是长按，移动过就是滑动。 */
function settle(clientX: number, clientY: number) {
  const pressState = press.value
  const held = pressStartedAt.value ? Math.max(0, performance.now() - pressStartedAt.value) : 0
  const at = toDevice(clientX, clientY)
  const from = drag.value?.from ?? null
  press.value = null
  drag.value = null
  pressStartedAt.value = 0
  stopPressTicker()

  if (from && at) {
    const moved = Math.abs(at.x - from.x) > SWIPE_MIN || Math.abs(at.y - from.y) > SWIPE_MIN
    if (moved) {
      addRipple(at, 'var(--purple)')
      emit('gesture', {
        kind: 'swipe',
        x: from.x,
        y: from.y,
        toX: at.x,
        toY: at.y,
        durationMs: Math.max(1, Math.round(held)),
      })
      return
    }
  }
  const point = at ?? pressState?.at
  if (!point) return
  if (held >= TAP_MAX_MS) {
    addRipple(point, 'var(--orange)')
    emit('gesture', { kind: 'long', x: point.x, y: point.y, durationMs: Math.max(1, Math.round(held)) })
  } else {
    addRipple(point, 'var(--green)')
    emit('gesture', { kind: 'tap', x: point.x, y: point.y })
  }
}

function cancelGesture() {
  press.value = null
  drag.value = null
  pressStartedAt.value = 0
  stopPressTicker()
}

function onLeave() {
  cross.value = null
  tip.value = ''
}

watch(
  () => props.imageUrl,
  () => {
    cancelGesture()
    cross.value = null
    tip.value = ''
  },
)
</script>

<template>
  <div
    ref="host"
    class="screen-host"
  >
    <div
      v-if="!imageUrl || !deviceWidth"
      class="screen-placeholder"
    >
      <Loader2
        v-if="capturing"
        class="screen-spinner"
        :size="22"
        aria-hidden="true"
      />
      <span>{{ capturing ? '正在截图…' : '点击「截图」加载设备画面' }}</span>
    </div>
    <div
      v-else
      ref="frame"
      class="screen-frame"
      :class="{ 'is-refreshing': capturing }"
      :style="fitStyle"
      @pointerdown="onPointerDown"
      @pointermove="onPointerMove"
      @pointerup="onPointerUp"
      @pointercancel="cancelGesture"
      @pointerleave="onLeave"
      @contextmenu.prevent
    >
      <img
        :src="imageUrl"
        alt="设备屏幕"
        draggable="false"
      >
      <div class="overlay">
        <div
          v-if="highlightStyle"
          class="highlight"
          :style="highlightStyle"
        />
        <svg
          v-if="swipePath"
          class="swipe-layer"
        >
          <line
            :x1="swipePath.x1"
            :y1="swipePath.y1"
            :x2="swipePath.x2"
            :y2="swipePath.y2"
          />
          <polygon :points="swipePath.head" />
        </svg>
        <template v-if="press && pressStyle">
          <svg
            class="press-ring"
            :width="pressProgress.size"
            :height="pressProgress.size"
            :style="pressStyle"
            :class="{ 'is-held': pressProgress.held }"
          >
            <circle
              :cx="pressProgress.size / 2"
              :cy="pressProgress.size / 2"
              :r="pressProgress.radius"
              :stroke-dasharray="pressProgress.circumference"
              :stroke-dashoffset="pressProgress.offset"
            />
          </svg>
          <div
            class="press-label"
            :class="{ 'is-held': pressProgress.held }"
            :style="pressStyle"
          >
            {{ (heldMs / 1000).toFixed(1) }}s
          </div>
        </template>
        <div
          v-for="dot in ripples"
          :key="dot.id"
          class="ripple"
          :style="{ '--x': `${dot.x}px`, '--y': `${dot.y}px`, '--tone': dot.tone }"
        />
        <svg
          class="crosshair"
          :class="{ 'is-on': cross }"
        >
          <line
            class="cross-h"
            :y1="cross?.cy ?? 0"
            :y2="cross?.cy ?? 0"
          />
          <line
            class="cross-v"
            :x1="cross?.cx ?? 0"
            :x2="cross?.cx ?? 0"
          />
        </svg>
        <div
          v-if="cross && tip"
          class="coord-tip"
          :style="{
            '--x': `${cross.flipX ? cross.cx - 94 : cross.cx + 16}px`,
            '--y': `${cross.flipY ? cross.cy + 14 : cross.cy - 28}px`,
          }"
        >
          {{ tip }}
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* 宿主撑满画布：框尺寸由本组件量测后精确指定（不依赖容器查询单位），
   覆盖层与坐标换算都以框为基准，框必须与图片显示区域同尺寸 */
.screen-host {
  width: 100%;
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
}

.screen-placeholder {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--sp-2);
  color: var(--muted);
  font-size: var(--fs-body);
}

.screen-spinner {
  color: var(--accent);
  animation: screen-spin 0.8s linear infinite;
}

@keyframes screen-spin {
  to {
    transform: rotate(360deg);
  }
}

.screen-frame {
  position: relative;
  line-height: 0;
  user-select: none;
  touch-action: none;
  cursor: crosshair;
  /* 画面框的适配尺寸是运行时几何：组件写入自定义属性，这里只消费 */
  width: var(--fit-w, auto);
  height: var(--fit-h, auto);
}

.screen-frame.is-refreshing img {
  opacity: 0.65;
}

.screen-frame img {
  display: block;
  width: 100%;
  height: 100%;
}

.overlay {
  position: absolute;
  inset: 0;
  pointer-events: none;
}

.highlight {
  position: absolute;
  left: var(--left);
  top: var(--top);
  width: var(--width);
  height: var(--height);
  border: 2px solid var(--accent);
  border-radius: var(--radius-xs);
  background: var(--accent-bg);
}

.swipe-layer {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
}

.swipe-layer line {
  stroke: var(--purple);
  stroke-width: 3;
  stroke-dasharray: 8, 4;
  stroke-linecap: round;
}

.swipe-layer polygon {
  fill: var(--purple);
}

.press-ring {
  position: absolute;
  left: var(--x);
  top: var(--y);
  transform: translate(-50%, -50%);
}

.press-ring circle {
  fill: none;
  stroke: var(--dim);
  stroke-width: 3;
  transform: rotate(-90deg);
  transform-origin: center;
}

.press-ring.is-held circle {
  stroke: var(--orange);
}

.press-label {
  position: absolute;
  left: var(--x);
  top: var(--y);
  transform: translate(-50%, calc(-50% - 30px));
  padding: 1px 6px;
  border-radius: var(--radius-pill);
  background: var(--surface);
  border: 1px solid var(--border);
  color: var(--dim);
  font-size: var(--fs-micro);
  font-family: var(--font-mono);
  line-height: 1.4;
}

.press-label.is-held {
  color: var(--orange);
  border-color: var(--orange);
}

.ripple {
  position: absolute;
  left: var(--x);
  top: var(--y);
  width: 10px;
  height: 10px;
  border-radius: var(--radius-pill);
  background: var(--tone);
  opacity: 0.85;
  transform: translate(-50%, -50%);
  animation: ripple-out 0.5s ease-out forwards;
}

@keyframes ripple-out {
  to {
    opacity: 0;
    transform: translate(-50%, -50%) scale(3.2);
  }
}

.crosshair {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  opacity: 0;
}

.crosshair.is-on {
  opacity: 1;
}

.crosshair .cross-h,
.crosshair .cross-v {
  stroke: var(--accent);
  stroke-width: 1;
}

.cross-h {
  x1: 0;
  x2: 100%;
}

.cross-v {
  y1: 0;
  y2: 100%;
}

.coord-tip {
  position: absolute;
  left: var(--x);
  top: var(--y);
  z-index: 8;
  padding: 1px 6px;
  border-radius: var(--radius-xs);
  background: var(--surface);
  border: 1px solid var(--border);
  color: var(--text);
  font-size: var(--fs-micro);
  font-family: var(--font-mono);
  /* 画框是 line-height:0，提示条要显式恢复行高，否则背景塌成一条横线 */
  line-height: 1.4;
  white-space: nowrap;
}
</style>
