/**
 * 守卫：WorkbenchChatPage 不得静态 import navStore（2027-01-02 生产白屏事故）
 * ------------------------------------------------------------------
 * 【为什么需要】hubNav.tsx 静态 import WorkbenchChatPage（首屏叶子），navStore 又 import hubNav。
 * 本页若再静态 import navStore 就形成循环依赖；生产打包产物里 navStore 的
 * DEFAULT_NAV_KEY 求值成 undefined ⇒ ContentPanel 的 activeKey.startsWith 抛
 * TypeError ⇒ React 根节点空白（云枢“打不开”）。Vitest/tsc 因 ESM 求值顺序不复现，
 * 只有打包产物暴露；所以用源码守卫钉死：只许点击时动态 import('./navStore')。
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

describe('workbench 会话页导入守卫', () => {
  it('WorkbenchChatPage 不静态 import navStore（否则生产打包白屏）', () => {
    const src = readFileSync(join(findSrc(), 'workbench', 'WorkbenchChatPage.tsx'), 'utf-8')
    expect(src).not.toMatch(/^\s*import\s+[^;]*from\s+['"][^'"]*navStore['"]/m)
    expect(src).toMatch(/import\(['"][^'"]*navStore['"]\)/)
  })
})