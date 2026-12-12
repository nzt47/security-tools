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
  setLine: vi.fn(async () => ({ ok: true, line: null as string | null })),
}))

vi.mock('@/api/envelope', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>()
  return {
    ...actual,
    getEnvelope: vi.fn(async () => ({ ok: true, active: h.active, lines: h.lines })),
  }
})

vi.mock('../../../lib/sessionApi', () => ({
  sessionApi: { setLine: (...args: unknown[]) => h.setLine(...(args as [])) },
}))

beforeEach(() => {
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
    fireEvent.click(btn)
    expect(await screen.findByText(/全局激活主线/)).toBeTruthy()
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
