/**
 * 回放中心 —— 5 条端点 + 2026-12-02 改版守卫
 * 锁：
 *   · 列表+统计并发；元数据/数据**都进抽屉**（不再渲染到页面底部，避免点了看不到）；
 *   · 数据取原始文本、预览截断（大 JSON 不卡主线程），全文可复制/下载；
 *   · 清理必须先 dry_run 预览、再勾确认才能执行；预览走 dry_run=true、执行走 false；
 *   · 页头是 PageHeader（h1 + text-title）；联机帮助可打开。
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

const api = vi.hoisted(() => ({ hubGet: vi.fn(), hubPost: vi.fn() }))
vi.mock('../components/ui', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  hubGet: api.hubGet,
  hubPost: api.hubPost,
}))

import ReplayCenter, { PREVIEW_MAX_CHARS } from './index'

const fetchMock = vi.fn(async (_url: string) => ({
  ok: true,
  status: 200,
  text: async () => '[{"type":4,"data":"x"}]',
}))

afterEach(() => {
  cleanup()
  api.hubGet.mockReset()
  api.hubPost.mockReset()
  fetchMock.mockClear()
  vi.unstubAllGlobals()
})

function installFetch(text = '[{"type":4,"data":"x"}]') {
  fetchMock.mockImplementation(async () => ({ ok: true, status: 200, text: async () => text }))
  vi.stubGlobal('fetch', fetchMock)
}

function gets() {
  api.hubGet.mockImplementation(async (url: string) => {
    if (url.startsWith('/api/replay/list')) {
      return { ok: true, total: 1, records: [{ replay_id: 'r1', url: '/chat', created_at: '2026-10-18 05:00', size_bytes: 2048 }] }
    }
    if (url === '/api/replay/stats') return { ok: true, stats: { window_hours: 24, fully_correlated: 0, with_trace_id: 1 } }
    if (url === '/api/replay/r1') return { ok: true, record: { replay_id: 'r1', event_count: 12 } }
    return {}
  })
}

describe('ReplayCenter', () => {
  it('列表与统计并发拉取', async () => {
    gets()
    render(<ReplayCenter />)
    // 默认窗口 24h ⇒ 带 start_time/end_time（后端两者都给才走范围查询）
    await waitFor(() => expect(api.hubGet).toHaveBeenCalledWith(expect.stringContaining('/api/replay/list?limit=20&start_time=')))
    await waitFor(() => expect(api.hubGet).toHaveBeenCalledWith('/api/replay/stats'))
    expect(await screen.findByText('r1')).toBeTruthy()
    expect(screen.getByText('2 KB')).toBeTruthy()
  })

  it('时间范围可切：7 天窗口重新拉取（带新的 start/end），全部则不带时间参数', async () => {
    gets()
    render(<ReplayCenter />)
    await screen.findByText('r1')
    const boardCalls = () => api.hubGet.mock.calls.map((c) => String(c[0])).filter((u) => u.startsWith('/api/replay/list'))
    expect(boardCalls().at(-1)).toContain('start_time=')

    fireEvent.change(screen.getByLabelText('回放时间范围'), { target: { value: '7d' } })
    await waitFor(() => expect(boardCalls().at(-1)).toContain('/api/replay/list?limit=20&start_time='))

    fireEvent.change(screen.getByLabelText('回放时间范围'), { target: { value: 'all' } })
    // 「全部」= 1970→现在 的显式范围（后端不带参数时是"最近 24h"，不能拿来当全部）
    await waitFor(() => expect(boardCalls().at(-1)).toContain('start_time=1970-01-01'))
  })

  it('元数据与数据都进右侧抽屉（不再渲染到页面底部）', async () => {
    gets()
    installFetch()
    render(<ReplayCenter />)
    await screen.findByText('r1')

    // 元数据：抽屉 + 元数据 Tab
    fireEvent.click(screen.getByRole('button', { name: '回放元数据 r1' }))
    await waitFor(() => expect(api.hubGet).toHaveBeenCalledWith('/api/replay/r1'))
    const drawer = await screen.findByTestId('replay-drawer')
    expect(drawer.textContent).toContain('r1')
    expect(await screen.findByTestId('replay-meta')).toBeTruthy()

    // 同抽屉切到「数据」：取原始文本（不是 hubGet）
    fireEvent.click(screen.getByRole('tab', { name: '数据' }))
    expect(await screen.findByTestId('replay-data')).toBeTruthy()
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith('/api/replay/r1/data', expect.anything()))
  })

  it('数据按钮直接打开抽屉的数据页', async () => {
    gets()
    installFetch('{"a":1}')
    render(<ReplayCenter />)
    await screen.findByText('r1')
    fireEvent.click(screen.getByRole('button', { name: '回放数据 r1' }))
    expect(await screen.findByTestId('replay-data')).toBeTruthy()
    expect(screen.getByTestId('replay-data').textContent).toBe('{"a":1}')
  })

  it('大数据只渲染前 N 字符，并明确标注截断（防卡死）', async () => {
    gets()
    installFetch('x'.repeat(PREVIEW_MAX_CHARS + 5000))
    render(<ReplayCenter />)
    await screen.findByText('r1')
    fireEvent.click(screen.getByRole('button', { name: '回放数据 r1' }))

    expect(await screen.findByTestId('replay-data-truncated')).toBeTruthy()
    const pre = screen.getByTestId('replay-data')
    expect(pre.textContent?.length).toBe(PREVIEW_MAX_CHARS)
    // 全文动作仍在
    expect(screen.getByRole('button', { name: /复制全文/ })).toBeTruthy()
    expect(screen.getByRole('button', { name: /下载 JSON/ })).toBeTruthy()
  })

  it('清理：必须先预览（dry_run=true）再确认执行（false）', async () => {
    gets()
    api.hubPost.mockImplementation(async (_url: string, body: { dry_run?: boolean }) =>
      body?.dry_run
        ? { ok: true, dry_run: true, days: 30, count: 2, bytes: 4096, records: [{ replay_id: 'old-1', timestamp: '2026-01-01', size_bytes: 2048 }, { replay_id: 'old-2', timestamp: '2026-01-02', size_bytes: 2048 }] }
        : { ok: true, dry_run: false, cleaned: 2, days: 30 })
    render(<ReplayCenter />)
    await screen.findByText('r1')

    fireEvent.click(screen.getByRole('button', { name: '打开清理过期回放' }))
    const execute = await screen.findByTestId('replay-cleanup-execute') as HTMLButtonElement
    expect(execute.disabled).toBe(true)

    fireEvent.click(screen.getByRole('button', { name: '预览清理回放' }))
    await waitFor(() => expect(api.hubPost).toHaveBeenCalledWith('/api/replay/cleanup', { days: 30, dry_run: true }))
    const result = await screen.findByTestId('replay-cleanup-preview-result')
    expect(result.textContent).toContain('将删除')
    expect(result.textContent).toContain('2')
    // 没勾确认前，执行仍然不可点
    expect(execute.disabled).toBe(true)

    fireEvent.click(screen.getByLabelText('确认清理回放'))
    await waitFor(() => expect(execute.disabled).toBe(false))
    fireEvent.click(execute)
    await waitFor(() => expect(api.hubPost).toHaveBeenCalledWith('/api/replay/cleanup', { days: 30, dry_run: false }))
  })

  it('页头是 PageHeader：h1 + text-title（不再手拼 h2，真机曾比其他叶子小一号）', async () => {
    gets()
    const { container } = render(<ReplayCenter />)
    await screen.findByText('r1')
    const h1 = container.querySelector('h1')
    expect(h1?.textContent).toBe('回放中心')
    expect(h1?.className).toContain('text-title')
    const dup = [...container.querySelectorAll('h2')].filter((e) => e.textContent?.trim() === '回放中心')
    expect(dup).toHaveLength(0)
  })

  it('联机帮助：说明它是什么、三个按钮、清理流程与隐私边界', async () => {
    gets()
    render(<ReplayCenter />)
    await screen.findByText('r1')
    fireEvent.click(screen.getByRole('button', { name: '回放中心帮助' }))
    const body = await screen.findByTestId('replay-help-body')
    expect(body.textContent).toContain('它是什么、谁写进来的')
    expect(body.textContent).toContain('三个按钮：条件与效果')
    expect(body.textContent).toContain('操作流程')
    expect(body.textContent).toContain('隐私与边界')
  })
})
