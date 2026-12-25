/**
 * InterruptedTurnsCard 测试 —— P3 P1 中断会话「待决定」卡片
 * ------------------------------------------------------------------
 * 钉住：默认关（404 disabled）静默隐藏；列出候选并标出会话已删除/当前会话/崩溃循环；
 * 恢复先跑最近消息基线再 POST resume；崩溃循环须二次确认并带 confirm_crash_loop；
 * 丢弃须二次确认；动作失败显示错误且不清候选。
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { InterruptedTurnsCard } from './InterruptedTurnsCard'
import type { InterruptedTurn } from '@/lib/sessionApi'

function jsonResponse(body: unknown, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: { get: () => null },
    json: async () => body,
    text: async () => JSON.stringify(body),
  } as unknown as Response
}

const CANDIDATES: InterruptedTurn[] = [
  {
    session_id: 's1',
    turn_id: 't1',
    session_title: '部署会话',
    prompt_preview: '继续刚才的部署检查',
    started_at: '2026-12-25T10:00:00+00:00',
    session_exists: true,
    crash_loop: false,
    consecutive_interrupted: 1,
  },
  {
    session_id: 's2',
    turn_id: 't2',
    session_title: '已删会话',
    prompt_preview: '这条会话已删除',
    started_at: '2026-12-25T10:01:00+00:00',
    session_exists: false,
    crash_loop: false,
    consecutive_interrupted: 1,
  },
]

function installFetch(initial: InterruptedTurn[] = CANDIDATES) {
  let items = [...initial]
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const method = (init?.method ?? 'GET').toUpperCase()
    if (url === '/api/sessions/interrupted' && method === 'GET') {
      return jsonResponse({ ok: true, count: items.length, sessions: items, enabled: true })
    }
    if (url.startsWith('/api/sessions/s1/messages')) {
      return jsonResponse([{ role: 'user', content: '继续刚才的部署检查', timestamp: '2026-12-25T10:00:00+00:00' }])
    }
    if (url.startsWith('/api/sessions/s2/messages')) {
      return jsonResponse([{ role: 'user', content: '这条会话已删除' }])
    }
    if (url === '/api/sessions/s1/resume' && method === 'POST') {
      items = items.filter((x) => x.turn_id !== 't1')
      return jsonResponse({ ok: true, session_id: 's1', turn_id: 't1',
        resumed_from: 't1', new_turn_id: 'n1', already: false, status: 'resuming', started: true }, 202)
    }
    if (url === '/api/sessions/s1/dismiss' && method === 'POST') {
      items = items.filter((x) => x.turn_id !== 't1')
      return jsonResponse({ ok: true, session_id: 's1', turn_id: 't1',
        status: 'dismissed', already: false })
    }
    return jsonResponse({})
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

describe('InterruptedTurnsCard · 待决定卡片', () => {
  it('默认关（404 disabled）时静默不渲染', async () => {
    const fetchMock = vi.fn(async () =>
      jsonResponse({ ok: false, code: 'disabled', error: '未启用' }, 404))
    vi.stubGlobal('fetch', fetchMock)
    const { container } = render(<InterruptedTurnsCard />)
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(container.firstChild).toBeNull())
    expect(screen.queryByTestId('interrupted-turns-card')).toBeNull()
  })

  it('列出候选：已删除会话禁用恢复、当前会话有标记', async () => {
    installFetch()
    render(<InterruptedTurnsCard activeSessionId="s2" />)
    const card = await screen.findByTestId('interrupted-turns-card')
    expect(card.textContent).toContain('部署会话')
    expect(card.textContent).toContain('已删会话')
    expect(card.textContent).toContain('继续刚才的部署检查')
    expect(card.textContent).toContain('当前会话')
    expect(card.textContent).toContain('会话已删除')
    expect((screen.getByTestId('interrupted-resume-t1') as HTMLButtonElement).disabled).toBe(false)
    expect((screen.getByTestId('interrupted-resume-t2') as HTMLButtonElement).disabled).toBe(true)
    expect(screen.getByTestId('interrupted-dismiss-t1')).toBeTruthy()
  })

  it('恢复：先读消息基线，再 POST resume，成功后切会话', async () => {
    const fetchMock = installFetch()
    const onResumed = vi.fn()
    render(<InterruptedTurnsCard onResumed={onResumed} />)
    await screen.findByTestId('interrupted-turns-card')
    fireEvent.click(screen.getByTestId('interrupted-resume-t1'))
    await waitFor(() => {
      const call = fetchMock.mock.calls.find(([u, i]) =>
        String(u) === '/api/sessions/s1/resume' && (i?.method ?? 'GET') === 'POST')
      expect(call).toBeTruthy()
      expect(JSON.parse(String(call?.[1]?.body))).toEqual({ turn_id: 't1' })
    })
    expect(onResumed).toHaveBeenCalledWith('s1')
    await waitFor(() => expect(screen.queryByTestId('interrupted-resume-t1')).toBeNull())
  })

  it('崩溃循环：第一次点击只展开确认，确认后才带 confirm_crash_loop 恢复', async () => {
    const loop: InterruptedTurn[] = [{
      ...CANDIDATES[0], crash_loop: true, consecutive_interrupted: 2,
    }]
    const fetchMock = installFetch(loop)
    const onResumed = vi.fn()
    render(<InterruptedTurnsCard onResumed={onResumed} />)
    await screen.findByTestId('interrupted-turns-card')
    expect(screen.getByText(/连续中断 2 次/)).toBeTruthy()
    fireEvent.click(screen.getByTestId('interrupted-resume-t1'))
    await screen.findByTestId('interrupted-confirm-resume-t1')
    expect(fetchMock.mock.calls.some(([u]) => String(u) === '/api/sessions/s1/resume')).toBe(false)
    fireEvent.click(screen.getByTestId('interrupted-confirm-resume-t1'))
    await waitFor(() => {
      const call = fetchMock.mock.calls.find(([u, i]) =>
        String(u) === '/api/sessions/s1/resume' && (i?.method ?? 'GET') === 'POST')
      expect(call).toBeTruthy()
      expect(JSON.parse(String(call?.[1]?.body))).toEqual({
        turn_id: 't1', confirm_crash_loop: true,
      })
    })
    expect(onResumed).toHaveBeenCalledWith('s1')
  })

  it('丢弃：二次确认后 POST dismiss 并移除候选', async () => {
    const fetchMock = installFetch()
    render(<InterruptedTurnsCard />)
    await screen.findByTestId('interrupted-turns-card')
    fireEvent.click(screen.getByTestId('interrupted-dismiss-t1'))
    await screen.findByTestId('interrupted-confirm-dismiss-t1')
    expect(fetchMock.mock.calls.some(([u]) => String(u) === '/api/sessions/s1/dismiss')).toBe(false)
    fireEvent.click(screen.getByTestId('interrupted-confirm-dismiss-t1'))
    await waitFor(() => {
      const call = fetchMock.mock.calls.find(([u, i]) =>
        String(u) === '/api/sessions/s1/dismiss' && (i?.method ?? 'GET') === 'POST')
      expect(call).toBeTruthy()
      expect(JSON.parse(String(call?.[1]?.body))).toEqual({ turn_id: 't1' })
    })
    await waitFor(() => expect(screen.queryByTestId('interrupted-resume-t1')).toBeNull())
  })

  it('恢复失败：显示后端错误且候选保留', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const method = (init?.method ?? 'GET').toUpperCase()
      if (url === '/api/sessions/interrupted') {
        return jsonResponse({ ok: true, count: 1, sessions: [CANDIDATES[0]], enabled: true })
      }
      if (url.startsWith('/api/sessions/s1/messages')) {
        return jsonResponse([{ role: 'user', content: '继续' }])
      }
      if (url === '/api/sessions/s1/resume' && method === 'POST') {
        return jsonResponse({ ok: false, code: 'crash_loop_confirm_required',
          error: '该会话已连续中断 2 次；再次恢复必须传 confirm_crash_loop=true' }, 409)
      }
      return jsonResponse({})
    })
    vi.stubGlobal('fetch', fetchMock)
    render(<InterruptedTurnsCard />)
    await screen.findByTestId('interrupted-turns-card')
    fireEvent.click(screen.getByTestId('interrupted-resume-t1'))
    await waitFor(() => expect(screen.getByText(/连续中断 2 次/)).toBeTruthy())
    expect(screen.getByTestId('interrupted-resume-t1')).toBeTruthy()
  })
})
