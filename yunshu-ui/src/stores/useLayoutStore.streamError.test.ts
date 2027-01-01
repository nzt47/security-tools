/**
 * useLayoutStore · 流式请求失败（含 409 session_busy）：错误文案落到消息正文并标 error。
 * 2027-01-01 任务台账 Phase 3：同会话串行 busy 提示（设计 §4.4）。
 */
import { afterEach, describe, expect, it, vi } from 'vitest'

const streamMock = vi.fn()

vi.mock('../lib/sse', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../lib/sse')>()
  return { ...actual, createChatStream: (...args: unknown[]) => streamMock(...args) }
})

import { useLayoutStore } from './useLayoutStore'

const tick = () => new Promise((r) => setTimeout(r, 0))
const st = () => useLayoutStore.getState()

afterEach(async () => {
  st().stopStreaming()
  await tick()
  vi.clearAllMocks()
  useLayoutStore.setState({
    messages: [], thinking: [], streaming: false, activeStreamId: null,
    activeSessionId: 's1', queued: [], pendingAsk: null, presented: null, changes: null,
  })
})

describe('useLayoutStore · 流请求失败', () => {
  it('409 session_busy：错误文案（含 task_id 与取消指引）写进消息正文并标 error', async () => {
    streamMock.mockImplementationOnce(() => (async function* () {
      yield { type: 'chunk', text: '' }
      throw new Error('同会话已有运行中的任务（任务 t_busy123），请等待完成，或到「会话任务」页取消后再发送（HTTP 409）')
    })())
    await st().sendMessage('忙时发')
    const m = st().messages.find((x) => x.role === 'assistant')!
    expect(m.status).toBe('error')
    expect(m.content).toContain('t_busy123')
    expect(m.content).toContain('会话任务')
    expect(st().streaming).toBe(false)
    expect(st().activeStreamId).toBeNull()
  })
})
