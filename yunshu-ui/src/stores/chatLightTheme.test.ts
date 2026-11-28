/**
 * 浅色气泡配色守卫（2026-11-28）
 * ------------------------------------------------------------------
 * 气泡颜色是内联 CSS 变量（chatStyleVars），html.light 覆盖不到 ⇒ 必须有 JS 侧浅色表。
 * 钉住：五套主题都有浅色变体、变量键与深色表一致、解析值确实不同。
 */
import { describe, expect, it } from 'vitest'
import { CHAT_THEMES, LIGHT_CHAT_THEMES, chatStyleVars } from './useChatPrefsStore'

const THEMES = ['midnight', 'ocean', 'forest', 'warm', 'purple'] as const

describe('chatStyleVars · 浅色主题', () => {
  it('每套主题都有浅色变体，且变量键与深色表一致', () => {
    for (const theme of THEMES) {
      const darkKeys = Object.keys(CHAT_THEMES[theme].vars).sort()
      const lightKeys = Object.keys(LIGHT_CHAT_THEMES[theme].vars).sort()
      expect(lightKeys, theme).toEqual(darkKeys)
    }
  })

  it('resolved=light 用浅色表，resolved=dark 用原表', () => {
    const prefs = { theme: 'ocean', bubbleStyle: 'rounded', fontSize: 'normal' } as const
    expect(chatStyleVars(prefs, 'light')['--chat-bot-bg']).toBe(LIGHT_CHAT_THEMES.ocean.vars['--chat-bot-bg'])
    expect(chatStyleVars(prefs, 'dark')['--chat-bot-bg']).toBe(CHAT_THEMES.ocean.vars['--chat-bot-bg'])
    expect(chatStyleVars(prefs, 'light')['--chat-bot-bg']).not.toBe(chatStyleVars(prefs, 'dark')['--chat-bot-bg'])
  })

  it('不传第二参时保持旧行为（深色）', () => {
    const prefs = { theme: 'warm', bubbleStyle: 'rounded', fontSize: 'normal' } as const
    expect(chatStyleVars(prefs)['--chat-bot-bg']).toBe(CHAT_THEMES.warm.vars['--chat-bot-bg'])
  })
})
