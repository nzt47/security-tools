/**
 * ui/Tooltip 契约测试（2026-12-04）
 *
 * 锁四件事：
 * 1. 悬停有**延迟**弹出、鼠标移开立即收起（不是永久挂在页面上）；
 * 2. 键盘聚焦**立即**弹出（Tab 用户也要看得到提示）；
 * 3. 气泡有 role="tooltip"、触发元素在打开时挂 aria-describedby（读屏能关联）；
 * 4. Esc / 滚动会收起（气泡是 fixed 定位，不收起会跟丢位置）。
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { useTooltip } from './Tooltip'

afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

function Probe({ content }: { content?: string }) {
  const tip = useTooltip(content)
  return (
    <>
      <button type="button" data-testid="anchor" aria-describedby={tip.describedBy} {...tip.handlers}>
        悬停我
      </button>
      {tip.node}
    </>
  )
}

describe('ui/Tooltip', () => {
  it('悬停延迟弹出，移开立即收起', () => {
    vi.useFakeTimers()
    render(<Probe content="保存当前修改" />)
    fireEvent.mouseEnter(screen.getByTestId('anchor'))
    expect(screen.queryByRole('tooltip')).toBeNull()
    act(() => { vi.advanceTimersByTime(250) })
    expect(screen.getByRole('tooltip').textContent).toBe('保存当前修改')
    fireEvent.mouseLeave(screen.getByTestId('anchor'))
    expect(screen.queryByRole('tooltip')).toBeNull()
  })

  it('键盘聚焦立即弹出，失焦收起', () => {
    render(<Probe content="按 Enter 执行" />)
    fireEvent.focus(screen.getByTestId('anchor'))
    expect(screen.getByRole('tooltip').textContent).toBe('按 Enter 执行')
    fireEvent.blur(screen.getByTestId('anchor'))
    expect(screen.queryByRole('tooltip')).toBeNull()
  })

  it('打开时给触发元素挂 aria-describedby，且指向气泡 id', () => {
    render(<Probe content="说明" />)
    const anchor = screen.getByTestId('anchor')
    expect(anchor.getAttribute('aria-describedby')).toBeNull()
    fireEvent.focus(anchor)
    const bubble = screen.getByRole('tooltip')
    expect(anchor.getAttribute('aria-describedby')).toBe(bubble.id)
  })

  it('Esc 收起气泡', () => {
    render(<Probe content="说明" />)
    fireEvent.focus(screen.getByTestId('anchor'))
    expect(screen.getByRole('tooltip')).toBeTruthy()
    fireEvent.keyDown(screen.getByTestId('anchor'), { key: 'Escape' })
    expect(screen.queryByRole('tooltip')).toBeNull()
  })

  it('滚动时收起（fixed 定位不跟滚，留着会错位）', () => {
    render(<Probe content="说明" />)
    fireEvent.focus(screen.getByTestId('anchor'))
    expect(screen.getByRole('tooltip')).toBeTruthy()
    act(() => { window.dispatchEvent(new Event('scroll')) })
    expect(screen.queryByRole('tooltip')).toBeNull()
  })

  it('没有文案就不弹（内容由调用方决定，不会凭空造提示）', () => {
    const { rerender } = render(<Probe />)
    fireEvent.focus(screen.getByTestId('anchor'))
    expect(screen.queryByRole('tooltip')).toBeNull()
    rerender(<Probe content="有了" />)
    fireEvent.focus(screen.getByTestId('anchor'))
    expect(screen.getByRole('tooltip').textContent).toBe('有了')
  })

  it('多行文案原样保留（whitespace-pre-line）', () => {
    render(<Probe content={'第一行\n第二行'} />)
    fireEvent.focus(screen.getByTestId('anchor'))
    expect(screen.getByRole('tooltip').textContent).toBe('第一行\n第二行')
  })
})

describe('ui/Tooltip 状态复位', () => {
  it('内容变化后再次打开显示新文案', () => {
    function Toggle() {
      const [text, setText] = useState('旧')
      return (
        <>
          <button type="button" data-testid="toggle" onClick={() => setText('新')}>换</button>
          <Probe content={text} />
        </>
      )
    }
    render(<Toggle />)
    fireEvent.focus(screen.getByTestId('anchor'))
    expect(screen.getByRole('tooltip').textContent).toBe('旧')
    fireEvent.blur(screen.getByTestId('anchor'))
    fireEvent.click(screen.getByTestId('toggle'))
    fireEvent.focus(screen.getByTestId('anchor'))
    expect(screen.getByRole('tooltip').textContent).toBe('新')
  })
})
