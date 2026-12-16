import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  isTokenPromptPending,
  promptForApiToken,
  resolveTokenPrompt,
  subscribeTokenPrompt,
} from './tokenPrompt'

const unsubs: Array<() => void> = []
afterEach(() => {
  while (unsubs.length) unsubs.pop()!()
  resolveTokenPrompt(null)
})

describe('tokenPrompt 全局提示状态', () => {
  it('没有 host 监听时立即返回 null（不阻塞旧行为）', async () => {
    await expect(promptForApiToken()).resolves.toBeNull()
    expect(isTokenPromptPending()).toBe(false)
  })

  it('并发调用共用同一个提示，resolve 后一起结算', async () => {
    const listener = vi.fn()
    unsubs.push(subscribeTokenPrompt(listener))

    const a = promptForApiToken()
    const b = promptForApiToken()
    expect(listener).toHaveBeenCalledTimes(1)
    expect(isTokenPromptPending()).toBe(true)

    resolveTokenPrompt('tok')
    expect(listener).toHaveBeenCalledTimes(2)
    await expect(a).resolves.toBe('tok')
    await expect(b).resolves.toBe('tok')
    expect(isTokenPromptPending()).toBe(false)
  })
})
