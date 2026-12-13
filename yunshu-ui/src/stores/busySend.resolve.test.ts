/**
 * resolveBusyAction —— 繁忙时「哪个键走哪个动作」（2026-12-13）
 * ------------------------------------------------------------
 * 口径（2026-12-13 Owner 去掉了模式开关后固定下来）：
 *   Enter / 发送按钮 = **排队**（安全、可逆，永远在默认键上）；
 *   ⌘/Ctrl+Enter     = **插话**（中止本轮，破坏性动作必须显式按）。
 * 这条用例钉的是"两个键不会跟着某个偏好一起翻" —— 曾经有过 settings.enter 那套二选一，
 * 一旦偏好切成插话，回车就会打断正在跑的一轮（不可逆），而且界面上看不出为什么。
 */
import { describe, expect, it } from 'vitest'
import { resolveBusyAction } from './useChatPrefsStore'

describe('resolveBusyAction · 繁忙时发送', () => {
  it('Enter 永远排队，⌘/Ctrl+Enter 永远插话', () => {
    expect(resolveBusyAction('primary')).toBe('queue')
    expect(resolveBusyAction('alternate')).toBe('steer')
  })
})
