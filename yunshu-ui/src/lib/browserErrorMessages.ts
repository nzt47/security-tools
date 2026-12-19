/** 浏览器遥控错误：优先按后端 error_code 的固定文案（error 已被 _sanitize 脱敏，不能用原文猜）。 */
export type BrowserErrorEnvelope = { error?: string; error_code?: string }

const FIXED: Record<string, string> = {
  browser_session_missing: '会话不存在或已过期',
  browser_target_scheme: '只允许 http/https 地址',
  browser_ssrf_guard_error: 'URL 安全校验不可用，已拒绝',
  browser_input_invalid: '输入参数不合法',
  browser_open_failed: '浏览器启动失败（详见服务日志）',
  browser_input_failed: '操作失败（详见服务日志）',
  browser_state_failed: '状态读取失败（详见服务日志）',
}

export function browserErrorText(r: BrowserErrorEnvelope | null | undefined, fallback = '操作失败'): string {
  const code = String(r?.error_code || '')
  if (code && FIXED[code]) return FIXED[code]
  if (code.startsWith('browser_ssrf_blocked_')) return '目标被 SSRF 守卫拒绝'
  const err = String(r?.error || '')
  return err || fallback
}
