/**
 * turnCount —— 已加载消息里的"轮次"条数（2026-11-30）
 * ------------------------------------------------------------------
 * 口径：**一条 user 消息 = 一轮**（与历史面板「N 条 · 当前会话」同一判据）。
 * 只数当前已加载的消息（历史默认最近 50 条）—— 没加载的轮次数不出来，
 * 也不该假装数得出来；要全量请看面板里的服务端大纲。
 */
export function countTurns(messages: Array<{ role?: string }> = []): number {
  let turns = 0
  for (const message of messages) {
    if (message?.role === 'user') turns += 1
  }
  return turns
}
