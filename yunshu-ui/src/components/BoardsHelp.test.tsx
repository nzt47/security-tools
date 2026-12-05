/**
 * 看板联机帮助契约（2026-12-05）
 * ------------------------------------------------------------------
 * 为什么要测：这是「说明性文档 + 联机帮助」这条规范在治理/业务看板上的落点。
 * 契约三点：
 *   ① 治理看板：五个只读页签一个不少，且明确回答"为什么不和业务看板合并"；
 *   ② 业务看板：两个页签 + 「三个仪表盘不是同一份数据」的口径（最容易混的地方）；
 *   ③ 两个弹窗都给出文档位置（`docs/ui/看板说明_治理与业务.md`），保证"帮助与文档同源"。
 */
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'

import BoardsHelp from './BoardsHelp'

afterEach(cleanup)

function bodyText(): string {
  return document.body.textContent ?? ''
}

describe('BoardsHelp', () => {
  it('治理看板：五个页签 + 合并评估 + 文档位置', () => {
    render(<BoardsHelp open onClose={() => {}} board="governance" />)
    const text = bodyText()
    for (const tab of ['消化流水线', '能力地图', '成本 ROI', '自愈事故', '路由覆盖']) {
      expect(text, `缺页签说明：${tab}`).toContain(tab)
    }
    expect(text).toContain('页签里的页签')
    expect(text).toContain('docs/ui/看板说明_治理与业务.md')
  })

  it('业务看板：两个页签 + 三个仪表盘区分 + 文档位置', () => {
    render(<BoardsHelp open onClose={() => {}} board="business" />)
    const text = bodyText()
    expect(text).toContain('业务指标')
    expect(text).toContain('系统仪表盘')
    expect(text).toContain('不是同一份数据')
    expect(text).toContain('Prometheus')
    expect(text).toContain('docs/ui/看板说明_治理与业务.md')
  })

  it('关闭时不渲染（open=false 直接返回 null）', () => {
    render(<BoardsHelp open={false} onClose={() => {}} board="governance" />)
    expect(screen.queryByTestId('governance-board-help')).toBeNull()
  })
})
