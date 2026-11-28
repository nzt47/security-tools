/**
 * ChatStyleMenu · 浅色预览（2026-11-28）
 * ------------------------------------------------------------------
 * Owner：「对话外观的效果预览，浅色的不准确」。预览原先固定用深色气泡变量。
 * 这里用 mock 把"当前生效主题"钉成 light，断言预览区拿到的是浅色变量。
 * （不调用 applyTheme：那是模块级广播，放在用例里会触发 act 警告。）
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'

vi.mock('../../../lib/theme', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../../lib/theme')>()
  return { ...actual, useResolvedTheme: () => 'light' }
})

import { ChatStyleMenu } from './ChatStyleMenu'
import {
  CHAT_THEMES,
  DEFAULT_STYLE,
  LIGHT_CHAT_THEMES,
  useChatPrefsStore,
} from '../../../stores/useChatPrefsStore'

const initial = useChatPrefsStore.getState()

beforeEach(() => {
  useChatPrefsStore.setState({ ...initial })
})

afterEach(() => {
  cleanup()
})

describe('对话外观 · 浅色预览', () => {
  it('预览气泡用浅色变量，与真实消息一致', () => {
    render(<ChatStyleMenu />)
    fireEvent.click(screen.getByRole('button', { name: '外观' }))
    const box = screen.getByText('效果预览').parentElement as HTMLElement
    const root = box.querySelector('div[style]') as HTMLElement
    const bg = root.style.getPropertyValue('--chat-bot-bg')
    expect(bg).toBe(LIGHT_CHAT_THEMES[DEFAULT_STYLE.theme].vars['--chat-bot-bg'])
    expect(bg).not.toBe(CHAT_THEMES[DEFAULT_STYLE.theme].vars['--chat-bot-bg'])
  })
})
