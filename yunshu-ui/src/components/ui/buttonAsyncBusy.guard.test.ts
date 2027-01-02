/**
 * 守卫：按钮异步动作必须可被 Button 原语自动接管（2027-01-02 Owner 要求）
 * ------------------------------------------------------------------
 * 【为什么需要】Owner 报下载反应慢、连点下了几个之后要求「云枢其他按钮也要有进行中状态和防连点锁」。
 * 原语 Button 现在自动等待 onClick 返回的 Promise（pending → 禁用 + spinner + aria-busy；同步 ref 锁挡连点）。
 * 若调用方写 onClick={() => void fn()}，Promise 被 void 吞掉，原语拿不到 → 按钮永远不进入 pending，等于退回旧行为。
 * 所以来源层守卫：
 *   R1 src 下全部非测试 .tsx 禁止 onClick 箭头直接 void / 块体开头 void；
 *   R2 Button.tsx 必须保留同步 ref 锁 + Promise then 检测 + aria-busy/data-busy + spinner 条件。
 */
import { describe, expect, it } from 'vitest'
import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs'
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

function walk(dir: string, out: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name)
    let st
    try { st = statSync(p) } catch { continue }
    if (st.isDirectory()) walk(p, out)
    else if (/\.tsx$/.test(name) && !/\.test\.tsx$/.test(name)) out.push(p)
  }
  return out
}

describe('Button 异步动作守卫', () => {
  it('R1 调用方不得用 void 吞掉 onClick 返回的 Promise', () => {
    const offenders: string[] = []
    for (const file of walk(findSrc())) {
      const lines = readFileSync(file, 'utf-8').split(/\r?\n/)
      lines.forEach((line, i) => {
        if (/onClick=\{\s*\([^)]*\)\s*=>\s*void\s/.test(line) || /onClick=\{\s*\([^)]*\)\s*=>\s*\{\s*void\s/.test(line)) {
          offenders.push(`${file.replace(findSrc() + '\\', '')}:${i + 1}: ${line.trim().slice(0, 120)}`)
        }
      })
    }
    expect(offenders).toEqual([])
  })

  it('R2 Button 原语保留自动 pending + 同步 ref 锁 + 反馈属性', () => {
    const src = readFileSync(join(findSrc(), 'components', 'ui', 'Button.tsx'), 'utf-8')
    expect(src).toMatch(/pendingRef\.current/)
    expect(src).toMatch(/typeof\s*\(ret as PromiseLike<unknown>\)\.then\s*===\s*'function'/)
    expect(src).toMatch(/aria-busy=/)
    expect(src).toMatch(/data-busy=/)
    expect(src).toMatch(/pending && !ownSpinner/)
  })
})
