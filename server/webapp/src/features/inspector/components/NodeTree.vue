<script setup lang="ts">
import { computed, ref, useTemplateRef, watch } from 'vue'
import { useEventListener } from '@vueuse/core'
import EmptyState from '@/components/EmptyState.vue'
import { copyText } from '@/composables/copyText'
import { childMapOf, boundsOf, matchesSearch, parseSearch, shortClass, type UiNode } from '../utils/tree'

/**
 * 界面节点树：折叠展开、前缀搜索、键盘导航、面包屑与右键菜单。
 *
 * 树的焦点移动只改停靠点，不改选中项——选中由 Enter 决定（aria tree 惯例）。
 * 重画由 Vue 响应式承担，滚动位置随行内状态保持，不跳回顶部。
 */
const props = defineProps<{
  nodes: UiNode[]
  selectedIndex: number
  loaded: boolean
}>()

const emit = defineEmits<{
  select: [index: number]
  tapNode: [index: number]
  longTapNode: [index: number]
}>()

const search = ref('')
const collapsed = ref(new Set<number>())
const treeFocus = ref(-1)
const treeBody = useTemplateRef<HTMLDivElement>('treeBody')

const childMap = computed(() => childMapOf(props.nodes))
const parsedSearch = computed(() => parseSearch(search.value))
const filtering = computed(() => parsedSearch.value.term !== '')
/** 搜索时展开全部：命中节点可能在折叠分支里，不展开就看不到结果。 */
watch(parsedSearch, (value) => {
  if (value.term) collapsed.value = new Set()
})
const hits = computed(() => {
  if (!filtering.value) return null
  return new Set(props.nodes.filter((node) => matchesSearch(node, parsedSearch.value)).map((node) => node.index))
})

interface TreeRow {
  node: UiNode
  kidCount: number
  isCollapsed: boolean
}

/** 当前可见（未被折叠隐藏）的行，文档顺序。 */
const rows = computed<TreeRow[]>(() => {
  const list: TreeRow[] = []
  const walk = (index: number) => {
    const node = props.nodes[index]
    if (!node) return
    const kids = childMap.value.get(index) ?? []
    list.push({ node, kidCount: kids.length, isCollapsed: collapsed.value.has(index) })
    if (!collapsed.value.has(index)) for (const kid of kids) walk(kid)
  }
  for (const root of childMap.value.get(-1) ?? []) walk(root)
  return list
})

const hitCount = computed(() => hits.value?.size ?? props.nodes.length)

const breadcrumb = computed(() => {
  const trail: { index: number; label: string }[] = []
  let cursor = props.selectedIndex
  while (cursor >= 0 && trail.length < 24) {
    const node = props.nodes[cursor]
    if (!node) break
    trail.unshift({ index: cursor, label: node.id ? node.id.split('/').pop() || shortClass(node.cls) : shortClass(node.cls) })
    cursor = node.parent
  }
  return trail
})

function rowClass(row: TreeRow): string[] {
  const classes = ['node']
  if (row.node.index === props.selectedIndex) classes.push('is-selected')
  if (row.node.clickable) classes.push('is-clickable')
  if (row.node.longClickable) classes.push('is-long-clickable')
  if (row.node.editable) classes.push('is-editable')
  if (row.node.scrollable) classes.push('is-scrollable')
  if (filtering.value) classes.push(hits.value?.has(row.node.index) ? 'is-hit' : 'is-dim')
  return classes
}

function rowLabel(node: UiNode): { cls: string; text: string; id: string } {
  return {
    cls: shortClass(node.cls),
    text: node.text,
    id: node.id.split('/').pop() ?? '',
  }
}

function toggle(index: number) {
  const next = new Set(collapsed.value)
  if (next.has(index)) next.delete(index)
  else next.add(index)
  collapsed.value = next
}

function focusIndex(index: number) {
  treeFocus.value = index
  requestAnimationFrame(() => {
    ;(treeBody.value?.querySelector(`[data-index="${index}"]`) as HTMLElement | null)?.focus()
  })
}

