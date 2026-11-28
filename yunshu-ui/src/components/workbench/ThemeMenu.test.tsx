/**
 * ThemeMenu 行为测试（2026-11-28）
 * ------------------------------------------------------------------
 * 钉住：图标的可访问名反映当前模式；三选一菜单可切换亮/暗并持久化。
 */
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'

import ThemeMenu from './ThemeMenu'

beforeEach(() => {
  localStorage.clear()
  document.documentElement.classList.remove('light')
})

afterEach(() => {
  cleanup()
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
