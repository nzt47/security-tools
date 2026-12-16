import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { clearApiToken, getApiToken, setApiToken } from './apiToken'
import { createAuthGatedFetch } from './fetchAuthGate'
import { isTokenPromptPending, resolveTokenPrompt, subscribeTokenPrompt } from './tokenPrompt'

function makeResponse(status: number, body: unknown): Response {
  const text = JSON.stringify(body)
  const make = () => ({
    status,
    ok: status >= 200 && status < 300,
    headers: { get: (name: string) => (name.toLowerCase() === 'content-type' ? 'application/json' : null) },
    clone: () => make(),
    text: async () => text,
    json: async () => JSON.parse(text),
  })
  return make() as unknown as Response
}

const TOKEN_401 = { detail: '缺少或无效的 API 令牌。', status: 401, title: '未授权' }

const unsubs: Array<() => void> = []
function track(unsub: () => void): () => void {
  unsubs.push(unsub)
  return unsub
}

beforeEach(() => {
  clearApiToken()
})

afterEach(() => {
  while (unsubs.length) unsubs.pop()!()
  resolveTokenPrompt(null)
  clearApiToken()
})

function saveOnPrompt(token: string): ReturnType<typeof vi.fn> {
  const promptOpens = vi.fn()
  track(subscribeTokenPrompt(() => {
    // 打开与结算都会通知订阅者：只统计“打开”那一次（结算时 pending 已清空）
    if (!isTokenPromptPending()) return
    promptOpens()
    setApiToken(token)
    resolveTokenPrompt(token)
  }))
  return promptOpens
}

describe('全局 fetch 401 令牌门禁', () => {
  it('401 明确是 API 令牌时弹提示，保存后带新令牌重试原请求（保留 method/body）', async () => {
    setApiToken('old-token')
    const listener = saveOnPrompt('new-token')
    const calls: Array<{ input: RequestInfo | URL; init?: RequestInit }> = []
    const original = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      calls.push({ input, init })
      return calls.length === 1 ? makeResponse(401, TOKEN_401) : makeResponse(200, { ok: true })
    })
    const gated = createAuthGatedFetch(original as unknown as typeof fetch)

    const res = await gated('/api/cp/settings', {
      method: 'POST',
      headers: { Authorization: 'Bearer old-token', 'Content-Type': 'application/json' },
      body: JSON.stringify({ a: 1 }),
    })

    expect(res.status).toBe(200)
    expect(listener).toHaveBeenCalledTimes(1)
    expect(original).toHaveBeenCalledTimes(2)
    const retry = calls[1].init
    expect(retry?.method).toBe('POST')
    expect(retry?.body).toBe(JSON.stringify({ a: 1 }))
    expect((retry?.headers as Record<string, string>).Authorization).toBe('Bearer new-token')
    expect(getApiToken()).toBe('new-token')
  })

  it('非 API 令牌的 401（如登录过期）不弹提示、不重试', async () => {
    const listener = vi.fn()
    track(subscribeTokenPrompt(listener))
    const original = vi.fn(async () => makeResponse(401, { code: 401, message: '登录已过期' }))
    const gated = createAuthGatedFetch(original as unknown as typeof fetch)

    const res = await gated('/api/admin/info')

    expect(res.status).toBe(401)
    expect(listener).not.toHaveBeenCalled()
    expect(original).toHaveBeenCalledTimes(1)
  })

  it('取消提示直接返回原 401，不重试', async () => {
    track(subscribeTokenPrompt(() => resolveTokenPrompt(null)))
    const original = vi.fn(async () => makeResponse(401, TOKEN_401))
    const gated = createAuthGatedFetch(original as unknown as typeof fetch)

    const res = await gated('/api/cp/settings')

    expect(res.status).toBe(401)
    expect(original).toHaveBeenCalledTimes(1)
  })

  it('已有 X-API-Token 时只更新该头，保留管理后台的 Authorization 会话令牌', async () => {
    setApiToken('old-token')
    saveOnPrompt('new-token')
    const calls: Array<{ init?: RequestInit }> = []
    const original = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      calls.push({ init })
      return calls.length === 1 ? makeResponse(401, TOKEN_401) : makeResponse(200, { ok: true })
    })
    const gated = createAuthGatedFetch(original as unknown as typeof fetch)

    await gated('/api/admin/items', {
      headers: { Authorization: 'Bearer session-token', 'X-API-Token': 'old-token' },
    })

    const retryHeaders = calls[1].init?.headers as Record<string, string>
    expect(retryHeaders['X-API-Token']).toBe('new-token')
    expect(retryHeaders.Authorization).toBe('Bearer session-token')
  })

  it('并发 401 共用一次提示；保存后两个请求都自动重试', async () => {
    setApiToken('old-token')
    const promptOpens = vi.fn()
    track(subscribeTokenPrompt(() => {
      if (isTokenPromptPending()) promptOpens()
    }))
    let calls = 0
    const original = vi.fn(async () => {
      calls += 1
      return calls <= 2 ? makeResponse(401, TOKEN_401) : makeResponse(200, { ok: true })
    })
    const gated = createAuthGatedFetch(original as unknown as typeof fetch)

    const p1 = gated('/api/a', { headers: { Authorization: 'Bearer old-token' } })
    const p2 = gated('/api/b', { headers: { Authorization: 'Bearer old-token' } })
    await vi.waitFor(() => {
      expect(original).toHaveBeenCalledTimes(2)
      expect(promptOpens).toHaveBeenCalledTimes(1)
    })
    setApiToken('new-token')
    resolveTokenPrompt('new-token')

    const [r1, r2] = await Promise.all([p1, p2])
    expect(r1.status).toBe(200)
    expect(r2.status).toBe(200)
    expect(promptOpens).toHaveBeenCalledTimes(1)
    expect(original).toHaveBeenCalledTimes(4)
  })
})
