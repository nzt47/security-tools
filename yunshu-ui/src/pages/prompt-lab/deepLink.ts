/**
 * 提示词实验室深链解析
 * ------------------------------------------------------------------
 * 入口：「会话任务 · 本轮装配」里的「查看完整请求 →」。
 * 形态：`#/workbench?panel=prompt-lab&tab=llm-monitor&session=<会话 id>`
 *
 * 【为什么要带 session】只跳「LLM 通信监控」Tab 还不够：台账里是**全部会话**的调用，
 * 用户还得自己从几十条里找"刚才那一轮"（2026-12-02 Owner 报的就是这个）。
 * 带上会话 id 后，面板按会话过滤 + 定位（展开并高亮）该会话最近一次调用。
 *
 * 【为什么不在页面里直接解析 location.hash】抽成纯函数才能用例覆盖边界
 * （没有 ? / tab 拼错 / session 需要 URL 解码），页面只负责把它接到 state 上。
 */

export interface PromptLabDeepLink {
  /** 合法 tab（不在名单里 ⇒ 空串：宁可停在默认 Tab，也不落到不存在的分支） */
  tab: string
  /** 要定位的会话 id（空串 = 不按会话过滤） */
  session: string
}

/** 从 location.hash 读取深链参数（纯函数、永不抛） */
export function readPromptLabDeepLink(
  hash: string,
  validTabs: readonly string[],
): PromptLabDeepLink {
  const out: PromptLabDeepLink = { tab: '', session: '' }
  try {
    const raw = String(hash || '')
    const q = raw.indexOf('?')
    if (q < 0) return out
    const params = new URLSearchParams(raw.slice(q + 1))
    const tab = (params.get('tab') || '').trim()
    const session = (params.get('session') || '').trim()
    if (tab && validTabs.includes(tab)) out.tab = tab
    if (session) out.session = session
  } catch {
    return out
  }
  return out
}
