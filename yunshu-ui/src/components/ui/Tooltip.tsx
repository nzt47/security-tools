/**
 * Tooltip —— 悬停 / 键盘聚焦时的提示气泡（2026-12-04）
 *
 * 【为什么做成 hook 而不是包一层 DOM】按钮大量出现在 flex/表格里，外面多包一个 span 会改布局
 * （w-full / flex-1 / 表格单元格都会变）。`useTooltip` 只回**事件处理器 + 气泡节点**，
 * 由调用方把处理器铺在自己的元素上 ⇒ 元素结构零变化，气泡走 portal 贴到 body 上。
 *
 * 【可访问性】气泡 `role="tooltip"`，打开时把 id 挂到触发元素的 `aria-describedby`；
 * 键盘 Tab 聚焦也显示（不只鼠标）；`Esc` 关闭；滚动 / 点击时收起（避免气泡跟丢位置）。
 *
 * 【为什么不用原生 title】原生气泡延迟长、不能换行、样式不可控；且和自定义气泡同时存在会
 * 出现"双气泡"。调用方传的 title 会被当作**提示文案来源**，不再落到 DOM。
 */
import { useCallback, useEffect, useId, useMemo, useRef, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'

/** 悬停多久弹出（毫秒）；键盘聚焦立即弹 */
const SHOW_DELAY = 180
/** 气泡与视口边缘的最小间距 */
const EDGE = 8
/** 气泡最大宽度（px）；超出换行 */
const MAX_WIDTH = 320

export interface TooltipHandlers {
  onMouseEnter: (event: React.MouseEvent<HTMLElement>) => void
  onMouseLeave: (event: React.MouseEvent<HTMLElement>) => void
  onFocus: (event: React.FocusEvent<HTMLElement>) => void
  onBlur: (event: React.FocusEvent<HTMLElement>) => void
  onKeyDown: (event: React.KeyboardEvent<HTMLElement>) => void
}

export interface TooltipState {
  /** 是否正在显示（用于给触发元素挂 aria-describedby） */
  open: boolean
  describedBy: string | undefined
  handlers: TooltipHandlers
  /** 气泡节点（未打开时为 null） */
  node: ReactNode
}

interface Position {
  left: number
  top: number
  placement: 'top' | 'bottom'
}

/**
 * 把气泡行为挂到任意元素上。
 *
 * @param content 提示文案；空串 / undefined ⇒ 永不弹（调用方仍可无条件调用，遵守 hooks 规则）
 */
export function useTooltip(content?: string | null): TooltipState {
  const id = useId()
  const [position, setPosition] = useState<Position | null>(null)
  const [open, setOpen] = useState(false)
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)

  const clearTimer = useCallback(() => {
    if (timer.current !== null) {
      clearTimeout(timer.current)
      timer.current = null
    }
  }, [])

  const hide = useCallback(() => {
    clearTimer()
    setOpen(false)
    setPosition(null)
  }, [clearTimer])

  const place = useCallback((element: HTMLElement) => {
    const rect = element.getBoundingClientRect()
    const width = window.innerWidth
    const half = Math.min(MAX_WIDTH, width - EDGE * 2) / 2
    const center = rect.left + rect.width / 2
    const left = Math.min(Math.max(center, EDGE + half), width - EDGE - half)
    const placement: Position['placement'] = rect.top > 56 ? 'top' : 'bottom'
    setPosition({
      left,
      top: placement === 'top' ? rect.top - EDGE : rect.bottom + EDGE,
      placement,
    })
  }, [])

  const showSoon = useCallback((element: HTMLElement) => {
    if (!content) return
    clearTimer()
    timer.current = setTimeout(() => {
      place(element)
      setOpen(true)
    }, SHOW_DELAY)
  }, [clearTimer, content, place])

  const showNow = useCallback((element: HTMLElement) => {
    if (!content) return
    clearTimer()
    place(element)
    setOpen(true)
  }, [clearTimer, content, place])

  // 打开期间：Esc / 滚动 / 窗口尺寸变化都收起（气泡是 fixed 定位，不跟着滚会很怪）
  useEffect(() => {
    if (!open) return
    const onKey = (event: KeyboardEvent) => { if (event.key === 'Escape') hide() }
    const onScroll = () => hide()
    window.addEventListener('keydown', onKey)
    window.addEventListener('scroll', onScroll, true)
    window.addEventListener('resize', onScroll)
    return () => {
      window.removeEventListener('keydown', onKey)
      window.removeEventListener('scroll', onScroll, true)
      window.removeEventListener('resize', onScroll)
    }
  }, [open, hide])

  useEffect(() => clearTimer, [clearTimer])

  const handlers = useMemo<TooltipHandlers>(() => ({
    onMouseEnter: (event) => showSoon(event.currentTarget as HTMLElement),
    onMouseLeave: hide,
    onFocus: (event) => showNow(event.currentTarget as HTMLElement),
    onBlur: hide,
    onKeyDown: (event) => { if (event.key === 'Escape') hide() },
  }), [hide, showNow, showSoon])

  const node = open && position && content && typeof document !== 'undefined'
    ? createPortal(
      <div
        role="tooltip"
        id={id}
        data-testid="ui-tooltip"
        className="pointer-events-none fixed z-[80] max-w-[320px] whitespace-pre-line rounded-control border border-border bg-card px-2 py-1 text-micro text-foreground shadow-card"
        style={{
          left: position.left,
          top: position.top,
          transform: position.placement === 'top' ? 'translate(-50%, -100%)' : 'translate(-50%, 0)',
        }}
      >
        {content}
      </div>,
      document.body,
    )
    : null

  return { open, describedBy: open ? id : undefined, handlers, node }
}

/** 需要显式包一层时用（非按钮元素，如徽章 / 图标） */
export function Tooltip({ content, children }: { content: string; children: ReactNode }) {
  const tip = useTooltip(content)
  return (
    <span className="inline-flex" {...tip.handlers} aria-describedby={tip.describedBy}>
      {children}
      {tip.node}
    </span>
  )
}

export default Tooltip
