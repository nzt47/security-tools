/**
 * useRevealOnChange —— 「点出来的详情」出现时滚到可见（2026-12-01）
 * ------------------------------------------------------------------
 * 为什么需要：详情/查询结果追加在列表下方时，用户点完只看到"什么都没变"
 * （在线实测反馈中心详情块 top≈1259，视口 908）。这里钉两件事：
 * 出现时真的调用 scrollIntoView；jsdom 里没有该方法时**不许抛**。
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render } from '@testing-library/react'

import { useRevealOnChange } from './ui'

afterEach(() => {
  cleanup()
  delete (Element.prototype as unknown as Record<string, unknown>).scrollIntoView
})

function Probe({ active }: { active: boolean }) {
  const ref = useRevealOnChange<HTMLDivElement>(active)
  return <div ref={ref} data-testid="probe">详情</div>
}

describe('useRevealOnChange', () => {
  it('从隐藏到出现时滚到可见', () => {
    const spy = vi.fn()
    ;(Element.prototype as unknown as Record<string, unknown>).scrollIntoView = spy
    const { rerender } = render(<Probe active={false} />)
    expect(spy).not.toHaveBeenCalled()
    rerender(<Probe active />)
    expect(spy).toHaveBeenCalledTimes(1)
    expect(spy.mock.calls[0][0]).toMatchObject({ block: 'center' })
  })

  it('jsdom 没有 scrollIntoView 时静默跳过（不抛）', () => {
    const { rerender } = render(<Probe active={false} />)
    expect(() => rerender(<Probe active />)).not.toThrow()
  })
})
