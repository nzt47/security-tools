/**
 * 守卫：JSX 文本节点不解析 markdown —— 成对星号会连星号一起上屏（2026-12-11 扩到全仓 src）
 *
 * 背景：同一个叶子（分身与带走）两轮踩到；2026-12-10 先把守卫装在 workshop，
 * 2026-12-11 清完全仓 37 处后把范围扩到 src（守卫随清理同批扩，不先打基线放过已有违规）。
 *
 * 口径：要强调就用 <strong>…</strong>（或中文「」/改句），不许在 JSX 文本或面向用户的字符串里写 **…**。
 *
 * 为什么用 TypeScript AST 而不是「剥注释再找 **」：JSX/TSX 里模板字符串与插值嵌套会让朴素状态机错位，
 * 把 JSDoc 注释里的 ** 当成上屏文案（实测 24 条误报）。AST 只给字符串字面量、模板片段、JSX 文本节点，
 * 注释天然不在其中；正则字面量与文件名 glob 也不会被当作文案。
 *
 * 不该报的：单星号 / 三星号（脱敏占位 '***'）——只认「成对且有内容」的 **…**。
 */
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import ts from 'typescript'

import { describe, expect, it } from 'vitest'

const SRC_ROOT = join(process.cwd(), 'src')
const BT = String.fromCharCode(96)

/** 成对星号：**内容**（内容里不能再有 *，也不跨行）—— '***' 与 '**' 不算 */
const PAIR = /\*\*([^*\n]+)\*\*/g

function walk(dir: string): string[] {
  const out: string[] = []
  for (const name of readdirSync(dir)) {
    const p = join(dir, name)
    if (statSync(p).isDirectory()) out.push(...walk(p))
    else out.push(p)
  }
  return out
}

/** 返回会原样上屏的成对星号命中（"行号: 片段"）；导出以便用合成反例证明守卫会红 */
export function literalBoldHits(source: string, fileName = 'x.tsx'): string[] {
  const sf = ts.createSourceFile(
    fileName,
    source,
    ts.ScriptTarget.Latest,
    true,
    fileName.endsWith('.tsx') ? ts.ScriptKind.TSX : ts.ScriptKind.TS,
  )
  const hits: string[] = []
  const visit = (node: ts.Node) => {
    const visible =
      ts.isJsxText(node) ||
      ts.isStringLiteral(node) ||
      ts.isNoSubstitutionTemplateLiteral(node) ||
      ts.isTemplateHead(node) ||
      ts.isTemplateMiddle(node) ||
      ts.isTemplateTail(node)
    if (visible) {
      const text = node.getText(sf)
      PAIR.lastIndex = 0
      const m = PAIR.exec(text)
      if (m) {
        const { line } = sf.getLineAndCharacterOfPosition(node.getStart(sf))
        hits.push(line + 1 + ': ' + m[0])
      }
    }
    ts.forEachChild(node, visit)
  }
  visit(sf)
  return hits
}

describe('JSX 星号守卫（全仓 src）', () => {
  it('JSX 文本 / 字符串里的成对星号会原样上屏（要强调用 <strong>）', () => {
    const offenders: string[] = []
    for (const file of walk(SRC_ROOT)) {
      if (!/\.tsx?$/.test(file) || file.includes('.test.')) continue
      const hits = literalBoldHits(readFileSync(file, 'utf8'), file)
      for (const hit of hits) offenders.push(relative(SRC_ROOT, file).replace(/\\/g, '/') + ' :: ' + hit)
    }
    expect(offenders, '这些星号会原样上屏（JSX 不解析 markdown）').toEqual([])
  })

  it('合成反例必须判红（证明守卫不是恒绿）', () => {
    expect(literalBoldHits('const a = <p>这是**重点**</p>')).toHaveLength(1)
    expect(literalBoldHits("const hint = '会**自动探测**配置根'")).toHaveLength(1)
    expect(literalBoldHits('<p>{' + BT + '模板里的**重点**' + BT + '}</p>')).toHaveLength(1)
    expect(literalBoldHits('<Input placeholder="填**必填**项" />')).toHaveLength(1)
  })

  it('注释里的星号不算（注释不上屏）', () => {
    expect(literalBoldHits('{/* 注释里的**重点** */}\nconst a = 1')).toHaveLength(0)
    expect(literalBoldHits('/** 文档注释 **重点** */\nconst b = 2')).toHaveLength(0)
    expect(literalBoldHits('// 行注释 **重点**\nconst c = 3')).toHaveLength(0)
  })

  it('脱敏占位与正则里不是 markdown', () => {
    expect(literalBoldHits("const mask = '***'")).toHaveLength(0)
    expect(literalBoldHits('const p = /a\\*\\*b/')).toHaveLength(0)
    expect(literalBoldHits("const g = 'src/**/*.ts'")).toHaveLength(0)
  })

  it('已用 <strong> 的写法不报', () => {
    expect(literalBoldHits('<p>这是<strong>重点</strong></p>')).toHaveLength(0)
  })
})
