/**
 * RefreshHint —— 「刷新中」小徽条（2026-11-30）
 * ------------------------------------------------------------------
 * 为什么值得一条契约：它是"刷新时不卸载内容"的标记。工具集 / 工作流 / 开关中心
 * 点开关会重载数据，若用整块 Loading 占位就会把内容卸载 ⇒ 滚动容器高度塌成 0 ⇒
 * 浏览器把 scrollTop 夹到 0（用户看到"页面自己跳回顶部"）。这条徽条必须
 * **不占位**且对读屏可见（role=status）。
 */
import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'

import { RefreshHint } from './ui'

afterEach(cleanup)

describe('RefreshHint', () => {
  it('渲染为不占位的状态徽条（role=status + 文案 + testid）', () => {
    render(<RefreshHint />)
    const el = screen.getByTestId('refresh-hint')
    expect(el).toBeTruthy()
    expect(el.getAttribute('role')).toBe('status')
    expect(el.textContent).toContain('刷新中')
    // 不能是整块占位（那正是被修掉的形态）
    expect(el.className).not.toContain('py-12')
  })

  it('文案可覆盖', () => {
    render(<RefreshHint text="重新读取中…" />)
    expect(screen.getByTestId('refresh-hint').textContent).toContain('重新读取中')
  })
})
