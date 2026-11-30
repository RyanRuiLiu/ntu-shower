<script setup lang="ts">
/** 空态：单句说明，居中成块。不加图标——语义不符的图标不如没有。 */
defineProps<{ text: string }>()
</script>

<template>
  <div class="empty-state">
    <span>{{ text }}</span>
  </div>
</template>

<style scoped>
.empty-state {
  display: flex;
  align-items: center;
  justify-content: center;
  padding: var(--sp-6) var(--sp-4);
  color: var(--muted);
  text-align: center;
}
</style>
