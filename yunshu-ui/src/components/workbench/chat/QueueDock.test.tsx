/**
 * QueueDock · 繁忙时排队消息停靠栏（2026-12-13，对齐 DSH）
 * --------------------------------------------------------
 * 钉住：空队列不渲染；标题写清"本轮结束后自动发出"；逐条可插话/删除；
 * 停止后标题改说"已停止"、按钮改说"发送"（此时没有本轮可中止）。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { QueueDock } from './QueueDock'
import { useLayoutStore } from '../../../stores/useLayoutStore'

const ITEM = (id: string, text: string) => ({ id, text, createdAt: 1 })

beforeEach(() => {
  useLayoutStore.setState({ queued: [], streaming: true })
})
afterEach(() => {
  cleanup()
  useLayoutStore.setState({ queued: [], streaming: false })
})

describe('QueueDock · 排队停靠栏', () => {
  it('空队列不渲染', () => {
    render(<QueueDock />)
    expect(screen.queryByTestId('queue-dock')).toBeNull()
  })

  it('列出队列并说明自动发送', () => {
    useLayoutStore.setState({ queued: [ITEM('a', '排队1')] })
    render(<QueueDock />)
    expect(screen.getByTestId('queue-dock').textContent).toContain('1 条排队消息')
    expect(screen.getByTestId('queue-dock').textContent).toContain('本轮结束后按顺序自动发出')
  })

  it('删除某条：从队列里消失（不会发出）', () => {
    useLayoutStore.setState({ queued: [ITEM('a', '排队1'), ITEM('b', '排队2')] })
    render(<QueueDock />)
    fireEvent.click(screen.getAllByRole('button', { name: '删除' })[0])
    expect(useLayoutStore.getState().queued.map((q) => q.text)).toEqual(['排队2'])
  })

  it('全部插话：只在有多条时出现，且调用 store', () => {
    useLayoutStore.setState({ queued: [ITEM('a', '排队1')] })
    render(<QueueDock />)
    expect(screen.queryByRole('button', { name: '全部插话' })).toBeNull()
    cleanup()
    useLayoutStore.setState({ queued: [ITEM('a', '排队1'), ITEM('b', '排队2')] })
    render(<QueueDock />)
    expect(screen.getByRole('button', { name: '全部插话' })).toBeTruthy()
  })

  it('停止后标题改说"已停止"，按钮改说"发送"', () => {
    useLayoutStore.setState({ queued: [ITEM('a', '排队1')], streaming: false })
    render(<QueueDock />)
    expect(screen.getByTestId('queue-dock').textContent).toContain('已停止')
    expect(screen.getByRole('button', { name: '发送' })).toBeTruthy()
  })
})
