/**
 * 悬浮按钮（FAB）与悬浮面板的定位工具（2026-12-21）。
 *
 * 需求：面板要跟随按钮位置——打开时贴着按钮出现；按钮被拖动时，已打开的面板一起移动。
 * 纯函数，方便单测（两个悬浮窗共用：QuickNotes 随手记 / DevConsole 调试台）。
 *
 * 规则（坐标均为视口坐标，对应 position: fixed）：
 *   · 横向：按钮中心在视口右半边 → 面板右缘对齐按钮右缘；否则面板左缘对齐按钮左缘；最后夹回视口。
 *   · 纵向：优先放在按钮下方；下方放不下则放上方；都放不下选空间更大的一侧（夹回视口）。
 */
export interface FloatingRect { x: number; y: number; w: number; h: number }
export interface FloatingSize { w: number; h: number }
export interface PanelPlacement { left: number; top: number }

export function placePanelNearFab(args: {
  fab: FloatingRect
  panel: FloatingSize
  viewport: FloatingSize
  gap?: number
  margin?: number
}): PanelPlacement {
  const { fab, panel, viewport, gap = 8, margin = 8 } = args
  const rightAligned = fab.x + fab.w / 2 > viewport.w / 2
  let left = rightAligned ? fab.x + fab.w - panel.w : fab.x
  left = Math.max(margin, Math.min(viewport.w - panel.w - margin, left))
  const spaceBelow = viewport.h - (fab.y + fab.h) - gap - margin
  const spaceAbove = fab.y - gap - margin
  let top: number
  if (panel.h <= spaceBelow) top = fab.y + fab.h + gap
  else if (panel.h <= spaceAbove) top = fab.y - gap - panel.h
  else top = spaceBelow >= spaceAbove ? fab.y + fab.h + gap : fab.y - gap - panel.h
  top = Math.max(margin, Math.min(viewport.h - panel.h - margin, top))
  return { left, top }
}

/** 把悬浮按钮位置夹回视口内（窗口缩小时用） */
export function clampFabPosition(x: number, y: number, fabSize: number, viewport: FloatingSize): { x: number; y: number } {
  return {
    x: Math.max(8, Math.min(viewport.w - fabSize - 8, x)),
    y: Math.max(8, Math.min(viewport.h - fabSize - 8, y)),
  }
}
