import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import { MessageInput } from './MessageInput'

afterEach(() => cleanup())

describe('MessageInput placeholder/disabled（旧会话锁定）', () => {
  it('锁定 placeholder 覆盖默认文案且输入框禁用', () => {
    render(<MessageInput value="" onChange={() => {}} onSend={() => {}} disabled placeholder="旧会话已锁定，请到续会话继续" />)
    const textarea = screen.getByRole('textbox') as HTMLTextAreaElement
    expect(textarea.disabled).toBe(true)
    expect(textarea.placeholder).toBe('旧会话已锁定，请到续会话继续')
  })
})
