<script setup lang="ts">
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
