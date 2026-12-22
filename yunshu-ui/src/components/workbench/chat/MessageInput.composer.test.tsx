/** 输入框一体化（2026-12-22 Owner：DSH 同款，输入区工具条进输入框内） */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MessageInput } from './MessageInput'

afterEach(() => cleanup())

describe('MessageInput · 一体式输入框（DSH 同款）', () => {
  it('textarea / 工具条 / 发送键都在同一个 .wb-composer 容器里', () => {
    const onSend = vi.fn()
    const { container } = render(
      <MessageInput value="你好" onChange={() => {}} onSend={onSend}
        toolbar={<span data-testid="toolbar-marker">工具条</span>} />,
    )
    const composer = container.querySelector('.wb-composer')
    expect(composer).toBeTruthy()
    expect(composer?.querySelector('textarea.wb-input')).toBeTruthy()
    expect(composer?.querySelector('.wb-composer-bar')).toBeTruthy()
    expect(screen.getByTestId('toolbar-marker').closest('.wb-composer')).toBe(composer)
    expect(screen.getByRole('button', { name: '发送' }).closest('.wb-composer')).toBe(composer)
    fireEvent.click(screen.getByRole('button', { name: '发送' }))
    expect(onSend).toHaveBeenCalledWith('primary')
  })

  it('未传 toolbar 时不渲染工具条容器，发送键仍在框内', () => {
    const { container } = render(<MessageInput value="x" onChange={() => {}} onSend={() => {}} />)
    const composer = container.querySelector('.wb-composer')
    expect(composer?.querySelector('.wb-composer-bar')).toBeTruthy()
    expect(composer?.querySelector('[data-testid="input-tools"]')).toBeNull()
    expect(screen.getByRole('button', { name: '发送' }).closest('.wb-composer')).toBe(composer)
  })

  it('内容变多时按 scrollHeight 自动增高，封顶 320px；CSS 不得用 flex 盖掉它', () => {
    let scrollHeight = 40
    const { container, rerender } = render(<MessageInput value="a" onChange={() => {}} onSend={() => {}} />)
    const ta = container.querySelector('textarea.wb-input') as HTMLTextAreaElement
    Object.defineProperty(ta, 'scrollHeight', { configurable: true, get: () => scrollHeight })
    rerender(<MessageInput value={'a\nb\nc'} onChange={() => {}} onSend={() => {}} />)
    expect(ta.style.height).toBe('40px')
    scrollHeight = 120
    rerender(<MessageInput value={'a\nb\nc\nd\ne'} onChange={() => {}} onSend={() => {}} />)
    expect(ta.style.height).toBe('120px')
    scrollHeight = 800
    rerender(<MessageInput value={'x\n'.repeat(40)} onChange={() => {}} onSend={() => {}} />)
    expect(ta.style.height).toBe('320px')
  })
})