function onSelect(index: number) {
  treeFocus.value = index
  emit('select', index)
}

function onRowKeydown(event: KeyboardEvent, row: TreeRow) {
  const index = row.node.index
  const list = treeBody.value?.querySelectorAll('[data-index]') ?? []
  const position = [...list].findIndex((el) => (el as HTMLElement).dataset.index === String(index))
  const kids = childMap.value.get(index) ?? []

  if ((event.key === 'F10' && event.shiftKey) || event.key === 'ContextMenu') {
    event.preventDefault()
    onSelect(index)
    openContextMenu(index, event as unknown as MouseEvent)
    return
  }
  if (event.key === 'ArrowDown' && position < list.length - 1) {
    event.preventDefault()
    focusIndex(Number((list[position + 1] as HTMLElement).dataset.index))
  } else if (event.key === 'ArrowUp' && position > 0) {
    event.preventDefault()
    focusIndex(Number((list[position - 1] as HTMLElement).dataset.index))
  } else if (event.key === 'ArrowRight') {
    event.preventDefault()
    if (kids.length > 0 && collapsed.value.has(index)) {
      toggle(index)
      focusIndex(index)
    } else if (kids.length > 0) {
      focusIndex(kids[0])
    }
  } else if (event.key === 'ArrowLeft') {
    event.preventDefault()
    if (kids.length > 0 && !collapsed.value.has(index)) {
      toggle(index)
      focusIndex(index)
    } else {
      const parent = props.nodes[index]?.parent ?? -1
      if (parent >= 0) focusIndex(parent)
    }
  } else if (event.key === 'Enter') {
    event.preventDefault()
    onSelect(index)
  } else if (event.key === ' ' && kids.length > 0) {
    event.preventDefault()
    toggle(index)
    focusIndex(index)
  }
}

// ── 右键菜单 ──

const menu = ref<{ index: number; x: number; y: number } | null>(null)

async function copyValue(text: string, fallback: string) {
  await copyText(text || fallback)
}

async function onMenuAction(action: string) {
  const node = menu.value ? props.nodes[menu.value.index] : null
  closeContextMenu()
  if (!node) return
  const box = boundsOf(node)
  switch (action) {
    case 'tap':
      if (!box) return
      emit('tapNode', node.index)
      break
    case 'long-tap':
      if (!box) return
      emit('longTapNode', node.index)
      break
    case 'copy-id':
      await copyValue(node.id, node.id)
      break
    case 'copy-text':
      await copyValue(node.text, node.text)
      break
    case 'copy-desc':
      await copyValue(node.desc, node.desc)
      break
    case 'copy-class':
      await copyValue(node.cls, node.cls)
      break
    case 'copy-bounds':
      await copyValue(node.bounds, node.bounds)
      break
    case 'copy-center':
      if (box) await copyValue(`${box.cx}, ${box.cy}`, `${box.cx}, ${box.cy}`)
      break
  }
}

function openContextMenu(index: number, event: MouseEvent) {
  menu.value = {
    index,
    x: Math.min(event.clientX, window.innerWidth - 190),
    y: Math.min(event.clientY, window.innerHeight - 260),
  }
}

function closeContextMenu() {
  menu.value = null
}

// 菜单打开后点页面其它位置即收起；菜单自身的点击由 @click.stop 截住
useEventListener(document, 'click', () => {
  if (menu.value) closeContextMenu()
})

function onMenuKeydown(event: KeyboardEvent) {
  const buttons = menuItems.value ?? []
  const current = buttons.indexOf(document.activeElement as HTMLButtonElement)
  if (event.key === 'Escape') {
    event.preventDefault()
    closeContextMenu()
  } else if (event.key === 'ArrowDown') {
    event.preventDefault()
    buttons[(current + 1) % buttons.length]?.focus()
  } else if (event.key === 'ArrowUp') {
    event.preventDefault()
    buttons[(current - 1 + buttons.length) % buttons.length]?.focus()
  } else if (event.key === 'Home') {
    event.preventDefault()
    buttons[0]?.focus()
  } else if (event.key === 'End') {
    event.preventDefault()
    buttons[buttons.length - 1]?.focus()
  }
}

