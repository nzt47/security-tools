/**
 * countTurns —— 轮次徽标的判据（2026-11-30）
 * 一条 user 消息 = 一轮；助手/工具/系统消息不计。
 */
import { describe, expect, it } from 'vitest'
import { countTurns } from './turnCount'

describe('countTurns', () => {
  it('空会话为 0', () => {
    expect(countTurns([])).toBe(0)
  })

  it('只数 user 消息', () => {
    expect(countTurns([
      { role: 'user' },
      { role: 'assistant' },
      { role: 'user' },
      { role: 'tool' },
      { role: 'system' },
    ])).toBe(2)
  })

  it('没有 user（例如只有系统提示）仍为 0', () => {
    expect(countTurns([{ role: 'system' }, { role: 'assistant' }])).toBe(0)
  })
})
