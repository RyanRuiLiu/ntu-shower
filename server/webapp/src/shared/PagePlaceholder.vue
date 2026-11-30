<script setup lang="ts">
import { useRoute } from 'vue-router'

const route = useRoute()
</script>

<template>
  <div class="page">
    <section class="panel">
      <div class="panel-head">
        <span class="panel-title">{{ route.meta.title }}</span>
      </div>
      <div class="panel-body">
        <div class="empty">
          建设中
        </div>
      </div>
    </section>
  </div>
</template>
