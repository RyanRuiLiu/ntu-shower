/**
 * 网页标记契约（fitness function，Building Evolutionary Architectures：项目特定的
 * 结构规则以脚本检查执行——"architecture rules are only real if they are enforced"）。
 *
 * 工具能查的已交给行业标准工具：类型与 URL 对账由 vue-tsc + schema.d.ts 生成链承担，
 * CSS 令牌纪律由 stylelint 承担。本文件只留这些工具表达不了或表达后更晦涩的
 * **标记语义契约**——每条都对应一次真实事故或设计决策：
 *
 * - 内联样式：静态样式只能落在样式表；运行时几何（适配尺寸、坐标、菜单位置）只能
 *   写 CSS 自定义属性（--*），由样式表 var() 消费——布局规则仍只有 CSS 一处。
 * - 表格动作列：必须带表头并以 col-actions 收窄，且不固定（sticky 会盖住数据列）。
 * - 按钮组件体系：动作按钮复用 .btn；按组件登记的非动作按钮单列。
 * - 表格时刻：历史记录一律带年份（fmtFullDateTime）。
 * - 设备名与学号：跨视图同义，只允许 composables/useDeviceCells 一份实现。
 */

import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'

const SRC = join(__dirname, '')
const ALLOWED_BUTTON_CLASSES = [
  'btn',
  'tab',
  'choice-item',
  'crumb',
  'ctx-item',
  'detail-card',
  'node-toggle',
  'toast-close',
  'badge-water',
  'props-tap',
]

function* sources(ext: string): Generator<{ file: string; text: string }> {
  for (const entry of readdirSync(SRC, { recursive: true, encoding: 'utf-8' })) {
    const file = entry.replaceAll('\\', '/')
    if (!file.endsWith(ext)) continue
    const full = join(SRC, entry)
    if (!statSync(full).isFile()) continue
    if (file.endsWith('.test.ts') || file.startsWith('api/')) continue
    yield { file, text: readFileSync(full, 'utf-8') }
  }
}

/** 全部源码（含测试与 api 目录），用于"谁在消费谁"的对账。 */
function* allSources(exts: string[]): Generator<{ file: string; text: string }> {
  for (const entry of readdirSync(SRC, { recursive: true, encoding: 'utf-8' })) {
    const file = entry.replaceAll('\\', '/')
    if (!exts.some((ext) => file.endsWith(ext))) continue
    const full = join(SRC, entry)
    if (!statSync(full).isFile()) continue
    yield { file, text: readFileSync(full, 'utf-8') }
  }
}

/** 生产源码：测试与被测模块同名，生成物由生成器负责，不适用手写注释契约。 */
function* productionSources(exts: string[]): Generator<{ file: string; text: string }> {
  for (const source of allSources(exts)) {
    if (source.file.endsWith('.test.ts') || source.file === 'api/schema.d.ts') continue
    yield source
  }
}

/** 跳过空行与导入后的首个语句行号；模块头必须出现在它之前。 */
function firstStatementIndex(lines: string[]): number {
  let index = 0
  let inImport = false
  for (; index < lines.length; index += 1) {
    const line = lines[index]?.trim() ?? ''
    if (!line) continue
    if (inImport) {
      if (line.includes("from '") || line.includes('from "')) inImport = false
      continue
    }
    if (line.startsWith('import ')) {
      if (!line.includes(" from '") && !line.includes(' from "')) inImport = true
      continue
    }
    break
  }
  return index
}

