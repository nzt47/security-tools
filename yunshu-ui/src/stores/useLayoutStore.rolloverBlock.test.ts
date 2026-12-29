import { afterEach, describe, expect, it } from 'vitest'
import { useLayoutStore } from './useLayoutStore'

afterEach(() => {
  useLayoutStore.setState({ rolloverBlock: null, streaming: false, messages: [], queued: [], activeSessionId: null })
})

describe('rolloverBlock（旧会话锁定）', () => {
  it('非空时 sendMessage 直接返回：不追加消息、不进入流式', async () => {
    useLayoutStore.setState({ rolloverBlock: '本会话已锁定，请到续会话继续。', streaming: false, messages: [] })
    await useLayoutStore.getState().sendMessage('继续')
    const st = useLayoutStore.getState()
    expect(st.messages).toEqual([])
    expect(st.streaming).toBe(false)
  })
})
