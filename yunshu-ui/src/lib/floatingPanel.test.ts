/**
 * 悬浮面板跟随按钮定位（placePanelNearFab / clampFabPosition）
 */
import { describe, expect, it } from 'vitest'
import { placePanelNearFab, clampFabPosition, clampPanelSize, loadPanelSize, savePanelSize } from './floatingPanel'

const VIEW = { w: 1440, h: 900 }
const FAB = { w: 40, h: 40 }

describe('placePanelNearFab', () => {
  it('按钮在右下角：面板放在上方，右缘与按钮对齐', () => {
    const p = placePanelNearFab({ fab: { x: 1384, y: 844, ...FAB }, panel: { w: 420, h: 300 }, viewport: VIEW })
    expect(p.left).toBe(1004)
    expect(p.top).toBe(536)
  })

  it('按钮在右上角：面板放在下方，右缘对齐（原 DevConsole 的 top 64 / 右 16 等价）', () => {
    const p = placePanelNearFab({ fab: { x: 1384, y: 16, ...FAB }, panel: { w: 720, h: 400 }, viewport: VIEW })
    expect(p.left).toBe(704)
    expect(p.top).toBe(64)
  })

  it('按钮在左半边：面板左缘与按钮左缘对齐、放在下方', () => {
    const p = placePanelNearFab({ fab: { x: 20, y: 500, ...FAB }, panel: { w: 420, h: 300 }, viewport: VIEW })
    expect(p.left).toBe(20)
    expect(p.top).toBe(548)
  })

  it('窄视口 / 超高面板会被夹回视口内', () => {
    const narrow = placePanelNearFab({ fab: { x: 560, y: 16, ...FAB }, panel: { w: 420, h: 300 }, viewport: { w: 600, h: 600 } })
    expect(narrow.left).toBe(172) // 600 - 420 - 8
    const tall = placePanelNearFab({ fab: { x: 20, y: 300, ...FAB }, panel: { w: 420, h: 800 }, viewport: VIEW })
    // 下方空间更大、选下方，但 300+40+8=348 会溢出 → 夹到 900-800-8=92
    expect(tall.top).toBe(92)
    expect(tall.left).toBeGreaterThanOrEqual(8)
  })
})

describe('clampFabPosition', () => {
  it('把越界位置夹回 [8, viewport - size - 8]', () => {
    expect(clampFabPosition(-5, 2000, 40, VIEW)).toEqual({ x: 8, y: 852 })
    expect(clampFabPosition(2000, -5, 40, VIEW)).toEqual({ x: 1392, y: 8 })
  })
})

describe('clampPanelSize / size storage', () => {
  it('夹在最小尺寸与视口内（窗口缩小时）', () => {
    expect(clampPanelSize({ w: 100, h: 100 }, VIEW, { w: 300, h: 220 })).toEqual({ w: 300, h: 220 })
    expect(clampPanelSize({ w: 2000, h: 1000 }, VIEW, { w: 300, h: 220 })).toEqual({ w: 1424, h: 884 })
  })
  it('savePanelSize / loadPanelSize 往返取整，坏数据回落 null', () => {
    window.localStorage.clear()
    savePanelSize('k', { w: 500.4, h: 400.6 })
    expect(loadPanelSize('k')).toEqual({ w: 500, h: 401 })
    window.localStorage.setItem('k', '{bad')
    expect(loadPanelSize('k')).toBeNull()
    window.localStorage.clear()
  })
})
