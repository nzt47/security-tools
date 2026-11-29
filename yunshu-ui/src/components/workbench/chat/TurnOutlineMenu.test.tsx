/**
 * TurnOutlineMenu —— 轮次大纲的投影与跳转（2026-11-29）
 * ------------------------------------------------------------------
 * 钉两件事：① 切轮口径（user 开一轮、工具数按「工具调用：」前缀计）；
 * ② 点一行必须真的把 highlightMsgId 写成那条**用户消息**的 id（复用引用块回跳的同一机制）。
 */
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'

import { buildTurnOutline, TurnOutlineMenu } from './TurnOutlineMenu'
import { useLayoutStore } from '../../../stores/useLayoutStore'

const MSGS = [
  { id: 'u1', role: 'user', content: '先看一下目录结构', steps: [] },
  {
    id: 'a1', role: 'assistant', content: '看完了',
    steps: [
      { id: '1', title: '工具调用：list_directory', status: 'done' },
      { id: '2', title: '工具调用：read_file', status: 'done' },
    ],
  },
  { id: 'u2', role: 'user', content: '再改一下 README 的标题', steps: [] },
  { id: 'a2', role: 'assistant', content: '改好了', steps: [] },
]

beforeEach(() => {
  localStorage.clear()
  useLayoutStore.setState({ messages: MSGS as never, highlightMsgId: null })
})

afterEach(() => {
  cleanup()
  useLayoutStore.setState({ messages: [], highlightMsgId: null })
})

describe('buildTurnOutline', () => {
  it('user 开一轮：预览截断 + 工具数按轮累计', () => {
    const rows = buildTurnOutline(MSGS)
    expect(rows.map((r) => r.id)).toEqual(['u1', 'u2'])
    expect(rows[0].tools).toBe(2)
    expect(rows[1].tools).toBe(0)
    expect(rows[1].preview).toBe('再改一下 README 的标题')
  })

  it('只留最近 N 轮', () => {
    expect(buildTurnOutline(MSGS, 1).map((r) => r.id)).toEqual(['u2'])
  })

  it('没有用户消息时为空', () => {
    expect(buildTurnOutline([{ id: 'a', role: 'assistant', content: 'x' }])).toEqual([])
  })
})

describe('TurnOutlineMenu', () => {
  it('打开后列轮次；点第二行把高亮定位到那条用户消息', () => {
    render(<TurnOutlineMenu />)
    fireEvent.click(screen.getByTestId('turn-outline-toggle'))

    const list = screen.getByTestId('turn-outline-list')
    expect(list.textContent).toContain('先看一下目录结构')
    expect(list.textContent).toContain('再改一下 README 的标题')

    fireEvent.click(screen.getByTestId('turn-outline-row-2'))
    expect(useLayoutStore.getState().highlightMsgId).toBe('u2')
    expect(screen.queryByTestId('turn-outline-list')).toBeNull()
  })

  it('没有提问时按钮禁用（不给点了没反应的入口）', () => {
    useLayoutStore.setState({ messages: [{ id: 'a', role: 'assistant', content: 'x' }] as never })
    render(<TurnOutlineMenu />)
    expect(screen.getByTestId('turn-outline-toggle')).toBeDisabled()
  })
})
