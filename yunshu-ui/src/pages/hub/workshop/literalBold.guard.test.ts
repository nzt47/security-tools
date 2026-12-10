/**
 * 守卫：JSX 文本节点不解析 markdown —— 成对星号会连星号一起上屏（2026-12-10 P3 收口）
 *
 * 背景：同一个叶子（分身与带走）两轮都踩到。上一轮 aee274488 修了「主线」下拉里的
 * **只会减少** / **零交集**（改成 <strong>），本轮又清掉 7 处（组装台 5 + 分身列表 2）。
 * 根因不是手滑：JSX 文本不是 markdown 渲染器，写惯了 markdown 的人（包括我）会一直写。
 *
 * 口径：要强调就用 <strong>…</strong>（或中文「」），不许在 JSX 文本/面向用户的字符串里写 **…**。
 *
 * 覆盖范围：src/pages/hub/workshop（"分身与带走"叶子）。两次事故都在这里；
 * 全仓扫会牵出大量历史文案（帮助组件等），那是另一件事，不在这里假装已清完。
 *
 * 局限：剥注释用的是小状态机（块注释 / 行注释），字符串字面量**不剥离**——因为
 * 面向用户的提示文案就写在字符串里，那些同样会上屏，必须一起管。
 * 若将来出现非 UI 的字符串真的需要 **（如 glob），请换写法或扩展本守卫，别直接放过。
 */
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'

import { describe, expect, it } from 'vitest'

const WORKSHOP_ROOT = join(process.cwd(), 'src', 'pages', 'hub', 'workshop')

/** 剥注释但保留换行（行号要对得上）；字符串字面量原样保留 */
function stripComments(src: string): string {
  let out = ''
  let i = 0
  let inBlock = false
  let inLine = false
  let quote: string | null = null
  while (i < src.length) {
    const c = src[i]
    const n = src[i + 1]
    if (inBlock) {
      if (c === '*' && n === '/') { inBlock = false; i += 2; continue }
      if (c === '\n') out += '\n'
      i++
      continue
    }
    if (inLine) {
      if (c === '\n') { inLine = false; out += '\n' }
      i++
      continue
    }
    if (quote) {
      out += c
      if (c === '\\') { out += src[i + 1] ?? ''; i += 2; continue }
      if (c === quote) quote = null
      i++
      continue
    }
    if (c === '/' && n === '*') { inBlock = true; i += 2; continue }
    if (c === '/' && n === '/') { inLine = true; i += 2; continue }
    if (c === '"' || c === "'" || c === '`') { quote = c; out += c; i++; continue }
    out += c
    i++
  }
  return out
}

/** 返回命中行（"行号: 原文"）；导出以便用合成反例证明守卫会红 */
export function literalBoldInSource(src: string): string[] {
  const out: string[] = []
  stripComments(src).split('\n').forEach((line, idx) => {
    if (line.includes('**')) out.push(idx + 1 + ': ' + line.trim())
  })
  return out
}

function walk(dir: string): string[] {
  const out: string[] = []
  for (const name of readdirSync(dir)) {
    const p = join(dir, name)
    if (statSync(p).isDirectory()) out.push(...walk(p))
    else out.push(p)
  }
  return out
}

describe('JSX 星号守卫（分身与带走）', () => {
  it('JSX 文本/提示文案里不许出现 markdown 星号（要强调用 <strong>）', () => {
    const offenders: string[] = []
    for (const file of walk(WORKSHOP_ROOT)) {
      if (!/\.tsx?$/.test(file) || file.includes('.test.')) continue
      const src = readFileSync(file, 'utf8')
      for (const hit of literalBoldInSource(src)) {
        offenders.push(relative(WORKSHOP_ROOT, file).replace(/\\/g, '/') + ' :: ' + hit)
      }
    }
    expect(offenders, '这些星号会原样上屏（JSX 不解析 markdown）').toEqual([])
  })

  it('合成反例必须判红（证明守卫不是恒绿）', () => {
    expect(literalBoldInSource('  <p>这是**重点**</p>')).toHaveLength(1)
    // 字符串里的提示文案同样会上屏 ⇒ 也要抓
    expect(literalBoldInSource("const hint = '会**自动探测**配置根'")).toHaveLength(1)
  })

  it('注释里的星号不算（不上屏）', () => {
    expect(literalBoldInSource('{/* 注释里的**重点** */}\nconst a = 1')).toHaveLength(0)
    expect(literalBoldInSource('/** 文档注释 **重点** */\nconst b = 2')).toHaveLength(0)
    expect(literalBoldInSource('// 行注释 **重点**\nconst c = 3')).toHaveLength(0)
  })

  it('已用 <strong> 的写法不报', () => {
    expect(literalBoldInSource('<p>这是<strong>重点</strong></p>')).toHaveLength(0)
  })
})
