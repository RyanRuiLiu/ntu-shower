<script setup lang="ts">
/** 设备页容器：档案、命令、桥接与日志四个面板的纵向装配。 */
import DeviceArchivePanel from '../components/DeviceArchivePanel.vue'
import DeviceBridgePanel from '../components/DeviceBridgePanel.vue'
import DeviceCommandPanel from '../components/DeviceCommandPanel.vue'
import DeviceLogPanel from '../components/DeviceLogPanel.vue'
</script>

<template>
  <div class="page">
    <DeviceArchivePanel />
    <DeviceCommandPanel />
    <DeviceBridgePanel />
    <DeviceLogPanel />
  </div>
</template>
