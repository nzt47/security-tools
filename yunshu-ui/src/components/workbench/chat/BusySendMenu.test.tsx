/**
 * BusySendMenu · 「繁忙时的发送行为」下拉（2026-12-13，对齐 DSH settings.enter）
 * ---------------------------------------------------------------------------
 * 钉住：默认「排队发送」；展开两档且说明里讲清代价；选择写回 useChatPrefsStore（持久化）。
 */
import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { BusySendMenu } from './BusySendMenu'
import { useChatPrefsStore } from '../../../stores/useChatPrefsStore'

afterEach(() => {
  cleanup()
  useChatPrefsStore.setState({ busySend: 'queue' })
})

describe('BusySendMenu · 繁忙时的发送行为', () => {
  it('默认排队发送', () => {
    render(<BusySendMenu />)
    expect(screen.getByText('繁忙时：排队发送')).toBeTruthy()
  })

  it('展开两档并写回 store', () => {
    render(<BusySendMenu />)
    fireEvent.click(screen.getByTestId('busy-send-menu'))
    expect(screen.getByTestId('busy-send-queue')).toBeTruthy()
    expect(screen.getByTestId('busy-send-steer')).toBeTruthy()
    fireEvent.click(screen.getByTestId('busy-send-steer'))
    expect(useChatPrefsStore.getState().busySend).toBe('steer')
  })

  it('选择后按钮文案随之更新', () => {
    render(<BusySendMenu />)
    fireEvent.click(screen.getByTestId('busy-send-menu'))
    fireEvent.click(screen.getByTestId('busy-send-steer'))
    expect(screen.getByText('繁忙时：插话发送')).toBeTruthy()
  })
})
