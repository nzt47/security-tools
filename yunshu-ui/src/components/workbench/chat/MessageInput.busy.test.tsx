/**
 * MessageInput · 繁忙时的双键位发送（2026-12-13）
 * ----------------------------------------------------------
 * 钉住（2026-12-13 去掉模式开关后的固定语义）：
 *  · 繁忙时输入框仍可用；Enter = primary（**排队**），⌘/Ctrl+Enter = alternate（**插话**）；
 *  · 按钮固定写「排队发送」（不再随偏好变），点它走 primary；
 *  · 两种键位就地写出来（气泡在输入区会被挡住，见封装规范 §3·贰 硬规则 3）；
 *  · 空闲时按钮仍是普通「发送」，没有繁忙提示。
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

describe('MessageInput · 繁忙时双键位', () => {
  it('繁忙时 Enter = primary（排队）', () => {
    const onSend = renderInput({ busy: true })
    fireEvent.keyDown(screen.getByRole('textbox'), { key: 'Enter' })
    expect(onSend).toHaveBeenCalledWith('primary')
  })

  it('繁忙时 ⌘/Ctrl+Enter = alternate（插话）', () => {
    const onSend = renderInput({ busy: true })
    fireEvent.keyDown(screen.getByRole('textbox'), { key: 'Enter', ctrlKey: true })
    expect(onSend).toHaveBeenCalledWith('alternate')
  })

  it('繁忙时按钮固定写「排队发送」', () => {
    renderInput({ busy: true })
    expect(screen.getByTestId('busy-send-button').textContent).toContain('排队发送')
  })

  it('繁忙时点按钮走 primary', () => {
    const onSend = renderInput({ busy: true })
    fireEvent.click(screen.getByTestId('busy-send-button'))
    expect(onSend).toHaveBeenCalledWith('primary')
  })

  it('繁忙时把两种键位就地写出来（不靠气泡）', () => {
    renderInput({ busy: true })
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