const menuItems = useTemplateRef<HTMLButtonElement[]>('menuItems')

const MENU_ITEMS: { action: string; label: string; hint?: string }[] = [
  { action: 'tap', label: '点击元素' },
  { action: 'long-tap', label: '长按元素' },
  { action: 'copy-id', label: '复制 resource-id' },
  { action: 'copy-text', label: '复制文本' },
  { action: 'copy-desc', label: '复制内容描述' },
  { action: 'copy-class', label: '复制类名' },
  { action: 'copy-bounds', label: '复制范围' },
  { action: 'copy-center', label: '复制中心坐标' },
]

watch(
  () => props.nodes,
  () => {
    collapsed.value = new Set()
    treeFocus.value = -1
    closeContextMenu()
  },
)
</script>

<template>
  <div class="tree">
    <div class="tree-toolbar">
      <input
        v-model="search"
        type="text"
        class="tree-search"
        placeholder="搜索：class:Button、text:确认、id:btn…"
        aria-label="搜索界面树"
      >
      <span class="tree-count">{{ filtering ? `${hitCount} / ${nodes.length}` : `${nodes.length} 个节点` }}</span>
    </div>
    <div
      v-if="breadcrumb.length > 0"
      class="breadcrumb"
    >
      <button
        v-for="(crumb, i) in breadcrumb"
        :key="crumb.index"
        type="button"
        class="crumb"
        :title="crumb.label"
        @click="onSelect(crumb.index)"
      >
        <span
          v-if="i > 0"
          class="crumb-sep"
          aria-hidden="true"
        >›</span>{{ crumb.label }}
      </button>
    </div>
    <div
      ref="treeBody"
      class="tree-content"
      role="tree"
      aria-label="界面节点树"
      @click="
        (event) => {
          const row = (event.target as HTMLElement).closest('[data-index]') as HTMLElement | null
          if (row) onSelect(Number(row.dataset.index))
        }
      "
      @contextmenu.prevent="
        (event) => {
          const row = (event.target as HTMLElement).closest('[data-index]') as HTMLElement | null
          if (row) {
            onSelect(Number(row.dataset.index))
            openContextMenu(Number(row.dataset.index), event)
          }
        }
      "
    >
      <EmptyState
        v-if="rows.length === 0"
        :text="loaded ? '暂无节点' : '点击「界面树」加载界面结构'"
      />
      <div
        v-for="row in rows"
        v-else
        :key="row.node.index"
        class="node"
        :class="rowClass(row)"
        :data-index="row.node.index"
        :style="{ '--depth': row.node.depth }"
        role="treeitem"
        :aria-level="row.node.depth + 1"
        :aria-selected="row.node.index === selectedIndex"
        :aria-expanded="row.kidCount > 0 ? !row.isCollapsed : undefined"
        :tabindex="row.node.index === treeFocus || (treeFocus === -1 && row === rows[0]) ? 0 : -1"
        @click.stop="onSelect(row.node.index)"
        @keydown="onRowKeydown($event, row)"
      >
        <button
          type="button"
          class="node-toggle"
          :aria-label="row.isCollapsed ? '展开' : '折叠'"
          :disabled="row.kidCount === 0"
          @click.stop="toggle(row.node.index)"
        >
          {{ row.kidCount === 0 ? '·' : row.isCollapsed ? '▶' : '▼' }}
        </button>
        <span class="node-label">
          <span class="node-class">{{ rowLabel(row.node).cls }}</span>
          <template v-if="rowLabel(row.node).text">
            <span class="node-text">“{{ rowLabel(row.node).text }}”</span>
          </template>
          <template v-if="rowLabel(row.node).id">
            <span class="node-id">{{ rowLabel(row.node).id }}</span>
          </template>
          <span
            v-if="row.node.clickable"
            class="node-tag int"
          >tap</span>
          <span
            v-if="row.node.longClickable"
            class="node-tag long"
          >hold</span>
          <span
            v-if="row.node.editable"
            class="node-tag edit"
          >edit</span>
          <span
            v-if="row.node.scrollable"
            class="node-tag scroll"
          >scroll</span>
        </span>
      </div>
    </div>

    <div
      v-if="menu"
      class="ctx-menu"
      role="menu"
      aria-label="节点操作"
      :style="{ '--menu-x': `${menu.x}px`, '--menu-y': `${menu.y}px` }"
      @keydown="onMenuKeydown"
      @click.stop
    >
      <button
        v-for="item in MENU_ITEMS"
        :key="item.action"
        ref="menuItems"
        type="button"
        role="menuitem"
        class="ctx-item"
        @click="onMenuAction(item.action)"
      >
        {{ item.label }}
      </button>
    </div>
  </div>
