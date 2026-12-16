/**
 * 全局 fetch 401 令牌门禁（Owner 2026-12-16 B）
 * ---------------------------------------------------------------
 * 任一页面（hubGet/hubPost、apiClient、envelope、SSE、下载、各组件直接 fetch…）
 * 的 same-origin 请求返回 401，且响应体明确是「缺少或无效的 API 令牌」时：
 *   1. 请求令牌（全局 <ApiTokenGate /> 弹框；并发 401 共用一次提示）；
 *   2. 保存后带新令牌**重试原请求一次**，调用方直接拿到重试结果（看不到 401）；
 *   3. 取消则原样返回第一次 401，保持既有错误提示。
 *
 * 边界：
 * - 只在浏览器 main.tsx 安装（不在单测/脚本里劫持 fetch）；
 * - 不是 API 令牌问题的 401（如管理后台登录过期）不提示、不重试；
 * - 流式 body（ReadableStream）不重试（无法重放）；重试请求直接走原 fetch，绝不递归。
 */
import { getApiToken } from './apiToken'
import { payloadLooksLikeApiTokenDenied } from './apiTokenDenied'
import { promptForApiToken } from './tokenPrompt'

const WINDOW_FLAG = '__yunshuFetchAuthGateInstalled'

function requestUrl(input: RequestInfo | URL): string {
  if (typeof input === 'string') return input
  if (typeof URL !== 'undefined' && input instanceof URL) return input.href
  return (input as Request).url
}

function isSameOriginRequest(input: RequestInfo | URL): boolean {
  try {
    const url = new URL(requestUrl(input), window.location.origin)
    return url.origin === window.location.origin
  } catch {
    return false
  }
}

async function isApiTokenDeniedResponse(res: Response): Promise<boolean> {
  let text = ''
  try {
    const clone = typeof res.clone === 'function' ? res.clone() : res
    text = await clone.text()
  } catch {
    return false
  }
  if (!text) return false
  if (payloadLooksLikeApiTokenDenied(text)) return true
  try {
    return payloadLooksLikeApiTokenDenied(JSON.parse(text))
  } catch {
    return false
  }
}

function headersToObject(headers: HeadersInit | undefined): Record<string, string> {
  const out: Record<string, string> = {}
  if (!headers) return out
  if (typeof Headers !== 'undefined' && headers instanceof Headers) {
    headers.forEach((value, key) => {
      out[key] = value
    })
    return out
  }
  if (Array.isArray(headers)) {
    for (const [key, value] of headers) out[key] = value
    return out
  }
  return { ...(headers as Record<string, string>) }
}

function getHeaderKey(headers: Record<string, string>, wanted: string): string | null {
  const lower = wanted.toLowerCase()
  return Object.keys(headers).find((key) => key.toLowerCase() === lower) ?? null
}

/** 把新令牌放进重试请求头：已有 X-API-Token 就只换它；只有 API 令牌的 Authorization 才替换 */
function applyApiToken(headers: Record<string, string>, beforeToken: string, newToken: string): void {
  const xKey = getHeaderKey(headers, 'X-API-Token')
  if (xKey) {
    headers[xKey] = newToken
    return
  }
  const authKey = getHeaderKey(headers, 'Authorization')
  if (authKey) {
    const current = headers[authKey]
    if (!beforeToken || current === `Bearer ${beforeToken}`) {
      headers[authKey] = `Bearer ${newToken}`
    } else {
      // 别的 Authorization（如管理后台会话令牌）：让后端在 Authorization 未通过时回退到 X-API-Token
      headers['X-API-Token'] = newToken
    }
    return
  }
  headers['Authorization'] = `Bearer ${newToken}`
}

function createAuthGatedFetch(originalFetch: typeof fetch): typeof fetch {
  return async function authGatedFetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
    const isRequest = typeof Request !== 'undefined' && input instanceof Request
    // Request 的 body 只能消费一次：先克隆，重试时用这个未消费的副本
    const retryInput = isRequest ? (input as Request).clone() : input
    const tokenAtSend = getApiToken()
    const first = await originalFetch(input, init)
    if (first.status !== 401 || !isSameOriginRequest(input)) return first
    if (!(await isApiTokenDeniedResponse(first))) return first

    let token = ''
    const current = getApiToken()
    if (current && current !== tokenAtSend) {
      // 同一个 401 到达前，别的请求的提示已经保存了新令牌：直接用它重试，不再弹第二次
      token = current
    } else {
      const entered = await promptForApiToken()
      if (!entered) return first
      token = entered
    }

    // 流式 body 无法重放
    const body = !isRequest ? init?.body : undefined
    if (body != null && typeof (body as { getReader?: unknown }).getReader === 'function') {
      return first
    }

    const baseHeaders = isRequest
      ? {
          ...headersToObject((retryInput as Request).headers),
          ...headersToObject(init?.headers),
        }
      : headersToObject(init?.headers)
    applyApiToken(baseHeaders, tokenAtSend, token)

    if (isRequest) {
      const retryRequest = new Request(retryInput as Request, { ...init, headers: baseHeaders })
      return originalFetch(retryRequest)
    }
    return originalFetch(retryInput, { ...init, headers: baseHeaders })
  } as typeof fetch
}

export { createAuthGatedFetch }

/**
 * 在浏览器入口安装全局门禁；返回卸载函数（测试/HMR 用）。
 * 已安装时幂等返回空操作。
 */
export function installFetchAuthGate(): () => void {
  if (typeof window === 'undefined' || typeof window.fetch !== 'function') return () => {}
  const w = window as unknown as Record<string, unknown>
  if (w[WINDOW_FLAG]) return () => {}
  const original = window.fetch.bind(window)
  const wrapped = createAuthGatedFetch(original)
  window.fetch = wrapped
  w[WINDOW_FLAG] = true
  return () => {
    if (window.fetch === wrapped) {
      window.fetch = original
      w[WINDOW_FLAG] = false
    }
  }
}
