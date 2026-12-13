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

  it('每行三个动作：编辑 / 删除 / 插话发送（顺序也钉住）', () => {
    useLayoutStore.setState({ queued: [ITEM('a', '排队1')] })
    render(<QueueDock />)
    const names = screen.getAllByRole('button').map((b) => (b.textContent || '').trim())
    expect(names.slice(-3)).toEqual(['编辑', '删除', '插话发送'])
  })

  it('编辑后保存：只改文本，顺序不变，编辑态退出', () => {
    useLayoutStore.setState({ queued: [ITEM('a', '排队1'), ITEM('b', '排队2')] })
    render(<QueueDock />)
    fireEvent.click(screen.getAllByTestId('queue-edit')[0])
    const input = screen.getByTestId('queue-edit-input') as HTMLTextAreaElement
    fireEvent.change(input, { target: { value: '排队1改' } })
    fireEvent.click(screen.getByTestId('queue-edit-save'))
    expect(useLayoutStore.getState().queued.map((q) => q.text)).toEqual(['排队1改', '排队2'])
    expect(screen.queryByTestId('queue-edit-input')).toBeNull()
  })

  it('取消 / Esc：原文本一个字都不改', () => {
    useLayoutStore.setState({ queued: [ITEM('a', '排队1')] })
    render(<QueueDock />)
    fireEvent.click(screen.getByTestId('queue-edit'))
    fireEvent.change(screen.getByTestId('queue-edit-input'), { target: { value: '乱改的' } })
    fireEvent.click(screen.getByTestId('queue-edit-cancel'))
    expect(useLayoutStore.getState().queued[0].text).toBe('排队1')
    fireEvent.click(screen.getByTestId('queue-edit'))
    const box = screen.getByTestId('queue-edit-input')
    fireEvent.change(box, { target: { value: '再乱改' } })
    fireEvent.keyDown(box, { key: 'Escape' })
    expect(useLayoutStore.getState().queued[0].text).toBe('排队1')
    expect(screen.queryByTestId('queue-edit-input')).toBeNull()
  })
})
