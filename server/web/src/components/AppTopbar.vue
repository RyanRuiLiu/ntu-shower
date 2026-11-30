<script setup lang="ts">
/** 顶栏：设备选择、连接状态、会话与导航入口。 */
import { useEventListener } from '@vueuse/core'
import { computed, nextTick, ref, useTemplateRef, watch } from 'vue'
import DeviceInfoPanel from '@/components/DeviceInfoPanel.vue'
import { deviceLabel } from '@/composables/useDeviceCells'
import { useServerNow } from '@/composables/useServerNow'
import { COPY } from '@/shared/copy'
import { fmtTime } from '@/shared/time'
import { useDevicesStore } from '@/stores/devices'
import { useSessionStore } from '@/stores/session'
import { useStreamStore } from '@/stores/stream'
import { useWaterStore } from '@/stores/water'
import { NAV_GROUPS } from '@/router'

const emit = defineEmits<{ login: [] }>()

const session = useSessionStore()
const devices = useDevicesStore()
const stream = useStreamStore()
const water = useWaterStore()

/** 已登录点按即退出；未登录才向 App 请求打开登录框。 */
function onIdentityButton() {
  if (session.active) void session.logout()
  else emit('login')
}

/** 访客只渲染公开视图；管理视图在导航里不可见，深链由路由守卫落回概览。 */
const navGroups = computed(() =>
  NAV_GROUPS.map((group) => group.filter((item) => session.active || item.public)).filter(
    (group) => group.length > 0,
  ),
)

const picker = useTemplateRef<HTMLSelectElement>('picker')

function onPick(event: Event) {
  devices.selectDevice((event.target as HTMLSelectElement).value)
}

/** 收起状态下滚轮循环切设备；展开时的滚轮由系统弹层接管。 */
useEventListener(
  picker,
  'wheel',
  (event) => {
    const select = picker.value
    if (!select || select.disabled || select.options.length < 2 || event.deltaY === 0) return
    event.preventDefault()
    const step = event.deltaY > 0 ? 1 : -1
    select.selectedIndex = (select.selectedIndex + step + select.options.length) % select.options.length
    select.dispatchEvent(new Event('change'))
  },
  { passive: false },
)

const now = useServerNow()
const clock = computed(() => fmtTime(now.value))

// ── 设备信息浮层 ──
// 「设备信息」是按钮而不是常驻显示：里面是排障时才看的字段。点按钮开合，
// 点面板外或 Esc 收起；首次展开且本设备还没读过水控状态时拉一次。
// 面板位置运行时算得：锚点不一定贴视口右缘（窄屏顶栏重排），CSS 定不了。
const infoOpen = ref(false)
const infoAnchor = useTemplateRef<HTMLDivElement>('infoAnchor')
const infoPos = ref<{ left: number; top: number } | null>(null)

/** 面板宽度与样式表同一算式：右缘对齐锚点，双侧夹到视口内。 */
function measureInfoPos() {
  const rect = infoAnchor.value?.getBoundingClientRect()
  if (!rect) return
  const width = Math.min(340, window.innerWidth - 2 * 16)
  const left = Math.max(8, Math.min(rect.right - width, window.innerWidth - width - 8))
  infoPos.value = { left, top: rect.bottom + 8 }
}

async function toggleInfo() {
  infoOpen.value = !infoOpen.value
  if (!infoOpen.value) {
    infoPos.value = null
    return
  }
  await nextTick()
  measureInfoPos()
  if (!water.at && !water.loading) void water.refresh().catch(() => {})
}

useEventListener(window, 'resize', () => {
  if (infoOpen.value) measureInfoPos()
})

useEventListener(document, 'click', () => {
  infoOpen.value = false
})

useEventListener(document, 'keydown', (event: KeyboardEvent) => {
  if (event.key === 'Escape') infoOpen.value = false
})

watch(
  () => session.active,
  (active) => {
    if (!active) infoOpen.value = false
  },
)
</script>

<template>
  <header class="bar">
    <div class="brand">
      NTU Shower
    </div>

    <nav
      class="bar-nav"
      aria-label="主导航"
    >
      <template
        v-for="(group, index) in navGroups"
        :key="index"
      >
        <span
          v-if="index > 0"
          class="bar-nav-sep"
          aria-hidden="true"
        />
        <RouterLink
          v-for="item in group"
          :key="item.path"
          :to="`/${item.path}`"
          class="bar-nav-item"
          active-class="is-active"
        >
          {{ item.title }}
        </RouterLink>
      </template>
    </nav>

    <div class="bar-context">
      <div class="device-picker">
        <label for="devicePicker">设备</label>
        <select
          id="devicePicker"
          ref="picker"
          :value="devices.deviceId"
          :disabled="devices.devices.length === 0"
          @change="onPick"
        >
          <option
            v-if="devices.devices.length === 0"
            value=""
          >
            {{ COPY.noDevices }}
          </option>
          <option
            v-for="device in devices.devices"
            :key="device.device_id"
            :value="device.device_id"
          >
            {{ deviceLabel(device) }}（{{ device.online ? COPY.deviceOnline : COPY.deviceOffline }}）
          </option>
        </select>
      </div>

      <span
        class="badge"
        :class="devices.currentDevice?.online ? 'badge-green' : 'badge-red'"
      >
        {{ devices.currentDevice?.online ? COPY.deviceOnline : COPY.deviceOffline }}
      </span>
    </div>

    <div class="bar-right">
      <span
        class="badge"
        :class="stream.connected ? 'badge-green' : 'badge-red'"
      >
        {{ stream.connected ? COPY.connected : COPY.disconnected }}
      </span>
      <span class="bar-mono">{{ clock }}</span>
      <div
        v-if="session.active"
        ref="infoAnchor"
        class="info-anchor"
      >
        <button
          type="button"
          class="btn btn-ghost btn-sm"
          :aria-expanded="infoOpen"
          @click.stop="toggleInfo"
        >
          设备信息
        </button>
        <DeviceInfoPanel
          v-if="infoOpen && infoPos"
          :style="{ '--info-left': `${infoPos.left}px`, '--info-top': `${infoPos.top}px` }"
        />
      </div>
      <button
        type="button"
        class="btn btn-ghost btn-sm"
        @click="onIdentityButton"
      >
        {{ session.active ? COPY.logout : COPY.login }}
      </button>
    </div>
  </header>
</template>

<style scoped>
.info-anchor {
  position: relative;
  display: inline-flex;
}
</style>
