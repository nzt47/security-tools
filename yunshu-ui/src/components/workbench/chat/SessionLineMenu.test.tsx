/**
 * SessionLineMenu 测试（2026-12-12）
 * ----------------------------------------------------------
 * 三件事：
 *   1. 默认显示「跟随全局」，下拉里标出全局激活主线；
 *   2. 选择一条线 → PUT /api/sessions/<id>/line {line} 并回调；
 *   3. 会话已开始（messageCount>0）→ 选项禁用并写明原因（不静默禁用）。
 */
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest'
import { render, screen, waitFor, cleanup, fireEvent } from '@testing-library/react'
import { SessionLineMenu } from './SessionLineMenu'

const h = vi.hoisted(() => ({
  lines: [] as any[],
  active: '',
  /** 取数记录：这个端点是**裸 JSON**，必须打 /api/agent-lines 且走 request（不走信封解析） */
  calls: [] as string[],
  setLine: vi.fn(async () => ({ ok: true, line: null as string | null })),
}))

// 【为什么 mock 传输层而不是解析器】上一版 mock 了 getEnvelope 本身 ⇒ 把"标签对不上"
// 这件事整个盖住了：组件用信封解析、后端发裸 JSON，用例却照绿（真机才炸）。
// 现在只替换 apiClient.request（传输），返回值就是后端真实形态的裸 JSON；
// 组件若改回 getEnvelope，会走真的 fetch ⇒ 用例直接红。
vi.mock('@/lib/apiClient', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>()
  return {
    ...actual,
    request: vi.fn(async (url: string) => {
      h.calls.push(url)
      return { ok: true, active: h.active, lines: h.lines }
    }),
  }
})

vi.mock('../../../lib/sessionApi', () => ({
  sessionApi: { setLine: (...args: unknown[]) => h.setLine(...(args as [])) },
}))

beforeEach(() => {
  h.calls = []
  h.active = 'engineering'
  h.lines = [
    { id: 'engineering', name: '工程', max_tools: 26, context_window_tokens: 65536, topics: ['general', 'ops'] },
    { id: 'netops', name: '网络运维', max_tools: 24, context_window_tokens: 49152, topics: ['general', 'ops'] },
  ]
  h.setLine.mockClear()
})

afterEach(cleanup)

describe('SessionLineMenu · 会话主线', () => {
  it('默认「跟随全局」，下拉标出全局激活主线', async () => {
    render(<SessionLineMenu sessionId="sess-1" line={null} messageCount={0} />)
    const btn = screen.getByRole('button', { name: '主线：跟随全局' })
    expect(btn).toBeTruthy()
    // 2026-12-18：顶栏/会话任务按钮都对齐右坞 Tabs pill xs。
    // toolbar 用 py-1 + text-micro（实际 25px 高）而不是定高 h-7/h-6。
    expect(btn.className).toContain('text-micro')
    expect(btn.className).toContain('h-[25px]')
    expect(btn.className).not.toContain('h-6')
    expect(btn.className).not.toContain('h-7')
    fireEvent.click(btn)
    expect(await screen.findByText(/全局激活主线/)).toBeTruthy()
    // 端点必须按裸 JSON 取（/api/agent-lines），且**只**打一次
    expect(h.calls).toEqual(['/api/agent-lines'])
    // 全局激活主线在头部，列表里也有同名行 ⇒ 用 getAllByText 断言「至少出现」
    expect(screen.getAllByText('engineering').length).toBeGreaterThan(0)
  })

  it('选择一条线 → PUT 并回调', async () => {
    const onChanged = vi.fn()
    render(<SessionLineMenu sessionId="sess-1" line={null} messageCount={0} onChanged={onChanged} />)
    fireEvent.click(screen.getByRole('button', { name: '主线：跟随全局' }))
    fireEvent.click(await screen.findByText('netops'))
    await waitFor(() => expect(h.setLine).toHaveBeenCalledWith('sess-1', 'netops'))
    await waitFor(() => expect(onChanged).toHaveBeenCalledWith('netops'))
  })

  it('会话已开始 → 选项禁用并写明原因', async () => {
    render(<SessionLineMenu sessionId="sess-1" line="engineering" messageCount={3} />)
    fireEvent.click(screen.getByRole('button', { name: '主线：engineering' }))
    expect(await screen.findByText(/会话已开始，主线只读/)).toBeTruthy()
    const item = screen.getByText('netops').closest('button') as HTMLButtonElement
    expect(item.disabled).toBe(true)
  })
})
