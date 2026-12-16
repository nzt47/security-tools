import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import ApiTokenField from './ApiTokenField'
import { clearApiToken, getApiToken } from '@/lib/apiToken'

beforeEach(() => {
  clearApiToken()
})

afterEach(() => {
  cleanup()
  clearApiToken()
})

describe('ApiTokenField 顶栏 API 令牌入口', () => {
  it('打开面板后保存令牌（仅存 localStorage），已保存时按钮带 ✓；清除后移除', async () => {
    render(<ApiTokenField />)
    const toggle = screen.getByRole('button', { name: 'API 令牌' })
    expect(toggle.textContent).not.toContain('✓')

    fireEvent.click(toggle)
    const input = await screen.findByPlaceholderText('输入 FLASK_API_TOKEN（留空保存=清除）')
    fireEvent.change(input, { target: { value: '  tok-abc  ' } })
    fireEvent.click(screen.getByRole('button', { name: '保存' }))

    expect(getApiToken()).toBe('tok-abc')
    await waitFor(() => {
      expect(toggle.textContent).toContain('✓')
    })

    fireEvent.click(screen.getByRole('button', { name: '清除' }))
    expect(getApiToken()).toBe('')
    await waitFor(() => {
      expect(toggle.textContent).not.toContain('✓')
    })
  })
})
