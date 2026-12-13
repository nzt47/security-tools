/**
 * useLayoutStore · 繁忙时的发送（队列 / 插话 / 停止不补发）—— 2026-12-13
 * ------------------------------------------------------------------
 * 钉住四条：
 *  1. 繁忙时 sendMessage 进队列（老实排队，不并发生成）；
 *  2. 本轮正常结束后按顺序补发**队首一条**，其余留在队列里等下一轮；
 *  3. 插话 = 中止本轮 + 立刻发（已生成的半截内容保留在对话里）；
 *  4. 「停止生成」后**不自动补发**（否则 Stop 看起来没生效），队列保留等用户决定。
 */
import { afterEach, describe, expect, it, vi } from 'vitest'

const streamMock = vi.fn()

vi.mock('../lib/sse', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../lib/sse')>()
  return { ...actual, createChatStream: (...args: unknown[]) => streamMock(...args) }
})

import { useLayoutStore } from './useLayoutStore'

type Factory = (text: string, signal: AbortSignal) => AsyncIterable<Record<string, unknown>>

/** 放完事件就挂住，直到 abort（模拟真实 fetch 被 AbortController 打断） */
const hang: Factory = (_text, signal) => (async function* () {
  yield { type: 'chunk', text: '半截' }
  await new Promise<void>((resolve, reject) => {
    const onAbort = () => reject(new DOMException('Aborted', 'AbortError'))
    if (signal.aborted) return onAbort()
    signal.addEventListener('abort', onAbort, { once: true })
    setTimeout(resolve, 5000)
  })
})()

/** 一次跑完 */
const quick: Factory = (_text, _signal) => (async function* () {
  yield { type: 'chunk', text: '好' }
  yield { type: 'done' }
})()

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

describe('useLayoutStore · 繁忙时发送', () => {
  it('繁忙时进队列，不并发生成', async () => {
    streamMock.mockImplementationOnce(hang)
    const first = st().sendMessage('第一轮')
    await tick()
    await st().sendMessage('补一句')
    expect(streamMock).toHaveBeenCalledTimes(1)
    expect(st().queued.map((q) => q.text)).toEqual(['补一句'])
    st().stopStreaming()
    await first
  })

  it('本轮结束后补发队首；其余留到下一轮', async () => {
    streamMock.mockImplementationOnce(quick)
    streamMock.mockImplementationOnce(hang)
    const first = st().sendMessage('第一轮')
    st().queueMessage('排队1')
    st().queueMessage('排队2')
    await first
    await tick()
    expect(streamMock).toHaveBeenCalledTimes(2)
    expect(String(streamMock.mock.calls[1][0])).toBe('排队1')
    expect(st().queued.map((q) => q.text)).toEqual(['排队2'])
    expect(st().streaming).toBe(true)      // 排队1 正在跑（hang）
  })

  it('插话：中止本轮并立刻发送，已生成的半截内容保留', async () => {
    streamMock.mockImplementationOnce(hang)
    streamMock.mockImplementationOnce(quick)
    const first = st().sendMessage('第一轮')
    await tick()
    expect(st().streaming).toBe(true)
    st().steerMessage('插话内容')
    await first
    await tick()
    expect(streamMock).toHaveBeenCalledTimes(2)
    expect(String(streamMock.mock.calls[1][0])).toBe('插话内容')
    const contents = st().messages.map((m) => m.content).join('|')
    expect(contents).toContain('半截')          // 被中止的半截不删
    expect(contents).toContain('插话内容')
    expect(st().queued).toHaveLength(0)
  })

  it('停止生成后不自动补发，队列保留', async () => {
    streamMock.mockImplementationOnce(hang)
    const first = st().sendMessage('第一轮')
    await tick()
    st().queueMessage('排队1')
    st().stopStreaming()
    await first
    await tick()
    expect(streamMock).toHaveBeenCalledTimes(1)
    expect(st().queued.map((q) => q.text)).toEqual(['排队1'])
    expect(st().streaming).toBe(false)
  })

  it('插话某条排队消息：它排到队首并立刻发出', async () => {
    streamMock.mockImplementationOnce(hang)
    streamMock.mockImplementationOnce(hang)   // 排队2 插话后开跑（挂住，便于断言语义）
    const first = st().sendMessage('第一轮')
    await tick()
    st().queueMessage('排队1')
    st().queueMessage('排队2')
    const second = st().queued[1]
    st().steerQueued(second.id)
    await first
    await tick()
    expect(String(streamMock.mock.calls[1][0])).toBe('排队2')
    expect(st().queued.map((q) => q.text)).toEqual(['排队1'])   // 剩下那条继续排队
    expect(st().streaming).toBe(true)
  })

  it('删除排队消息后不再发出', async () => {
    streamMock.mockImplementationOnce(quick)
    const first = st().sendMessage('第一轮')
    st().queueMessage('要删的')
    const item = st().queued[0]
    st().removeQueued(item.id)
    await first
    await tick()
    expect(streamMock).toHaveBeenCalledTimes(1)
    expect(st().queued).toHaveLength(0)
  })

  it('编辑排队消息：只改文本，不换位置、不立刻发出、空串忽略', async () => {
    streamMock.mockImplementationOnce(hang)
    const first = st().sendMessage('第一轮')
    await tick()
    st().queueMessage('排队1')
    st().queueMessage('排队2')
    const [q1, q2] = st().queued
    st().editQueued(q2.id, '排队2改')
    expect(st().queued.map((q) => [q.id, q.text])).toEqual([[q1.id, '排队1'], [q2.id, '排队2改']])
    st().editQueued(q1.id, '   ')
    expect(st().queued[0].text).toBe('排队1')
    expect(st().queued[1].createdAt).toBe(q2.createdAt)
    // 本轮还挂着（hang）⇒ 编辑不该触发任何新的流；队列顺序也没变
    expect(streamMock).toHaveBeenCalledTimes(1)
    st().stopStreaming()
    await first
  })
})
