/**
 * WorkDetailMenu —— 工作细节（四档）/ 折叠时机 / 折叠保留（2026-11-30）
 * ------------------------------------------------------------------
 * 【为什么有它】这三项原先只在「通用设置 → 通用」；Owner 2026-11-30 要求并进对话工具条。
 * 这里钉两件事：① 菜单里三组都在；② 选一项就写回 store（LocalStorage 持久化）。
 * 「💭 思考 / 🔧 工具」总闸不在这里（它们在工具条左侧），故不测重复入口。
 */
import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { WorkDetailMenu } from './WorkDetailMenu'
import { DEFAULT_STYLE, useChatPrefsStore } from '../../../stores/useChatPrefsStore'

afterEach(() => cleanup())

function openMenu() {
  useChatPrefsStore.setState({ ...DEFAULT_STYLE })
  render(<WorkDetailMenu />)
  fireEvent.click(screen.getByTestId('work-detail-toggle'))
}

describe('WorkDetailMenu', () => {
  it('三组选项都在（工作细节 / 折叠时机 / 折叠保留）', () => {
    openMenu()
    expect(screen.getByText('工作细节（四档密度）')).toBeTruthy()
    expect(screen.getByText('折叠时机')).toBeTruthy()
    expect(screen.getByText('折叠保留')).toBeTruthy()
    expect(screen.getByText('紧凑')).toBeTruthy()
    expect(screen.getByText('完成即折叠')).toBeTruthy()
    expect(screen.getByText('仅最终回复')).toBeTruthy()
  })

  it('选档位写回 store', () => {
    openMenu()
    fireEvent.click(screen.getByText('冗长'))
    expect(useChatPrefsStore.getState().transcriptView).toBe('verbose')
  })

  it('改折叠时机与折叠保留写回 store', () => {
    openMenu()
    fireEvent.click(screen.getByText('下次输入时折叠'))
    fireEvent.click(screen.getByText('仅最终回复'))
    expect(useChatPrefsStore.getState().collapseTiming).toBe('next-input')
    expect(useChatPrefsStore.getState().foldedReplies).toBe('final')
  })
})
