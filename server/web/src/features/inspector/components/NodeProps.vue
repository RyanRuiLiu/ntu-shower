<script setup lang="ts">
import { computed } from 'vue'
import { PLACEHOLDER } from '@/shared/constants'
import { boundsOf, type UiNode } from '../utils/tree'

/** 选中节点的属性：结构固定、高度固定，选择变化不推动周围布局。 */
const props = defineProps<{ node: UiNode | null }>()

const emit = defineEmits<{ tapSelected: [] }>()

const box = computed(() => (props.node ? boundsOf(props.node) : null))

const flags = computed(() => [
  { name: 'clickable', on: props.node?.clickable ?? false },
  { name: 'long-clickable', on: props.node?.longClickable ?? false },
  { name: 'scrollable', on: props.node?.scrollable ?? false },
  { name: 'checkable', on: props.node?.checkable ?? false },
  { name: 'checked', on: props.node?.checked ?? false },
  { name: 'editable', on: props.node?.editable ?? false },
])

const rows = computed(() => {
  const node = props.node
  return [
    { k: 'Class', v: node?.cls || PLACEHOLDER },
    { k: 'ResId', v: node?.id || PLACEHOLDER },
    { k: 'Text', v: node?.text || PLACEHOLDER },
    { k: 'Desc', v: node?.desc || PLACEHOLDER },
    { k: 'Bounds', v: node?.bounds || PLACEHOLDER },
    { k: 'Size', v: box.value ? `${box.value.right - box.value.left} × ${box.value.bottom - box.value.top}` : PLACEHOLDER },
    { k: 'Center', v: box.value ? `${box.value.cx}, ${box.value.cy}` : PLACEHOLDER },
  ]
})
</script>

<template>
  <div class="props">
    <div class="props-title">
      属性
    </div>
    <div class="props-body">
      <div class="props-rows">
        <div
          v-for="row in rows"
          :key="row.k"
          class="kv"
        >
          <span class="k">{{ row.k }}</span>
          <span
            class="v mono"
            :title="row.v"
          >{{ row.v }}</span>
        </div>
      </div>
      <div class="props-flags">
        <span
          v-for="flag in flags"
          :key="flag.name"
          class="prop-tag"
          :class="{ on: flag.on }"
        >{{ flag.name }}</span>
      </div>
    </div>
    <button
      type="button"
      class="btn btn-sm props-tap"
      :disabled="!box"
      @click="emit('tapSelected')"
    >
      点击所选元素
    </button>
  </div>
</template>

<style scoped>
.props {
  border-top: 1px solid var(--border);
  padding: var(--sp-2) var(--sp-3) var(--sp-3);
}

.props-title {
  color: var(--muted);
  font-size: var(--fs-micro);
  letter-spacing: 0.3px;
  margin-bottom: var(--sp-1);
}

/* 高度固定：选中的节点变化时属性区不伸缩，树区尺寸稳定 */
.props-body {
  height: 196px;
  overflow-y: auto;
}

.props-rows {
  padding: var(--sp-1) 0;
}

.props .kv {
  padding: 1px 0;
}

.props .kv .v {
  overflow-wrap: anywhere;
  font-size: var(--fs-small);
}

.props-flags {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-1);
  padding: var(--sp-1) 0;
  border-top: 1px dashed var(--border);
}

.prop-tag {
  padding: 0 var(--sp-2);
  border-radius: var(--radius-pill);
  font-size: var(--fs-micro);
  background: var(--gray-bg);
  color: var(--dim);
}

.prop-tag.on {
  background: var(--accent-bg-strong);
  color: var(--accent);
}

.props-tap {
  width: 100%;
  margin-top: var(--sp-2);
}
</style>
