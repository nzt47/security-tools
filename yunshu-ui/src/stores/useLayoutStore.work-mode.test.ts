/**
 * useLayoutStore × 工作模式（自动）driver（2026-12-27 Owner QuickNote #149）
 * ------------------------------------------------------------------
 * 钉住：work_mode 事件的 auto_continue 在本轮结束后用同一条 sendMessage 续跑；
 * 无 auto_continue 不续跑；goal 与 work_mode 同时续跑时 goal 优先（只发一轮）；
 * 切换会话清空 workMode。
 */
import { afterEach, describe, expect, it, vi } from 'vitest'

const streamMock = vi.fn()

vi.mock('../lib/sse', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../lib/sse')>()
  return { ...actual, createChatStream: (...args: unknown[]) => streamMock(...args) }
})

import { useLayoutStore } from './useLayoutStore'
import type { WorkModeState } from '../lib/sse'

function workMode(over: Partial<WorkModeState> = {}): WorkModeState {
  return {
    session_id: 's1',
    mode: 'auto',
    round: 1,
    max_rounds: 32,
    ...over,
  }
}

async function* stream(events: unknown[]) {
  for (const e of events) yield e
}

const tick = () => new Promise((r) => setTimeout(r, 0))

afterEach(() => {
  vi.clearAllMocks()
  useLayoutStore.setState({ goal: null, plan: null, workMode: null, messages: [], streaming: false, activeSessionId: null })
})

describe('useLayoutStore · 工作模式自动 driver', () => {
  it('auto_continue ⇒ 本轮结束后自动用 next_prompt 再发一轮', async () => {
    streamMock
      .mockReturnValueOnce(stream([
        { type: 'work_mode', work_mode: workMode({ auto_continue: true, next_prompt: '【自动模式 · 续跑】继续' }) },
        { type: 'done' },
      ]))
      .mockReturnValueOnce(stream([{ type: 'done' }]))
    useLayoutStore.setState({ activeSessionId: 's1' })
    await useLayoutStore.getState().sendMessage('开始自动')
    await tick()
    await tick()
    expect(streamMock).toHaveBeenCalledTimes(2)
    expect(String(streamMock.mock.calls[1][0])).toContain('自动模式 · 续跑')
    expect(useLayoutStore.getState().workMode?.round).toBe(1)
  })

  it('没有 auto_continue 不自动续跑（tasks_completed）', async () => {
    streamMock.mockReturnValueOnce(stream([
      { type: 'work_mode', work_mode: workMode({ stop_reason: 'tasks_completed', auto_continue: false }) },
      { type: 'done' },
    ]))
    useLayoutStore.setState({ activeSessionId: 's1' })
    await useLayoutStore.getState().sendMessage('做完了')
    await tick()
    expect(streamMock).toHaveBeenCalledTimes(1)
    expect(useLayoutStore.getState().workMode?.stop_reason).toBe('tasks_completed')
  })

  it('goal 与 work_mode 同时带续跑时 goal 优先（只续一轮）', async () => {
    streamMock
      .mockReturnValueOnce(stream([
        { type: 'goal', goal: { session_id: 's1', goal_id: 'g1', title: '目标', acceptance: [], state: 'active', round: 1, max_rounds: 5 }, auto_continue: true, next_prompt: '继续推进目标' },
        { type: 'work_mode', work_mode: workMode({ auto_continue: true, next_prompt: '自动续跑提示' }) },
        { type: 'done' },
      ]))
      .mockReturnValueOnce(stream([{ type: 'done' }]))
    useLayoutStore.setState({ activeSessionId: 's1' })
    await useLayoutStore.getState().sendMessage('开始')
    await tick()
    await tick()
    expect(streamMock).toHaveBeenCalledTimes(2)
    expect(String(streamMock.mock.calls[1][0])).toContain('继续推进目标')
  })

  it('切换会话清空 workMode', () => {
    useLayoutStore.setState({ activeSessionId: 's1', workMode: workMode() })
    useLayoutStore.getState().setActiveSession('s2')
    expect(useLayoutStore.getState().workMode).toBeNull()
  })
})
