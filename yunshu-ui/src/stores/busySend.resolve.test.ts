/**
 * resolveBusyAction —— 繁忙时「哪个键走哪个模式」（2026-12-13）
 * ------------------------------------------------------------
 * 口径：Enter/按钮 = 设置的模式；⌘/Ctrl+Enter = **另一个**。
 * 四组组合都要钉住，否则「改成插话发送默认」时快捷键会跟着一起翻（那等于没有快捷键）。
 */
import { describe, expect, it } from 'vitest'
import { resolveBusyAction } from './useChatPrefsStore'

describe('resolveBusyAction · 繁忙时发送', () => {
  it('默认排队：Enter 排队，⌘/Ctrl+Enter 插话', () => {
    expect(resolveBusyAction('primary', 'queue')).toBe('queue')
    expect(resolveBusyAction('alternate', 'queue')).toBe('steer')
  })

  it('改成插话优先：Enter 插话，⌘/Ctrl+Enter 排队', () => {
    expect(resolveBusyAction('primary', 'steer')).toBe('steer')
    expect(resolveBusyAction('alternate', 'steer')).toBe('queue')
  })
})
