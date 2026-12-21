/**
 * FloatingPanelResize —— 悬浮面板右下角的大小手柄（📝 随手记 / 🐛 DevConsole 共用）
 *
 * 拖动：mousedown 起 → window mousemove 按位移改宽高（夹在 min 与动态 max 之间）→ mouseup 提交。
 * 只改大小、不改位置：面板左上角不动，右下角跟着鼠标走。
 * 用 role="separator" 的可拖拽区（不用 Button，避免和面板里的操作按钮混淆）。
 */
import { useEffect, useRef } from 'react'

export interface FloatingSize { w: number; h: number }

interface Props {
  /** 拖动起点尺寸（一般传 () => ({ w: panelRef.current?.offsetWidth ?? 默认, h: ... })) */
  getStartSize: () => FloatingSize
  minW: number
  minH: number
  /** 当前允许的最大宽/高（随视口与面板左上角变化，拖动时每次动态取） */
  getMaxSize: () => FloatingSize
  /** 拖动中实时回调（更新面板样式） */
  onResize: (size: FloatingSize) => void
  /** 松手回调（持久化） */
  onResizeEnd?: (size: FloatingSize) => void
  ariaLabel?: string
}

export default function FloatingPanelResize({
  getStartSize, minW, minH, getMaxSize, onResize, onResizeEnd, ariaLabel = '调整面板大小',
}: Props) {
  const drag = useRef({ dragging: false, startX: 0, startY: 0, startW: 0, startH: 0, lastW: 0, lastH: 0 })
  const propsRef = useRef({ getStartSize, minW, minH, getMaxSize, onResize, onResizeEnd })
  useEffect(() => { propsRef.current = { getStartSize, minW, minH, getMaxSize, onResize, onResizeEnd } })

  const onMouseDown = (e: React.MouseEvent) => {
    if (e.button !== 0) return
    e.preventDefault(); e.stopPropagation()
    const p = propsRef.current
    const s = p.getStartSize()
    const startW = Math.max(p.minW, s.w)
    const startH = Math.max(p.minH, s.h)
    drag.current = { dragging: true, startX: e.clientX, startY: e.clientY, startW, startH, lastW: startW, lastH: startH }
  }

  useEffect(() => {
    const onMove = (e: MouseEvent) => {
      const d = drag.current
      if (!d.dragging) return
      const p = propsRef.current
      const max = p.getMaxSize()
      const w = Math.max(p.minW, Math.min(Math.max(p.minW, max.w), d.startW + (e.clientX - d.startX)))
      const h = Math.max(p.minH, Math.min(Math.max(p.minH, max.h), d.startH + (e.clientY - d.startY)))
      d.lastW = w; d.lastH = h
      p.onResize({ w, h })
    }
    const onUp = () => {
      const d = drag.current
      if (!d.dragging) return
      d.dragging = false
      propsRef.current.onResizeEnd?.({ w: d.lastW, h: d.lastH })
    }
    window.addEventListener('mousemove', onMove)
    window.addEventListener('mouseup', onUp)
    return () => {
      window.removeEventListener('mousemove', onMove)
      window.removeEventListener('mouseup', onUp)
    }
  }, [])

  return (
    <div
      role="separator"
      aria-label={ariaLabel}
      aria-orientation="vertical"
      onMouseDown={onMouseDown}
      title={ariaLabel}
      className="absolute bottom-0 right-0 z-10 flex h-4 w-4 cursor-nwse-resize select-none items-end justify-end p-0.5 text-muted-foreground"
      style={{ touchAction: 'none' }}
    >
      <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true">
        <path d="M9 1 L1 9 M9 4.5 L4.5 9 M9 8 L8 9" stroke="currentColor" strokeWidth="1" fill="none" />
      </svg>
    </div>
  )
}
