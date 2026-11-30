<script setup lang="ts">
/** 空态：单句说明，居中成块。不加图标——语义不符的图标不如没有。 */
defineProps<{ text: string }>()
</script>

<template>
  <div class="empty">
    <span>{{ text }}</span>
  </div>
</template>
