<script setup lang="ts">
import { useEventListener, useIntervalFn } from '@vueuse/core'
import { computed, ref, useTemplateRef } from 'vue'
import { COPY } from '@/shared/copy'
import { fmtServerTimeNow } from '@/shared/time'
import { useDevicesStore } from '@/stores/devices'
import { useDoorsStore } from '@/stores/doors'
import { useSessionStore } from '@/stores/session'
import { useStreamStore } from '@/stores/stream'
import { NAV_GROUPS } from '@/router'

const emit = defineEmits<{ login: [] }>()

const session = useSessionStore()
const devices = useDevicesStore()
const doors = useDoorsStore()
const stream = useStreamStore()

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

const clock = ref(fmtServerTimeNow())
useIntervalFn(() => {
  clock.value = fmtServerTimeNow()
}, 1000)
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
            {{ device.name || device.device_id }}（{{ device.online ? '在线' : '离线' }}）
          </option>
        </select>
      </div>

      <span
        class="badge"
        :class="doors.online ? 'badge-green' : 'badge-red'"
      >
        {{ doors.online ? COPY.deviceOnline : COPY.deviceOffline }}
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
