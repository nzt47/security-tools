/**
 * 身份提示词实时预览 · 关联跟随（2026-12-17 晚）
 * 左侧节 hover/聚焦 → 右侧 mark 高亮；高亮段在预览滚动视口外时，只滚预览容器到它。
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, waitFor } from '@testing-library/react'
import PreviewPanel, { highlightScrollTop } from './PreviewPanel'

afterEach(() => { cleanup(); vi.restoreAllMocks() })

const TOKEN = { systemTotal: 1, userTokens: 1, total: 2, windowSize: 1000, usedPct: 0 }
const base = {
  part: 'identity' as const,
  systemPrompt: 'AAA\n\nBBB\n\nCCC',
  prompt: '',
  token: TOKEN,
  llmOutput: null,
  llmError: null,
  llmLoading: false,
  onRunLlm: () => {},
  onExport: () => {},
}

function rect(top: number, height: number): DOMRect {
  const bottom = top + height
  return { x: 0, y: top, top, bottom, left: 0, right: 800, width: 800, height, toJSON: () => ({}) } as DOMRect
}

describe('highlightScrollTop', () => {
  it('高亮段已完整可见或预览不滚动时不滚', () => {
    expect(highlightScrollTop({ markTop: 20, markBottom: 90, scrollTop: 0, scrollHeight: 1000, clientHeight: 300 })).toBeNull()
    expect(highlightScrollTop({ markTop: 500, markBottom: 560, scrollTop: 0, scrollHeight: 300, clientHeight: 300 })).toBeNull()
  })

  it('在下方时居中滚到它；在上方时反向滚；过高时贴顶端并夹在滚动范围', () => {
    expect(highlightScrollTop({ markTop: 500, markBottom: 560, scrollTop: 0, scrollHeight: 1000, clientHeight: 300 })).toBe(380)
    expect(highlightScrollTop({ markTop: -100, markBottom: -40, scrollTop: 600, scrollHeight: 1000, clientHeight: 300 })).toBe(380)
    expect(highlightScrollTop({ markTop: 100, markBottom: 500, scrollTop: 0, scrollHeight: 1000, clientHeight: 300 })).toBe(84)
    expect(highlightScrollTop({ markTop: 1200, markBottom: 1260, scrollTop: 0, scrollHeight: 1000, clientHeight: 300 })).toBe(700)
  })
})

describe('PreviewPanel identity highlight follow', () => {
  it('高亮段不在预览视口时调用预览容器 scrollTo 居中；不滚外层页面', async () => {
    const { container, rerender } = render(<PreviewPanel {...base} highlightSnippet={null} />)
    const scroller = container.querySelector('.pl-preview') as HTMLElement
    Object.defineProperty(scroller, 'clientHeight', { configurable: true, value: 200 })
    Object.defineProperty(scroller, 'scrollHeight', { configurable: true, value: 1000 })
    let scrollTop = 0
    Object.defineProperty(scroller, 'scrollTop', { configurable: true, get: () => scrollTop, set: (v: number) => { scrollTop = v } })
    const scrollTo = vi.fn((arg: { top?: number }) => { scrollTop = arg.top ?? 0 })
    Object.defineProperty(scroller, 'scrollTo', { configurable: true, value: scrollTo })
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
      if (this === scroller) return rect(0, 200)
      if (this.tagName === 'MARK') return rect(500, 60)
      return rect(0, 0)
    })

    rerender(<PreviewPanel {...base} highlightSnippet="BBB" />)
    await waitFor(() => expect(scrollTo).toHaveBeenCalled())
    expect(scrollTo).toHaveBeenCalledWith({ top: 430, behavior: 'smooth' })
    expect(scrollTop).toBe(430)
    expect((container.querySelector('mark.pl-hl') as HTMLElement).textContent).toBe('BBB')
  })

  it('高亮段已在视口里时不调用 scrollTo', async () => {
    const { container, rerender } = render(<PreviewPanel {...base} highlightSnippet={null} />)
    const scroller = container.querySelector('.pl-preview') as HTMLElement
    Object.defineProperty(scroller, 'clientHeight', { configurable: true, value: 300 })
    Object.defineProperty(scroller, 'scrollHeight', { configurable: true, value: 1000 })
    Object.defineProperty(scroller, 'scrollTop', { configurable: true, value: 0 })
    const scrollTo = vi.fn()
    Object.defineProperty(scroller, 'scrollTo', { configurable: true, value: scrollTo })
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
      if (this === scroller) return rect(0, 300)
      if (this.tagName === 'MARK') return rect(30, 40)
      return rect(0, 0)
    })
    rerender(<PreviewPanel {...base} highlightSnippet="BBB" />)
    await waitFor(() => expect(container.querySelector('mark.pl-hl')).toBeTruthy())
    expect(scrollTo).not.toHaveBeenCalled()
  })
})
