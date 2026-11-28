/**
 * theme 单元测试（2026-11-28）
 * ------------------------------------------------------------------
 * 钉住：三态解析、持久化键 yunshu-theme、html.light 切换、旧值 light/dark 兼容。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { applyTheme, bootTheme, getResolvedTheme, getThemeMode, readThemeMode } from './theme'

function stubMatchMedia(prefersDark: boolean) {
  const listeners: Array<() => void> = []
  const mql = {
    matches: prefersDark,
    media: '(prefers-color-scheme: dark)',
    addEventListener: (_: string, cb: () => void) => { listeners.push(cb) },
    removeEventListener: () => {},
    dispatch: () => { for (const cb of listeners) cb() },
  }
  vi.stubGlobal('matchMedia', vi.fn(() => mql))
  return mql
}

beforeEach(() => {
  localStorage.clear()
  document.documentElement.classList.remove('light')
  document.documentElement.style.colorScheme = ''
})

afterEach(() => {
  vi.unstubAllGlobals()
  localStorage.clear()
  document.documentElement.classList.remove('light')
})

describe('主题解析与落盘', () => {
  it('light / dark 直接生效并写 yunshu-theme', () => {
    expect(applyTheme('light')).toBe('light')
    expect(document.documentElement.classList.contains('light')).toBe(true)
    expect(localStorage.getItem('yunshu-theme')).toBe('light')
    expect(document.documentElement.style.colorScheme).toBe('light')

    expect(applyTheme('dark')).toBe('dark')
    expect(document.documentElement.classList.contains('light')).toBe(false)
    expect(localStorage.getItem('yunshu-theme')).toBe('dark')
  })

  it('system 跟随 matchMedia：系统浅色 ⇒ light，系统深色 ⇒ dark', () => {
    stubMatchMedia(false)
    expect(applyTheme('system')).toBe('light')
    expect(document.documentElement.classList.contains('light')).toBe(true)

    stubMatchMedia(true)
    expect(applyTheme('system')).toBe('dark')
    expect(document.documentElement.classList.contains('light')).toBe(false)
  })

  it('无 matchMedia 的环境按深色（与改版前一致）', () => {
    expect(applyTheme('system')).toBe('dark')
  })

  it('读取兼容旧值；非法值回落 dark；boot 不回写存储', () => {
    localStorage.setItem('yunshu-theme', 'light')
    expect(readThemeMode()).toBe('light')
    localStorage.setItem('yunshu-theme', 'nonsense')
    expect(readThemeMode()).toBe('dark')

    localStorage.setItem('yunshu-theme', 'light')
    bootTheme()
    expect(getThemeMode()).toBe('light')
    expect(getResolvedTheme()).toBe('light')
    expect(document.documentElement.classList.contains('light')).toBe(true)
  })
})
