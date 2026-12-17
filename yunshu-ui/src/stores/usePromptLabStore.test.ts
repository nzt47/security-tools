/**
 * 提示词影响因素 store · localStorage 兼容回归（2026-12-17）
 * 旧 hydrate 只把默认因素当 values 白名单 ⇒ 自定义值刷新即丢；
 * 旧 resetValues 只给默认值 ⇒ 自定义值被删。两条均锁回归。
 */
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { usePromptLabStore } from './usePromptLabStore'
import { DEFAULT_VALUES } from '../lib/promptFactors'
import type { PromptFactorDef } from '../lib/promptFactorTypes'

const KEY = 'yunshu:prompt-lab:v1'

beforeEach(() => localStorage.removeItem(KEY))
afterEach(() => {
  localStorage.removeItem(KEY)
  usePromptLabStore.setState({ values: { ...DEFAULT_VALUES }, customFactors: [] })
})

describe('usePromptLabStore 持久化/重置', () => {
  it('hydrate 用 customFactors 白名单恢复自定义值，并把旧分类迁移到 prompt', async () => {
    const cf = {
      id: 'custom-cite', category: 'structure', name: '引用约束', desc: '要保留的值', control: 'text',
      defaultValue: '不要改', custom: true,
    } as unknown as PromptFactorDef
    localStorage.setItem(KEY, JSON.stringify({
      state: {
        values: { 'custom-cite': '英文', clarity: 99, temperature: 1.2 },
        customFactors: [cf],
      },
      version: 1,
    }))
    await usePromptLabStore.persist.rehydrate()
    const s = usePromptLabStore.getState()
    expect(s.values['custom-cite']).toBe('英文')
    expect(s.values.temperature).toBe(1.2)
    expect(s.values).not.toHaveProperty('clarity')
    expect(s.customFactors[0].category).toBe('prompt')
    expect(s.customFactors[0].custom).toBe(true)
  })

  it('resetValues 把所有值回到默认，自定义因素保留了定义并只回到自己的默认值', () => {
    const store = usePromptLabStore.getState()
    store.addCustomFactor({
      id: 'custom-lang', category: 'prompt', name: '输出语言', desc: '', control: 'text',
      defaultValue: '中文',
    })
    usePromptLabStore.setState({ values: { ...DEFAULT_VALUES, 'custom-lang': '英文' } })
    usePromptLabStore.getState().resetValues()
    const s = usePromptLabStore.getState()
    expect(s.values['custom-lang']).toBe('中文')
    expect(s.customFactors.some((f) => f.id === 'custom-lang')).toBe(true)
    expect(s.values.temperature).toBe(DEFAULT_VALUES.temperature)
  })
})
