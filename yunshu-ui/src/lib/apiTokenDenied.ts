/**
 * 识别「缺少或无效的 API 令牌」的 401 载荷。
 *
 * 为什么不能只看状态码：401 也可能是管理后台登录态失效（登录过期走登出跳登录），
 * 两者处置完全不同。后端统一错误模型的 detail 才是判据；这里在已解析对象或原始
 * 文本里递归收集字符串再匹配（兼容 JSON 里 \uXXXX 转义的中文）。
 */
const API_TOKEN_DENIED_RE = /API\s*令牌|api[\s_-]*token/i

function collectStrings(value: unknown, depth: number, out: string[]): void {
  if (typeof value === 'string') {
    out.push(value)
    return
  }
  if (depth <= 0) return
  if (Array.isArray(value)) {
    for (const item of value.slice(0, 20)) collectStrings(item, depth - 1, out)
    return
  }
  if (value && typeof value === 'object') {
    for (const key of Object.keys(value as Record<string, unknown>).slice(0, 30)) {
      collectStrings((value as Record<string, unknown>)[key], depth - 1, out)
    }
  }
}

/** 任意响应载荷（对象 / 字符串 / 数组）是否明确指向 API 令牌问题 */
export function payloadLooksLikeApiTokenDenied(payload: unknown): boolean {
  const strings: string[] = []
  collectStrings(payload, 4, strings)
  return strings.some((s) => API_TOKEN_DENIED_RE.test(s))
}
