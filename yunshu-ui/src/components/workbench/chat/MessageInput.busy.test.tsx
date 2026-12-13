/**
 * MessageInput · 繁忙时的双模式发送（2026-12-13，对齐 DSH）
 * ----------------------------------------------------------
 * 钉住：繁忙时输入框仍可用；Enter 走「繁忙时」模式（primary），⌘/Ctrl+Enter 走另一个（alternate）；
 * 按钮文案随模式变化（排队发送 / 插话发送）；空闲时按钮仍是普通「发送」。
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MessageInput } from './MessageInput'

afterEach(cleanup)

const renderInput = (props: Partial<React.ComponentProps<typeof MessageInput>> = {}) => {
  const onSend = vi.fn()
  render(
    <MessageInput value="补一句" onChange={() => {}} onSend={onSend} {...props} />,
  )
  return onSend
}

describe('MessageInput · 繁忙时双模式', () => {
  it('繁忙时 Enter = primary（默认排队）', () => {
    const onSend = renderInput({ busy: true, busyMode: 'queue' })
    fireEvent.keyDown(screen.getByRole('textbox'), { key: 'Enter' })
    expect(onSend).toHaveBeenCalledWith('primary')
  })

  it('繁忙时 ⌘/Ctrl+Enter = alternate（默认即插话）', () => {
    const onSend = renderInput({ busy: true, busyMode: 'queue' })
    fireEvent.keyDown(screen.getByRole('textbox'), { key: 'Enter', ctrlKey: true })
    expect(onSend).toHaveBeenCalledWith('alternate')
  })

  it('繁忙时按钮写模式名：排队发送 / 插话发送', () => {
    renderInput({ busy: true, busyMode: 'queue' })
    expect(screen.getByTestId('busy-send-button').textContent).toContain('排队发送')
    cleanup()
    renderInput({ busy: true, busyMode: 'steer' })
    expect(screen.getByTestId('busy-send-button').textContent).toContain('插话发送')
  })

  it('繁忙时点按钮走 primary', () => {
    const onSend = renderInput({ busy: true, busyMode: 'steer' })
    fireEvent.click(screen.getByTestId('busy-send-button'))
    expect(onSend).toHaveBeenCalledWith('primary')
  })

  it('繁忙时把两种键位就地写出来（不靠气泡）', () => {
    renderInput({ busy: true, busyMode: 'queue' })
    const hint = screen.getByTestId('busy-send-hint').textContent ?? ''
    expect(hint).toContain('排队发送')
    expect(hint).toContain('插话发送')
  })

  it('空闲时没有繁忙提示，按钮仍是发送（aria-label）', () => {
    renderInput({ busy: false })
    expect(screen.queryByTestId('busy-send-hint')).toBeNull()
    expect(screen.queryByTestId('busy-send-button')).toBeNull()
    expect(screen.getByRole('button', { name: '发送' })).toBeTruthy()
  })

  it('空草稿时 Enter 不触发发送', () => {
    const onSend = renderInput({ busy: true, value: '   ' })
    fireEvent.keyDown(screen.getByRole('textbox'), { key: 'Enter' })
    expect(onSend).not.toHaveBeenCalled()
  })
})
