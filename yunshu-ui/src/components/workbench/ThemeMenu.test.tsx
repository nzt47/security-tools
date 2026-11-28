/**
 * ThemeMenu 行为测试（2026-11-28）
 * ------------------------------------------------------------------
 * 钉住：图标的可访问名反映当前模式；三选一菜单可切换亮/暗并持久化。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'

import ThemeMenu from './ThemeMenu'
import { applyTheme } from '../../lib/theme'

beforeEach(() => {
  localStorage.clear()
  document.documentElement.classList.remove('light')
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  // 模块级主题状态是单例：不还原会把「跟随系统/浅色」漏给同文件后面的用例
  applyTheme('dark')
  localStorage.clear()
  document.documentElement.classList.remove('light')
})

describe('顶栏界面主题菜单', () => {
  it('默认深色；打开菜单切到亮色 ⇒ html.light + 持久化', () => {
    render(<ThemeMenu />)
    const trigger = screen.getByRole('button', { name: /界面主题：暗色/ })
    fireEvent.click(trigger)
    expect(screen.getByRole('menu', { name: '界面主题' })).toBeTruthy()

    fireEvent.click(screen.getByRole('menuitem', { name: /亮色/ }))
    expect(document.documentElement.classList.contains('light')).toBe(true)
    expect(localStorage.getItem('yunshu-theme')).toBe('light')
    expect(screen.getByRole('button', { name: /界面主题：亮色/ })).toBeTruthy()
  })

  it('跟随系统时图标按解析结果显示太阳/月亮（菜单项仍是显示器）', () => {
    // jsdom 没有 matchMedia；stub 成"系统是浅色" ⇒ 解析结果 light
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: false,
      media: query,
      addEventListener() {},
      removeEventListener() {},
    }))
    localStorage.setItem('yunshu-theme', 'system')
    applyTheme('system')
    render(<ThemeMenu />)

    const trigger = screen.getByRole('button', { name: /界面主题：跟随系统/ })
    expect(trigger.querySelector('.lucide-sun')).toBeTruthy()
    expect(trigger.querySelector('.lucide-moon')).toBeNull()

    // 菜单里「跟随系统」这一项保持显示器图标，才看得出选的是系统档
    fireEvent.click(trigger)
    const item = screen.getByRole('menuitem', { name: /跟随系统/ })
    expect(item.querySelector('.lucide-monitor')).toBeTruthy()
  })

  it('切回暗色会移除 html.light', () => {
    localStorage.setItem('yunshu-theme', 'light')
    document.documentElement.classList.add('light')
    render(<ThemeMenu />)
    fireEvent.click(screen.getByRole('button', { name: /界面主题：亮色/ }))
    fireEvent.click(screen.getByRole('menuitem', { name: /暗色/ }))
    expect(document.documentElement.classList.contains('light')).toBe(false)
    expect(localStorage.getItem('yunshu-theme')).toBe('dark')
  })
})