</template>

<style scoped>
.tree {
  display: flex;
  flex-direction: column;
  flex: 1;
  min-height: 0;
}

.tree-toolbar {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  margin-bottom: var(--sp-2);
}

.tree-search {
  flex: 1;
  min-width: 0;
  height: var(--control-h-sm);
  font-size: var(--fs-small);
}

.tree-count {
  flex: none;
  color: var(--muted);
  font-size: var(--fs-small);
  font-variant-numeric: tabular-nums;
}

.breadcrumb {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 2px 0;
  min-height: 22px;
  margin-bottom: var(--sp-1);
}

.crumb {
  padding: 0;
  border: none;
  background: none;
  color: var(--accent);
  font-size: var(--fs-small);
  cursor: pointer;
  white-space: nowrap;
}

.crumb:hover {
  text-decoration: underline;
}

.crumb-sep {
  margin: 0 4px;
  color: var(--muted);
}

.tree-content {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--bg);
  padding: var(--sp-1) 0;
}

.node {
  display: flex;
  align-items: center;
  gap: var(--sp-1);
  padding: 2px var(--sp-2) 2px calc(var(--sp-2) + var(--depth) * 14px);
  cursor: pointer;
  font-size: var(--fs-small);
  white-space: nowrap;
}

.node:hover {
  background: var(--accent-bg);
}

.node.is-selected {
  background: var(--accent-bg-strong);
}

.node.is-dim {
  opacity: 0.35;
}

.node.is-hit .node-label {
  color: var(--accent);
}

.node-toggle {
  flex: none;
  width: 16px;
  height: 16px;
  padding: 0;
  border: none;
  background: none;
  color: var(--muted);
  font-size: var(--fs-micro);
  line-height: 1;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.node-toggle:disabled {
  cursor: default;
}

.node-label {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-1);
  min-width: 0;
  overflow: hidden;
}

.node-class {
  color: var(--text);
  font-family: var(--font-mono);
}

.node-text {
  color: var(--green);
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 180px;
}

.node-id {
  color: var(--muted);
  font-family: var(--font-mono);
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 140px;
}

.node-tag {
  flex: none;
  padding: 0 5px;
  border-radius: var(--radius-pill);
  font-size: var(--fs-micro);
  line-height: 14px;
}

.node-tag.int {
  background: var(--green-bg);
  color: var(--green);
}

.node-tag.long {
  background: var(--orange-bg);
  color: var(--orange);
}

.node-tag.edit {
  background: var(--blue-bg);
  color: var(--blue);
}

.node-tag.scroll {
  background: var(--purple-bg);
  color: var(--purple);
}

.ctx-menu {
  position: fixed;
  z-index: 60;
  min-width: 180px;
  padding: var(--sp-1);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--elevated);
  box-shadow: var(--shadow-overlay);
  left: var(--menu-x, 0);
  top: var(--menu-y, 0);
}

.ctx-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-3);
  width: 100%;
  padding: 4px var(--sp-2);
  border: none;
  border-radius: var(--radius-xs);
  background: none;
  color: var(--text);
  font-size: var(--fs-small);
  text-align: left;
  cursor: pointer;
}

.ctx-item:hover,
.ctx-item:focus-visible {
  background: var(--accent-bg);
  outline: none;
}

.ctx-hint {
  color: var(--muted);
  font-size: var(--fs-micro);
}
</style>
