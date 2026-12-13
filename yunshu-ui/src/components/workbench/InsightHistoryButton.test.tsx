/**
 * InsightHistoryButton 契约测试（2026-12-12）
 * ----------------------------------------------------------
 * 三条契约：
 *   1. 关着不发请求；打开只打**历史**端点（不碰 /api/cp/insights?leaf= ⇒ 不消费抑制状态）；
 *   2. 有记录 ⇒ 列出时间 / 叶子中文名 / 文案；
 *   3. 没记录 ⇒ 空态明说（不说"加载失败"，也不假装有）。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent, cleanup, waitFor } from '@testing-library/react'
import InsightHistoryButton from './InsightHistoryButton'

const h = vi.hoisted(() => ({
  calls: [] as string[],
  resp: {} as Record<string, unknown>,
}))

vi.mock('@/lib/apiClient', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>()
  return {
    ...actual,
    request: vi.fn(async (url: string) => {
      h.calls.push(url)
      return h.resp
    }),
  }
})

vi.mock('../../workbench/hubNav', () => ({
  DEFAULT_NAV_KEY: 'session',
  findNavItem: (k: string) => (k === 'governance/board' ? { label: '治理看板' } : undefined),
  // navStore.jumpTo 写地址栏时要用；不然跳转会被 try/catch 吞成"只改内存态"
  searchForNavKey: (current: string, key: string) => {
    const p = new URLSearchParams(String(current || '').replace(/^\?/, ''))
    p.set('panel', key)
    return '?' + p.toString()
  },
}))

beforeEach(() => {
  h.calls = []
  h.resp = { ok: true, total: 0, items: [] }
})

afterEach(cleanup)

const TRIGGER = '观测摘要历史（最近 24 小时）'

describe('InsightHistoryButton', () => {
  it('关着不发请求；打开只打历史端点（不消费抑制状态）', async () => {
    render(<InsightHistoryButton />)
    expect(h.calls.length).toBe(0)
    fireEvent.click(screen.getByRole('button', { name: TRIGGER }))
    await waitFor(() => expect(h.calls.length).toBe(1))
    expect(h.calls[0]).toContain('/api/cp/insights/history')
    expect(h.calls[0]).toContain('hours=24')
    // 关键：绝不能顺手打 /api/cp/insights?leaf=…（那个会写抑制状态、把下一次提示吃掉）
    expect(h.calls.every((u) => !u.includes('/api/cp/insights?'))).toBe(true)
  })

  it('每条说清「叶子 › 页签」并能跳过去', async () => {
    h.resp = {
      ok: true,
      total: 1,
      items: [{
        ts: 1797088060.6, at: '2026-12-13T13:00:00', leaf: 'governance/board',
        panel: 'governance/board', tab: 'roi', link: '#/workbench?panel=governance%2Fboard&tab=roi',
        id: 'cost_daily_change', level: 'warn', text: '日成本上升 35%',
      }],
    }
    render(<InsightHistoryButton />)
    fireEvent.click(screen.getByRole('button', { name: TRIGGER }))
    const list = await screen.findByTestId('insight-history-list')
    expect(list.textContent).toContain('治理看板 › 成本 ROI')
    fireEvent.click(screen.getByRole('button', { name: '去看' }))
    const nav = (await import('../../workbench/navStore')).useWorkbenchNav
    expect(nav.getState().activeKey).toBe('governance/board')
    expect(nav.getState().jumpNonce).toBe(1)
  })

  it('有记录 ⇒ 列出时间 / 叶子中文名 / 文案', async () => {
    h.resp = {
      ok: true,
      total: 2,
      items: [
        { ts: 1797088060.6, at: '2026-12-12T23:07:40', leaf: 'governance/board',
          id: 'cost_legacy_calls', level: 'info', text: '今日有 2 条旧口径成本事件未计入账单' },
        { ts: 1797080000.0, at: '2026-12-12T20:53:20', leaf: 'governance/board',
          id: 'cost_daily_change', level: 'warn', text: '日成本较昨日上升 40%' },
      ],
    }
    render(<InsightHistoryButton />)
    fireEvent.click(screen.getByRole('button', { name: TRIGGER }))
    const list = await screen.findByTestId('insight-history-list')
    expect(list.textContent).toContain('旧口径成本事件')
    expect(list.textContent).toContain('治理看板')
    expect(list.textContent).toContain('12-12 23:07')
    expect(screen.getByText(/共 2 条/)).toBeTruthy()
    expect(screen.getByText('注意')).toBeTruthy()
  })

  it('没记录 ⇒ 空态明说（不是加载失败）', async () => {
    render(<InsightHistoryButton />)
    fireEvent.click(screen.getByRole('button', { name: TRIGGER }))
    const empty = await screen.findByTestId('insight-history-empty')
    expect(empty.textContent).toContain('没有观测摘要')
    expect(screen.queryByText(/读取失败/)).toBeNull()
  })

  it('再次打开会刷新（同一入口可反复看）', async () => {
    render(<InsightHistoryButton />)
    fireEvent.click(screen.getByRole('button', { name: TRIGGER }))
    await waitFor(() => expect(h.calls.length).toBe(1))
    fireEvent.click(screen.getByRole('button', { name: '关闭' }))
    fireEvent.click(screen.getByRole('button', { name: TRIGGER }))
    await waitFor(() => expect(h.calls.length).toBe(2))
  })
})
