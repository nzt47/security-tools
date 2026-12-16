import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { clearApiToken, setApiToken } from '@/lib/apiToken'
import { isTokenPromptPending, resolveTokenPrompt, subscribeTokenPrompt } from '@/lib/tokenPrompt'
import { request } from './request'

const TOKEN_401 = { detail: '缺少或无效的 API 令牌。', status: 401, title: '未授权' }

function unauthorized(config: unknown, data: unknown) {
  const err = new Error('Request failed with status code 401') as Error & {
    isAxiosError?: boolean
    config?: unknown
    response?: unknown
  }
  err.isAxiosError = true
  err.config = config
  err.response = { status: 401, statusText: 'Unauthorized', data, headers: {}, config }
  return err
}

const unsubs: Array<() => void> = []

beforeEach(() => {
  clearApiToken()
})

afterEach(() => {
  while (unsubs.length) unsubs.pop()!()
  resolveTokenPrompt(null)
  clearApiToken()
})

describe('管理后台 axios 的 API 令牌 401', () => {
  it('弹提示并保存令牌后自动重试一次，成功响应正常解包', async () => {
    const prompts = vi.fn()
    unsubs.push(
      subscribeTokenPrompt(() => {
        // 打开与结算都会通知订阅者：只统计“打开”那一次（结算时 pending 已清空）
        if (!isTokenPromptPending()) return
        prompts()
        setApiToken('new-token')
        resolveTokenPrompt('new-token')
      }),
    )
    let calls = 0
    const adapter = vi.fn(async (config: unknown) => {
      calls += 1
      if (calls === 1) throw unauthorized(config, TOKEN_401)
      return {
        data: { code: 200, data: { ok: true }, message: '' },
        status: 200,
        statusText: 'OK',
        headers: {},
        config,
      }
    })

    const res = await request({ url: '/api/test', method: 'GET', adapter: adapter as never })

    expect(res).toEqual({ ok: true })
    expect(prompts).toHaveBeenCalledTimes(1)
    expect(adapter).toHaveBeenCalledTimes(2)
  })

  it('取消提示时不重试', async () => {
    unsubs.push(subscribeTokenPrompt(() => resolveTokenPrompt(null)))
    const adapter = vi.fn(async (config: unknown) => {
      throw unauthorized(config, TOKEN_401)
    })

    await expect(request({ url: '/api/test', method: 'GET', adapter: adapter as never })).rejects.toBeTruthy()
    expect(adapter).toHaveBeenCalledTimes(1)
  })
})
