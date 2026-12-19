<script setup lang="ts">
/** 设备页容器：档案、命令、桥接与日志四个面板的装配。 */
import { computed } from 'vue'
import EmptyState from '@/components/EmptyState.vue'
import { useDevicesStore } from '@/stores/devices'
import { useSessionStore } from '@/stores/session'
import DeviceArchivePanel from '../components/DeviceArchivePanel.vue'
import DeviceBridgePanel from '../components/DeviceBridgePanel.vue'
import DeviceCommandPanel from '../components/DeviceCommandPanel.vue'
import DeviceLogPanel from '../components/DeviceLogPanel.vue'

const devices = useDevicesStore()
const session = useSessionStore()
const inDeviceScope = computed(
  () => Boolean(devices.deviceId) && session.inDeviceScope(devices.deviceId),
)
</script>

<template>
  <div class="page">
    <DeviceArchivePanel />
    <template v-if="inDeviceScope">
      <DeviceCommandPanel />
      <DeviceBridgePanel />
      <DeviceLogPanel />
    </template>
    <EmptyState v-else text="当前设备不在设备范围内，请在顶栏切换设备或联系管理员调整设备范围" />
  </div>
</template>