describe('内联样式契约', () => {
  it('模板不得写静态 style 属性', () => {
    const offenders: string[] = []
    for (const { file, text } of sources('.vue')) {
      if (/(?<![!\w:])style="/.test(text)) offenders.push(file)
    }
    expect(offenders).toEqual([])
  })

  it('脚本不得直接写样式属性；setProperty 仅用于自定义属性', () => {
    const offenders: string[] = []
    for (const { file, text } of sources('.vue')) {
      for (const m of text.matchAll(/\.style\.(?!setProperty\()/g))
        offenders.push(`${file} @${m.index}`)
      for (const m of text.matchAll(/\.style\.setProperty\(\s*['"](?!--)/g))
        offenders.push(`${file} @${m.index}`)
    }
    for (const { file, text } of sources('.ts')) {
      for (const m of text.matchAll(/\.style\.(?!setProperty\()/g))
        offenders.push(`${file} @${m.index}`)
      for (const m of text.matchAll(/\.style\.setProperty\(\s*['"](?!--)/g))
        offenders.push(`${file} @${m.index}`)
    }
    expect(offenders).toEqual([])
  })

  it('模板 :style 绑定只写自定义属性', () => {
    const offenders: string[] = []
    for (const { file, text } of sources('.vue')) {
      // 单行绑定：取引号内对象键；多行对象在 computed 里，键名出现在模板行内
      for (const line of text.split('\n')) {
        if (!line.includes(':style=')) continue
        for (const key of line.matchAll(/(?:^|[{,])\s*(['"]?)([a-zA-Z-]+)\1\s*:/g)) {
          const keyName = key[2]
          if (keyName && !keyName.startsWith('--')) offenders.push(`${file}: ${keyName}`)
        }
      }
    }
    expect(offenders).toEqual([])
  })
})

describe('表格标记契约', () => {
  it('动作列必须带表头并收窄', () => {
    const offenders: string[] = []
    for (const { file, text } of sources('.vue')) {
      if (!text.includes('<table')) continue
      if (/<th>\s*<\/th>/.test(text)) offenders.push(`${file}: 空表头`)
      if (/<th>操作<\/th>/.test(text)) offenders.push(`${file}: 操作列未加 col-actions`)
    }
    expect(offenders).toEqual([])
  })

  it('动作列不固定覆盖数据列', () => {
    const offenders: string[] = []
    for (const { file, text } of sources('.css')) {
      for (const m of text.matchAll(/([^{}]*\.col-actions[^{}]*)\{([^}]*)\}/g)) {
        const selector = m[1] ?? ''
        const block = m[2] ?? ''
        if (block.includes('sticky')) offenders.push(`${file}: ${selector.trim()}`)
      }
    }
    expect(offenders).toEqual([])
  })

  it('表格时刻一律带年份', () => {
    const offenders: string[] = []
    for (const { file, text } of sources('.vue')) {
      if (!text.includes('<table')) continue
      if (/fmtDateTime\(/.test(text)) offenders.push(file)
    }
    expect(offenders).toEqual([])
  })
})

describe('组件体系契约', () => {
  it('按钮只能用 .btn 体系或登记的非动作组件类', () => {
    const offenders: string[] = []
    for (const { file, text } of sources('.vue')) {
      for (const m of text.matchAll(/<button\b[^>]*?>/g)) {
        const tag = m[0]
        const cls = /class="([^"]*)"/.exec(tag)?.[1] ?? ''
        if (!ALLOWED_BUTTON_CLASSES.some((name) => cls.split(' ').includes(name))) {
          offenders.push(`${file}: ${tag.slice(0, 80)}`)
        }
      }
    }
    expect(offenders).toEqual([])
  })

  it('设备名与学号只有 composables/useDeviceCells 一份实现', () => {
    const offenders: string[] = []
    for (const { file, text } of sources('.vue')) {
      if (
        /\bfunction deviceCell\b|\bconst deviceCell\b|\bfunction deviceName\b|\bconst deviceName\b/.test(
          text,
        )
      ) {
        offenders.push(`${file}: 本地重定义设备单元格`)
      }
      if (/mono\([^)\n]*\bcert_no\b/.test(text)) offenders.push(`${file}: 学号请用 codeCell`)
    }
    for (const { file, text } of sources('.ts')) {
      if (file.replace(/\\/g, '/').includes('composables/useDeviceCells')) continue
      if (
        /\bfunction deviceCell\b|\bconst deviceCell\b|\bfunction deviceName\b|\bconst deviceName\b/.test(
          text,
        )
      ) {
        offenders.push(`${file}: 本地重定义设备单元格`)
      }
    }
    expect(offenders).toEqual([])
  })
})

describe('数据面契约', () => {
  it('api 门面的每个方法都有消费方', () => {
    const apiText = readFileSync(join(SRC, 'api/index.ts'), 'utf-8')
    const defined = [...apiText.matchAll(/^  async (\w+)\(/gm)]
      .map((match) => match[1])
      .filter((name): name is string => name !== undefined)
    const used = new Set<string>()
    for (const { file, text } of allSources(['.ts', '.vue'])) {
      if (file.startsWith('api/')) continue
      for (const match of text.matchAll(/\bapi\.(\w+)\(/g)) {
        const name = match[1]
        if (name) used.add(name)
      }
    }
    expect(defined.filter((name) => !used.has(name))).toEqual([])
  })

  it('视图不得绕过 api 门面直接出网', () => {
    const offenders: string[] = []
    for (const { file, text } of allSources(['.vue'])) {
      if (/\bclient\.(GET|POST|PUT|PATCH|DELETE)\(/.test(text) || /\bfetch\(/.test(text)) {
        offenders.push(file)
      }
    }
    expect(offenders).toEqual([])
  })
})

describe('跨模块一致性约束', () => {
  it('错误一律经 problemText 出「失败 · 」口径，禁止裸 error.message 直出', () => {
    const offenders: string[] = []
    for (const { file, text } of sources('.vue')) {
      if (/error instanceof Error \? error\.message/.test(text)) offenders.push(file)
    }
    for (const { file, text } of sources('.ts')) {
      if (file.includes('shared/outcome')) continue
      if (/error instanceof Error \? error\.message/.test(text)) offenders.push(file)
    }
    expect(offenders).toEqual([])
  })

  it('看板按 ScheduledAction.job 分组（字段改名时前端漏改的表现是四个任务段永远为空）', () => {
    const board = readFileSync(join(SRC, 'features/overview/components/JobsBoard.vue'), 'utf-8')
    expect(board).toContain('row.job')
    expect(board).not.toContain('row.task')
  })
})

describe('注释契约', () => {
  it('手写模块在首个非导入语句前必须有 JSDoc', () => {
    const offenders: string[] = []
    for (const { file, text } of productionSources(['.ts', '.vue'])) {
      const script = file.endsWith('.vue')
        ? /<script setup[^>]*>([\s\S]*?)<\/script>/.exec(text)
        : null
      if (file.endsWith('.vue') && !script) {
        offenders.push(`${file}: 缺少 <script setup>`)
        continue
      }
      const lines = (file.endsWith('.vue') ? (script?.[1] ?? '') : text).split(/\r?\n/)
      const index = firstStatementIndex(lines)
      if (index >= lines.length) continue
      const before = lines.slice(0, index).join('\n')
      const firstLine = lines[index]?.trim() ?? ''
      if (!before.includes('/**') && !firstLine.startsWith('/**')) offenders.push(file)
    }
    expect(offenders).toEqual([])
  })

  it('eslint-disable 指令必须带 -- 理由', () => {
    const offenders: string[] = []
    for (const { file, text } of productionSources(['.ts', '.vue'])) {
      for (const [index, line] of text.split(/\r?\n/).entries()) {
        const match = /eslint-disable(?:-next-line|-line)?\b(.*)$/.exec(line)
        if (!match) continue
        const tail = (match[1] ?? '').replace(/-->\s*$/, '').replace(/\*\/\s*$/, '')
        if (!/--\s*\S/.test(tail)) offenders.push(`${file}:${index + 1}`)
      }
    }
    expect(offenders).toEqual([])
  })

  it('注释不得画字符框', () => {
    const offenders: string[] = []
    for (const { file, text } of productionSources(['.ts', '.vue', '.css'])) {
      for (const [index, line] of text.split(/\r?\n/).entries()) {
        if (/^\s*(?:\/\/|\/\*)\s*[*=#~_-]{3,}/.test(line)) offenders.push(`${file}:${index + 1}`)
      }
    }
    expect(offenders).toEqual([])
  })

  it('不得保留注释掉的代码', () => {
    const statement =
      /^\s*\/\/\s*(?:import|export|const|let|var|function|class|if|for|while|return|throw|try|catch|switch|case|break|continue)\b/
    const tag = /^\s*\/\/\s*<\/?[a-zA-Z][^>]*>/
    const offenders: string[] = []
    for (const { file, text } of productionSources(['.ts', '.vue'])) {
      for (const [index, line] of text.split(/\r?\n/).entries()) {
        if (statement.test(line) || tag.test(line)) offenders.push(`${file}:${index + 1}`)
      }
    }
    expect(offenders).toEqual([])
  })

  it('注释不得包含 TODO、FIXME、XXX', () => {
    const terms = /\b(todo|fixme|xxx)\b/i
    const offenders: string[] = []
    for (const { file, text } of productionSources(['.vue'])) {
      for (const match of text.matchAll(/<!--[\s\S]*?-->/g)) {
        if (terms.test(match[0])) offenders.push(file)
      }
    }
    for (const { file, text } of productionSources(['.css'])) {
      for (const match of text.matchAll(/\/\*[\s\S]*?\*\//g)) {
        if (terms.test(match[0])) offenders.push(file)
      }
    }
    expect(offenders).toEqual([])
  })
})
