/**
 * 全局 API 令牌提示状态（Owner 2026-12-16：任意页面 401 时弹出令牌输入）
 * ---------------------------------------------------------------
 * 为什么独立成模块：fetch 401 门禁（lib/fetchAuthGate）与管理后台 axios 拦截器
 * 都会请求令牌；真正渲染输入框的是全局挂载的 <ApiTokenGate />（main.tsx）。
 * 多个并发 401 共用同一个提示（只弹一次），保存/取消后一起结算。
 *
 * 没有 host 监听时立即返回 null —— 单测、脱离主应用的脚本不会因为等不到输入而卡死。
 */

type TokenPromptListener = () => void

interface PendingPrompt {
  promise: Promise<string | null>
  resolve: (token: string | null) => void
}

let pending: PendingPrompt | null = null
const listeners = new Set<TokenPromptListener>()

/** 订阅提示状态变化（全局 host 挂载时注册）；返回取消订阅函数 */
export function subscribeTokenPrompt(listener: TokenPromptListener): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

/** 是否正有提示在等待用户输入 */
export function isTokenPromptPending(): boolean {
  return pending !== null
}

/** 请求用户输入 API 令牌；并发调用共用同一个提示 */
export function promptForApiToken(): Promise<string | null> {
  if (pending) return pending.promise
  if (listeners.size === 0) return Promise.resolve(null)
  let resolve!: (token: string | null) => void
  const promise = new Promise<string | null>((r) => {
    resolve = r
  })
  pending = { promise, resolve }
  for (const listener of Array.from(listeners)) {
    try {
      listener()
    } catch {
      /* 单个监听器失败不影响其它订阅者 */
    }
  }
  return promise
}

/** 用户在提示里保存/取消后结算；重复调用安全 */
export function resolveTokenPrompt(token: string | null): void {
  const current = pending
  if (!current) return
  pending = null
  for (const listener of Array.from(listeners)) {
    try {
      listener()
    } catch {
      /* ignore */
    }
  }
  current.resolve(token)
}
