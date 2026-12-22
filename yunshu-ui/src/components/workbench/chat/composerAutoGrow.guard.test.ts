/**
 * 守卫：工作台输入框必须能随内容自动增高（2026-12-22 Owner 反馈「不像 DSH 那样随内容扩高」）
 * ------------------------------------------------------------------
 * 根因：2026-12-22 输入框改一体式 .wb-composer 后，.wb-input 留着 `flex: 1`；
 *   .wb-composer 是纵向 flex 容器，flex-basis: 0% 会盖掉 MessageInput 用 JS 写在
 *   textarea 上的内联 height ⇒ 永远只有一行（scrollHeight 再大也不长）。
 * 规则（读 src/styles/workbench.css）：
 *   - .wb-input 不得声明 flex / flex-basis / height（高度由 MessageInput 的 useEffect 写内联样式）；
 *   - .wb-input 保留 overflow-y:auto + resize:none（超过 320px 封顶后才出滚动条）；
 *   - .wb-composer 保持纵向 flex 容器（textarea 在上、工具条在下）。
 * 反例：把 `flex: 1` 加回去 ⇒ 本守卫红。
 */
import { describe, expect, it } from 'vitest'
import { existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'

function findSrc(): string {
  let dir = process.cwd()
  for (let i = 0; i < 4; i += 1) {
    const candidate = join(dir, 'src')
    if (existsSync(join(candidate, 'components', 'ui'))) return candidate
    dir = join(dir, '..')
  }
  throw new Error('找不到 src 目录（守卫需要在 yunshu-ui 下运行）')
}

function blockOf(css: string, selector: string): string | null {
  const idx = css.indexOf(selector + ' {')
  if (idx < 0) return null
  const start = css.indexOf('{', idx)
  let depth = 0
  for (let i = start; i < css.length; i += 1) {
    if (css[i] === '{') depth += 1
    else if (css[i] === '}') {
      depth -= 1
      if (depth === 0) return css.slice(start + 1, i)
    }
  }
  return null
}

/** 返回违规项：.wb-input 不得有盖掉内联高度的 flex/height 声明 */
export function violations(css: string): string[] {
  const out: string[] = []
  const input = blockOf(css, '.wb-input')
  if (input === null) return ['.wb-input 缺少规则块']
  for (const line of input.split('\n')) {
    const decl = line.trim()
    if (/^(flex|flex-basis|height)\s*:/.test(decl)) out.push('.wb-input 声明了 ' + decl)
  }
  if (!/overflow-y\s*:\s*auto/.test(input)) out.push('.wb-input 缺 overflow-y:auto（封顶后才出滚动条）')
  if (!/resize\s*:\s*none/.test(input)) out.push('.wb-input 缺 resize:none')
  const composer = blockOf(css, '.wb-composer')
  if (composer === null) out.push('.wb-composer 缺少规则块')
  else if (!/flex-direction\s*:\s*column/.test(composer)) out.push('.wb-composer 不是纵向 flex 容器')
  return out
}

describe('输入框自动增高守卫', () => {
  it('workbench.css 的 .wb-input 不用 flex/height 盖掉 JS 内联高度', () => {
    const css = readFileSync(join(findSrc(), 'styles', 'workbench.css'), 'utf-8')
    const bad = violations(css)
    expect(bad, '\n' + bad.join('\n')).toEqual([])
  })

  it('合成反例：flex: 1 会被判违规（守卫不能永远绿）', () => {
    const badCss = '.wb-composer { flex-direction: column; } .wb-input { flex: 1; resize: none; overflow-y: auto; }'
    expect(violations(badCss).length).toBeGreaterThan(0)
  })
})
