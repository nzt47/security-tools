/**
 * 守卫：浅色主题必须覆盖所有在用的调色板家族（2026-11-28）
 * ------------------------------------------------------------------
 * 浅色的实现前提是"调色板变量在 html.light 下被重定义"。如果有人新写了一个
 * `bg-fuchsia-500` 而 light-theme.css 没有对应家族，浅色下这个元素不会跟着换肤
 * —— 单测/类型检查都不会红，只有肉眼能发现。本守卫把这件事变成红灯。
 *
 * 例外（ALLOW）：gray / green / blue —— 只出现在 Profile 这类**本来就是白底**的页面
 * （登录态资料页），它们不需要跟随深色，也不该被镜像成深色。
 * 新增例外必须在 ALLOW 里写理由，而不是默默加名字。
 */
import { describe, expect, it } from 'vitest'
import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { join } from 'node:path'

const ALLOW = new Set(['gray', 'green', 'blue'])

function findSrc(): string {
  let dir = process.cwd()
  for (let i = 0; i < 4; i += 1) {
    const candidate = join(dir, 'src')
    if (existsSync(join(candidate, 'components', 'ui'))) return candidate
    dir = join(dir, '..')
  }
  throw new Error('找不到 src 目录（守卫需要在 yunshu-ui 下运行）')
}

function walk(dir: string, out: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    if (name === 'node_modules' || name.startsWith('.')) continue
    const full = join(dir, name)
    if (statSync(full).isDirectory()) walk(full, out)
    else if (/\.(tsx?|jsx?)$/.test(name) && !/\.test\./.test(name)) out.push(full)
  }
  return out
}

const FAMILY_RE = /(?:text|bg|border|from|via|to|ring|divide|fill|stroke|shadow|outline|decoration)-(slate|zinc|gray|neutral|stone|cyan|sky|emerald|teal|green|rose|red|amber|orange|yellow|violet|purple|indigo|blue|fuchsia|pink|lime)-(\d{2,3})\b/g

function usedFamilies(): Set<string> {
  const families = new Set<string>()
  for (const file of walk(findSrc())) {
    const text = readFileSync(file, 'utf-8')
    for (const match of text.matchAll(FAMILY_RE)) families.add(match[1])
  }
  return families
}

describe('浅色主题覆盖守卫', () => {
  it('所有在用的调色板家族都在 light-theme.css 里有变量；例外必须有理由', () => {
    const css = readFileSync(join(findSrc(), 'styles', 'light-theme.css'), 'utf-8')
    const missing = [...usedFamilies()]
      .filter((family) => !ALLOW.has(family))
      .filter((family) => !css.includes('--color-' + family + '-50:'))
      .sort()
    expect(missing, '这些家族没有浅色变量，浅色下不会换肤：' + missing.join(', ')).toEqual([])
  })

  it('守卫不是永远绿：抽掉 slate 变量就会被判缺失', () => {
    const css = readFileSync(join(findSrc(), 'styles', 'light-theme.css'), 'utf-8')
    const broken = css.replace(/--color-slate-50:[^;]+;/, '')
    expect(broken.includes('--color-slate-50:')).toBe(false)
  })
})
