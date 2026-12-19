/**
 * useLayoutStore × rollover 事件（2026-12-19，L3 换会话接线）
 * ------------------------------------------------------------------
 * 钉住：SSE 的 rollover 事件写进 store.rolloverNotice（页面消费后切到续接会话）；
 * rollover 到达后清掉 goal 的 auto_continue（不要再把下一轮发回旧会话）。
 */
import { afterEach, describe, expect, it, vi } from 'vitest'

const streamMock = vi.fn()

vi.mock('../lib/sse', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../lib/sse')>()
  return { ...actual, createChatStream: (...args: unknown[]) => streamMock(...args) }
})

import { useLayoutStore } from './useLayoutStore'

async function* stream(events: unknown[]) {
  for (const e of events) yield e
}

const NOTICE = {
  from_session_id: 's-old',
  to_session_id: 's-new',
  title: '续 · 会话',
  handoff_version: 1,
  deduped: false,
}

afterEach(() => {
  vi.clearAllMocks()
  useLayoutStore.setState({
    messages: [], streaming: false, activeSessionId: null, rolloverNotice: null,
    goal: null, pendingApproval: null, queued: [],
  })
})

describe('useLayoutStore · rollover 事件', () => {
  it('rollover 写入 rolloverNotice，流仍以 done 正常收尾', async () => {
    streamMock.mockReturnValue(stream([
      { type: 'chunk', text: '答复' },
      { type: 'rollover', rollover: NOTICE },
      { type: 'done' },
    ]))
    useLayoutStore.setState({ activeSessionId: 's-old' })
    await useLayoutStore.getState().sendMessage('继续')
    const st = useLayoutStore.getState()
    expect(st.rolloverNotice?.to_session_id).toBe('s-new')
    expect(st.streaming).toBe(false)
  })

  it('rollover 后不再自动续跑 goal 的 next_prompt（不会发回旧会话）', async () => {
    streamMock.mockReturnValue(stream([
      { type: 'goal', goal: { title: 'g' }, auto_continue: true, next_prompt: '下一轮' },
      { type: 'rollover', rollover: NOTICE },
      { type: 'done' },
    ]))
    useLayoutStore.setState({ activeSessionId: 's-old' })
    await useLayoutStore.getState().sendMessage('继续')
    expect(streamMock).toHaveBeenCalledTimes(1)
    expect(useLayoutStore.getState().rolloverNotice?.to_session_id).toBe('s-new')
  })

  it('setRolloverNotice 可清空（页面切换后消费掉）', () => {
    useLayoutStore.setState({ rolloverNotice: NOTICE })
    useLayoutStore.getState().setRolloverNotice(null)
    expect(useLayoutStore.getState().rolloverNotice).toBeNull()
  })

  it('rollover 在时 finally 不补发排队的下一条到旧会话', async () => {
    streamMock.mockReturnValue(stream([
      { type: 'chunk', text: '答复' },
      { type: 'rollover', rollover: NOTICE },
      { type: 'done' },
    ]))
    useLayoutStore.setState({
      activeSessionId: 's-old',
      queued: [{ id: 'q-1', text: '下一条', createdAt: 1 }],
    })
    await useLayoutStore.getState().sendMessage('继续')
    expect(streamMock).toHaveBeenCalledTimes(1)
  })
})