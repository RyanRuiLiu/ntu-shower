/**
 * uiautomator XML 节点树的纯逻辑：解析、几何、搜索。
 *
 * 设备端导出的格式与 `uiautomator dump` 一致；坐标换算只认 bounds，
 * 与服务端 ui-touch 的约定相同（不使用遍历序号定位）。
 */

/** 摊平后的 uiautomator 节点；`index` 是数组下标，`parent` 是父节点下标（根为 -1）。 */
export interface UiNode {
  index: number
  depth: number
  parent: number
  text: string
  id: string
  cls: string
  desc: string
  bounds: string
  clickable: boolean
  longClickable: boolean
  scrollable: boolean
  checkable: boolean
  checked: boolean
  editable: boolean
}

/** 节点屏幕几何；`cx`、`cy` 是中心点。 */
export interface NodeBounds {
  left: number
  top: number
  right: number
  bottom: number
  cx: number
  cy: number
}

const BOUNDS = /^\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]$/

/** 深度优先摊平整棵树；根节点的父记作 -1。解析失败抛错，由调用方报给通知。 */
export function parseTree(xml: string): UiNode[] {
  const doc = new DOMParser().parseFromString(xml, 'text/xml')
  if (doc.querySelector('parsererror')) throw new Error('节点树解析失败')

  const list: UiNode[] = []
  const stack: number[] = []

  const walk = (element: Element, depth: number) => {
    const parent = stack[stack.length - 1] ?? -1
    list.push({
      index: list.length,
      depth,
      parent,
      text: element.getAttribute('text') ?? '',
      id: element.getAttribute('resource-id') ?? '',
      cls: element.getAttribute('class') ?? '',
      desc: element.getAttribute('content-desc') ?? '',
      bounds: element.getAttribute('bounds') ?? '',
      clickable: element.getAttribute('clickable') === 'true',
      longClickable: element.getAttribute('long-clickable') === 'true',
      scrollable: element.getAttribute('scrollable') === 'true',
      checkable: element.getAttribute('checkable') === 'true',
      checked: element.getAttribute('checked') === 'true',
      editable: isEditableClass(element.getAttribute('class') ?? ''),
    })
    stack.push(list.length - 1)
    for (const child of element.children) walk(child, depth + 1)
    stack.pop()
  }

  for (const child of doc.documentElement.children) walk(child, 0)
  return list
}

/** 父索引 → 子索引数组；-1 是根层。 */
export function childMapOf(nodes: UiNode[]): Map<number, number[]> {
  const map = new Map<number, number[]>()
  for (const node of nodes) {
    const kids = map.get(node.parent) ?? []
    kids.push(node.index)
    map.set(node.parent, kids)
  }
  return map
}

/** 解析 `[left,top][right,bottom]`；格式不符返回 null。 */
export function boundsOf(node: UiNode): NodeBounds | null {
  const match = BOUNDS.exec(node.bounds)
  if (!match) return null
  const left = Number(match[1])
  const top = Number(match[2])
  const right = Number(match[3])
  const bottom = Number(match[4])
  if (![left, top, right, bottom].every(Number.isFinite)) return null
  return {
    left,
    top,
    right,
    bottom,
    cx: Math.round((left + right) / 2),
    cy: Math.round((top + bottom) / 2),
  }
}

/** 类名的末段：`android.widget.LinearLayout` → `LinearLayout`。 */
export function shortClass(name: string): string {
  return name.split('.').pop() || '(node)'
}

/**
 * 是否是输入框。
 *
 * 官方 `uiautomator` XML 没有 editable 字段，只能按类名判断；
 * `EditText` 覆盖绝大多数输入场景，`AutoCompleteTextView` 是它的子类，一并算上。
 */
export function isEditableClass(cls: string): boolean {
  return /EditText|AutoCompleteTextView/.test(cls)
}

interface TreeSearch {
  field: 'id' | 'text' | 'cls' | 'any'
  term: string
}

/** 搜索词支持 `id:` / `res:` / `text:` / `class:` 前缀，无前缀时全字段匹配。 */
export function parseSearch(raw: string): TreeSearch {
  const text = raw.trim()
  if (text.startsWith('id:')) return { field: 'id', term: text.slice(3).trim().toLowerCase() }
  if (text.startsWith('res:')) return { field: 'id', term: text.slice(4).trim().toLowerCase() }
  if (text.startsWith('text:')) return { field: 'text', term: text.slice(5).trim().toLowerCase() }
  if (text.startsWith('class:')) return { field: 'cls', term: text.slice(6).trim().toLowerCase() }
  return { field: 'any', term: text.toLowerCase() }
}

/** 按解析后的字段匹配；空搜索词匹配全部。 */
export function matchesSearch(node: UiNode, search: TreeSearch): boolean {
  if (!search.term) return true
  const haystack =
    search.field === 'any'
      ? `${node.cls} ${node.text} ${node.desc} ${node.id}`.toLowerCase()
      : node[search.field].toLowerCase()
  return haystack.includes(search.term)
}
