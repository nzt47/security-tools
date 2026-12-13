/**
 * InsightBanner 契约测试（2026-12-12）
 * ----------------------------------------------------------
 * 三条契约：
 *   1. 有 items 才渲染；空/失败 ⇒ 不渲染（不占位）；
 *   2. 每条都显示 level 语义与「依据」；展开后能看到 basis 的键值；
 *   3. 不在 INSIGHT_LEAVES 的叶子不发请求（省一次调用）。
 */
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest'
import { render, screen, waitFor, cleanup, fireEvent } from '@testing-library/react'
import { InsightBanner } from './InsightBanner'

const h = vi.hoisted(() => ({
  items: [] as any[],
  calls: [] as string[],
}))

vi.mock('@/lib/apiClient', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>()
  return {
    ...actual,
    request: vi.fn(async (url: string) => {
      h.calls.push(url)
      return { ok: true, items: h.items }
    }),
  }
})

beforeEach(() => {
  h.items = []
  h.calls = []
})

afterEach(cleanup)

describe('InsightBanner', () => {
  it('有摘要才渲染，并显示「去看」与「依据」', async () => {
    h.items = [{
      id: 'cost_daily_change', level: 'warn', kind: 'fact',
      text: '日成本 ¥2.0000，较昨日上升 100%（阈值 30%）',
      basis: { source: 'events/cost_daily_view', window: '今日 vs 昨日' },
      link: '#/workbench?panel=governance/board&tab=roi',
    }]
    render(<InsightBanner leaf="governance/board" />)
    expect(await screen.findByTestId('insight-banner')).toBeTruthy()
    expect(screen.getByText(/日成本/)).toBeTruthy()
    expect(screen.getByText('去看')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /依据/ }))
    expect(await screen.findByTestId('insight-basis-cost_daily_change').then((el) => el.textContent)).toContain('source=events/cost_daily_view')
  })

  it('说清是哪个叶子的哪个 TAB，并能跳过去', async () => {
    h.items = [{
      id: 'x', level: 'warn', kind: 'fact', text: '日成本上升 35%',
      panel: 'governance/board', tab: 'roi',
      link: '#/workbench?panel=governance%2Fboard&tab=roi',
    }]
    const onJump = vi.fn()
    render(<InsightBanner leaf="governance/board" onJump={onJump} />)
    const chip = await screen.findByTestId('insight-target-x')
    expect(chip.textContent).toContain('治理看板')
    expect(chip.textContent).toContain('成本 ROI')
    fireEvent.click(screen.getByRole('button', { name: '去看' }))
    expect(onJump).toHaveBeenCalledWith('governance/board', 'roi')
  })

  it('没有 onJump 时「去看」退化成普通链接（不在路由里也能看）', async () => {
    h.items = [{
      id: 'y', level: 'info', text: '一句话',
      link: '#/workbench?panel=governance%2Fboard&tab=roi',
    }]
    render(<InsightBanner leaf="governance/board" />)
    expect(await screen.findByText('去看')).toBeTruthy()
  })

  it('没有摘要 ⇒ 什么都不渲染', async () => {
    render(<InsightBanner leaf="panorama/health" />)
    await waitFor(() => expect(h.calls.length).toBe(1))
    expect(screen.queryByTestId('insight-banner')).toBeNull()
  })

  it('不在观测组的叶子不发请求', async () => {
    render(<InsightBanner leaf="session" />)
    expect(h.calls.length).toBe(0)
  })
})
