/**
 * 守卫：<Button> 不许再写静态 title（2026-12-05，B5 迁移之后）
 *
 * 背景：819 个 Button 里 87 个走原生 title、732 个走词典/自定义气泡，同一类图标按钮
 * 出现两种延迟与样式；纯图标按钮的可访问名只靠 title，读屏/触屏拿不到。
 * 2026-12-05 把**静态** title 全量迁到 hint，并给纯图标按钮补 aria-label。
 *
 * 现在这条守卫拦回退：src 下 <Button> 开标签里出现 `title="字面量"` 且没有 `disabled` ⇒ 红。
 *
 * 两条例外（都不是"忘了迁移"）：
 *  1. **禁用态**：自定义气泡在 disabled 元素上不触发（浏览器不发指针事件），
 *     原生 title 仍显示 ⇒ "为什么点不了"必须走 title；
 *  2. **动态** `title={表达式}`：表达式无法可靠判断是否与可见文案重复，本轮未迁；
 *     逐处迁移时按 docs/ui/封装规范.md §3·壹 的三条判。
 */
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'

import { describe, expect, it } from 'vitest'

const SRC_ROOT = join(process.cwd(), 'src')

/** 从 start 起扫描一个 JSX 开标签，返回结束下标（含 '>'）；找不到返回 -1 */
function scanTag(src: string, start: number): number {
  let i = start
  let depth = 0
  let quote: string | null = null
  while (i < src.length) {
    const ch = src[i]
    if (quote) {
      if (ch === '\\') { i += 2; continue }
      if (ch === quote) quote = null
      i += 1
      continue
    }
    if (ch === '"' || ch === "'") { quote = ch; i += 1; continue }
    if (ch === '{') { depth += 1; i += 1; continue }
    if (ch === '}') { depth -= 1; i += 1; continue }
    if (ch === '>' && depth === 0) return i + 1
    i += 1
  }
  return -1
}

/** 返回「启用态却带静态 title」的 Button 开标签（导出以便用合成反例证明守卫会红） */
export function enabledButtonsWithStaticTitle(src: string): string[] {
  const out: string[] = []
  for (const m of src.matchAll(/<Button(?=[\s>/])/g)) {
    const start = m.index ?? 0
    const end = scanTag(src, start)
    if (end < 0) continue
    const tag = src.slice(start, end)
    if (/\bdisabled\b/.test(tag)) continue          // 例外①：禁用态保留原生 title
    if (!/\stitle="[^"]*"/.test(tag)) continue       // 动态 title={...} 不算（例外②）
    out.push(tag.replace(/\s+/g, ' '))
  }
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

describe('按钮提示守卫（title → hint）', () => {
  it('启用态按钮不许写静态 title（应改用 hint；纯图标按钮同时补 aria-label）', () => {
    const offenders: string[] = []
    for (const file of walk(SRC_ROOT)) {
      if (!file.endsWith('.tsx') || file.includes('.test.')) continue
      const src = readFileSync(file, 'utf8')
      for (const tag of enabledButtonsWithStaticTitle(src)) {
        offenders.push(relative(SRC_ROOT, file).replace(/\\/g, '/') + ' :: ' + tag.slice(0, 160))
      }
    }
    expect(offenders, '这些按钮还在用原生 title 气泡：改成 hint（纯图标再加 aria-label）').toEqual([])
  })

  it('合成反例必须判红（证明守卫不是恒绿）', () => {
    expect(enabledButtonsWithStaticTitle('<Button title="保存">保存</Button>')).toHaveLength(1)
    // 多行 + 箭头函数属性里的 '>' 不能被当成标签结束
    expect(enabledButtonsWithStaticTitle('<Button\n  onClick={() => save()}\n  title="保存"\n>保存</Button>')).toHaveLength(1)
    // 例外①：禁用态
    expect(enabledButtonsWithStaticTitle('<Button disabled title="先选会话">保存</Button>')).toHaveLength(0)
    // 例外②：动态 title
    expect(enabledButtonsWithStaticTitle('<Button title={paused ? \'恢复\' : \'暂停\'}>x</Button>')).toHaveLength(0)
    // 已迁移的写法
    expect(enabledButtonsWithStaticTitle('<Button hint="保存" aria-label="保存">保存</Button>')).toHaveLength(0)
  })
})
