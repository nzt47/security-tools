import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import ApiTokenGate from './ApiTokenGate'
import { clearApiToken, getApiToken } from '@/lib/apiToken'
import { promptForApiToken, resolveTokenPrompt } from '@/lib/tokenPrompt'

beforeEach(() => {
  clearApiToken()
})

afterEach(() => {
  cleanup()
  resolveTokenPrompt(null)
  clearApiToken()
})

describe('ApiTokenGate 全局 API 令牌弹层', () => {
  it('提示挂起时弹出输入框；保存后 resolve 令牌并关闭', async () => {
    render(<ApiTokenGate />)
    let pending!: Promise<string | null>
    act(() => {
      pending = promptForApiToken()
    })
    await screen.findByTestId('api-token-gate')

    fireEvent.change(screen.getByPlaceholderText('FLASK_API_TOKEN（留空保存=清除）'), {
      target: { value: '  tok-123  ' },
    })
    fireEvent.click(screen.getByText('保存并重试'))

    await expect(pending).resolves.toBe('tok-123')
    expect(getApiToken()).toBe('tok-123')
    await waitFor(() => {
      expect(screen.queryByTestId('api-token-gate')).not.toBeInTheDocument()
    })
  })

  it('取消后 resolve null，不保存令牌并关闭', async () => {
    render(<ApiTokenGate />)
    let pending!: Promise<string | null>
    act(() => {
      pending = promptForApiToken()
    })
    await screen.findByTestId('api-token-gate')

    fireEvent.click(screen.getByText('取消'))

    await expect(pending).resolves.toBeNull()
    expect(getApiToken()).toBe('')
    await waitFor(() => {
      expect(screen.queryByTestId('api-token-gate')).not.toBeInTheDocument()
    })
  })
})
