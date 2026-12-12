/** tree.ts 纯逻辑的钉死用例：解析形状、几何换算与搜索前缀。 */
import { describe, expect, it } from 'vitest'

import {
  boundsOf,
  childMapOf,
  isEditableClass,
  matchesSearch,
  parseSearch,
  parseTree,
  shortClass,
  type UiNode,
} from './tree'

const XML = `<hierarchy>
  <node class="android.widget.FrameLayout" bounds="[0,0][1080,1920]">
    <node text="确定" resource-id="com.example:id/ok" class="android.widget.Button" clickable="true" bounds="[100,200][300,400]"/>
    <node resource-id="com.example:id/name" class="android.widget.EditText" text="张三" bounds="[0,0][100,50]"/>
  </node>
</hierarchy>`

function nodeAt(nodes: UiNode[], index: number): UiNode {
  const node = nodes[index]
  if (!node) throw new Error(`缺少节点 ${index}`)
  return node
}

describe('parseTree', () => {
  it('深度优先摊平，父索引指向栈顶', () => {
    const nodes = parseTree(XML)
    expect(nodes).toHaveLength(3)
    expect(nodes[0]).toMatchObject({
      index: 0,
      depth: 0,
      parent: -1,
      cls: 'android.widget.FrameLayout',
    })
    expect(nodes[1]).toMatchObject({ index: 1, depth: 1, parent: 0, text: '确定', clickable: true })
    expect(nodes[2]).toMatchObject({ index: 2, depth: 1, parent: 0, text: '张三', editable: true })
  })

  it('布尔属性只认 true，缺省即 false', () => {
    const nodes = parseTree(XML)
    expect(nodeAt(nodes, 1).clickable).toBe(true)
    expect(nodeAt(nodes, 1).scrollable).toBe(false)
    expect(nodeAt(nodes, 0).clickable).toBe(false)
  })

  it('畸形 XML 抛错交给调用方报通知', () => {
    expect(() => parseTree('<hierarchy><node')).toThrow('节点树解析失败')
  })
})

describe('childMapOf', () => {
  it('根层归 -1，子节点归各自父', () => {
    const nodes = parseTree(XML)
    const map = childMapOf(nodes)
    expect(map.get(-1)).toEqual([0])
    expect(map.get(0)).toEqual([1, 2])
  })
})

describe('boundsOf', () => {
  it('取中心点并四舍五入', () => {
    const nodes = parseTree(XML)
    expect(boundsOf(nodeAt(nodes, 1))).toEqual({
      left: 100,
      top: 200,
      right: 300,
      bottom: 400,
      cx: 200,
      cy: 300,
    })
  })

  it('负坐标与畸形串', () => {
    expect(boundsOf({ bounds: '[-10,-20][30,40]' } as never)).toMatchObject({ cx: 10, cy: 10 })
    expect(boundsOf({ bounds: 'garbage' } as never)).toBeNull()
  })
})

describe('parseSearch', () => {
  it('前缀决定字段，大小写不敏感', () => {
    expect(parseSearch('id:com.a:id/x')).toEqual({ field: 'id', term: 'com.a:id/x' })
    expect(parseSearch('res:  ok ')).toEqual({ field: 'id', term: 'ok' })
    expect(parseSearch('text:确定')).toEqual({ field: 'text', term: '确定' })
    expect(parseSearch('class:Button')).toEqual({ field: 'cls', term: 'button' })
    expect(parseSearch('任意词')).toEqual({ field: 'any', term: '任意词' })
  })
})

describe('matchesSearch', () => {
  const node = nodeAt(parseTree(XML), 1)

  it('无词全过；any 拼 类名+文本+描述+id', () => {
    expect(matchesSearch(node, { field: 'any', term: '' })).toBe(true)
    expect(matchesSearch(node, { field: 'any', term: '确定' })).toBe(true)
    expect(matchesSearch(node, { field: 'any', term: 'com.example:id/ok' })).toBe(true)
    expect(matchesSearch(node, { field: 'any', term: '缺席' })).toBe(false)
  })

  it('限定字段只查该字段', () => {
    expect(matchesSearch(node, { field: 'text', term: '确定' })).toBe(true)
    expect(matchesSearch(node, { field: 'text', term: 'button' })).toBe(false)
  })
})

describe('shortClass / isEditableClass', () => {
  it('取末段；无点类名原样', () => {
    expect(shortClass('android.widget.LinearLayout')).toBe('LinearLayout')
    expect(shortClass('View')).toBe('View')
    expect(shortClass('')).toBe('(node)')
  })

  it('EditText 及其子类算输入框', () => {
    expect(isEditableClass('android.widget.EditText')).toBe(true)
    expect(isEditableClass('android.widget.AutoCompleteTextView')).toBe(true)
    expect(isEditableClass('android.widget.TextView')).toBe(false)
  })
})
