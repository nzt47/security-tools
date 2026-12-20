/**
 * prompt-lab 子组件与因素引擎单元测试
 * - FactorControl：四控件渲染与值回调
 * - FactorCard：自定义因素删除按钮
 * - buildPrompt：只保留会影响试跑的因素；自定义因素真正进入提示词
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, fireEvent, cleanup } from '@testing-library/react'
import FactorControl from './FactorControl'
import FactorCard from './FactorCard'
import {
  CATEGORIES,
  DEFAULT_FACTORS,
  DEFAULT_VALUES,
  allFactors,
  buildPrompt,
  exportJson,
  factorHighlightText,
  personalityStyleText,
  requestSummaryOf,
} from '../../lib/promptFactors'
import type { FactorValue, PromptFactorDef } from '../../lib/promptFactorTypes'

afterEach(cleanup)

describe('FactorControl', () => {
  it('slider 渲染并回调数值', () => {
    const onChange = vi.fn()
    const def: PromptFactorDef = {
      id: 't', category: 'model', name: '温度', desc: '', control: 'slider',
      defaultValue: 0.5, min: 0, max: 1, step: 0.1,
    }
    render(<FactorControl def={def} value={0.5} onChange={onChange} />)
    const slider = screen.getByRole('slider', { name: '温度' })
    fireEvent.change(slider, { target: { value: '0.8' } })
    expect(onChange).toHaveBeenCalledWith(0.8)
  })

  it('slider 带左右端文案时一并渲染（人格 6 维）', () => {
    const def: PromptFactorDef = {
      id: 'personality.tone', category: 'personality', name: '语气', desc: '', control: 'slider',
      defaultValue: 0.6, min: 0, max: 1, step: 0.01, leftLabel: '正式', rightLabel: '随意',
    }
    render(<FactorControl def={def} value={0.6} onChange={vi.fn()} />)
    expect(screen.getByText('正式')).toBeInTheDocument()
    expect(screen.getByText('随意')).toBeInTheDocument()
  })

  it('select 渲染并回调选项值', () => {
    const onChange = vi.fn()
    const def: PromptFactorDef = {
      id: 's', category: 'prompt', name: '语气', desc: '', control: 'select',
      defaultValue: 'formal',
      options: [{ value: 'formal', label: '正式' }, { value: 'casual', label: '随意' }],
    }
    render(<FactorControl def={def} value="formal" onChange={onChange} />)
    fireEvent.change(screen.getByRole('combobox', { name: '语气' }), { target: { value: 'casual' } })
    expect(onChange).toHaveBeenCalledWith('casual')
  })

  it('toggle 渲染并切换布尔值', () => {
    const onChange = vi.fn()
    const def: PromptFactorDef = {
      id: 'tg', category: 'prompt', name: '联网搜索', desc: '', control: 'toggle', defaultValue: false,
    }
    render(<FactorControl def={def} value={false} onChange={onChange} />)
    const sw = screen.getByRole('switch', { name: '联网搜索' })
    expect(sw.getAttribute('aria-checked')).toBe('false')
    fireEvent.click(sw)
    expect(onChange).toHaveBeenCalledWith(true)
  })
})

describe('FactorCard', () => {
  it('自定义因素显示删除按钮，点击触发 onRemove', () => {
    const onRemove = vi.fn()
    const def: PromptFactorDef = {
      id: 'c1', category: 'prompt', name: '自定义', desc: '测试', control: 'text', defaultValue: '', custom: true,
    }
    render(<FactorCard def={def} value="" onChange={vi.fn()} onRemove={onRemove} />)
    fireEvent.click(screen.getByRole('button', { name: '删除此自定义因素' }))
    expect(onRemove).toHaveBeenCalledWith('c1')
  })
})

describe('提示词影响因素：只保留真实作用于试跑的因素', () => {
  it('三类因素与 13 个默认项；旧的自评分/历史长度/未接线项已移除', () => {
    expect(CATEGORIES.map((c) => c.id)).toEqual(['prompt', 'model', 'personality'])
    expect(DEFAULT_FACTORS).toHaveLength(13)
    const ids = new Set(DEFAULT_FACTORS.map((f) => f.id))
    for (const removed of [
      'clarity', 'context_completeness', 'task_clarity', 'word_precision', 'sentence_complexity',
      'history_len', 'relevance', 'creativity', 'accuracy',
    ]) expect(ids.has(removed), '旧假因素仍在 DEFAULT_FACTORS：' + removed).toBe(false)
    expect(ids.has('task_instruction')).toBe(true)
  })

  it('每个提示词内容/人格因素改变默认值后，buildPrompt 的输出都会改变', () => {
    const base = buildPrompt(DEFAULT_VALUES)
    for (const def of DEFAULT_FACTORS.filter((f) => f.category !== 'model')) {
      let next: FactorValue
      if (def.control === 'toggle') next = !def.defaultValue
      else if (def.control === 'select') next = def.options?.find((o) => o.value !== def.defaultValue)?.value ?? ''
      else if (def.control === 'slider') {
        const n = Number(def.defaultValue)
        next = n === def.max ? Number(def.min) : Math.min(Number(def.max), n + Number(def.step ?? 1))
      } else next = String(def.defaultValue) + '（变更）'
      expect(next, '没有构造出不同的值：' + def.id).not.toEqual(def.defaultValue)
      expect(buildPrompt({ ...DEFAULT_VALUES, [def.id]: next }), '调了也不影响试跑提示词：' + def.id).not.toBe(base)
    }
  })

  it('模型参数不写进提示词文本；缺失的旧 id 回退默认也不会崩', () => {
    const base = buildPrompt(DEFAULT_VALUES)
    expect(base).not.toContain('temperature=')
    expect(base).not.toContain('指令明确度')
    const dirty = { ...DEFAULT_VALUES, clarity: 100, history_len: 50 } as Record<string, FactorValue>
    expect(buildPrompt(dirty)).toBe(base)
  })

  it('人格 6 维以带两端语义的数值进入试跑提示词（任一值改动，文本改变）', () => {
    const text = personalityStyleText(DEFAULT_VALUES)
    expect(text).toContain('语气（0 = 正式，1 = 随意）：0.60')
    expect(buildPrompt({ ...DEFAULT_VALUES, 'personality.humor': 0.31 })).not.toBe(buildPrompt(DEFAULT_VALUES))
  })

  it('自定义因素真正追加为「自定义补充」；缺省不传不进提示词', () => {
    const cf: PromptFactorDef = {
      id: 'custom-cite', category: 'prompt', name: '引用约束', desc: '测试', control: 'text',
      defaultValue: '不编造来源', custom: true,
    }
    const values = { ...DEFAULT_VALUES, 'custom-cite': '必须标注来源' }
    expect(allFactors([cf])).toHaveLength(14)
    expect(buildPrompt(values, [cf])).toContain('## 自定义补充')
    expect(buildPrompt(values, [cf])).toContain('- 引用约束：必须标注来源')
    expect(buildPrompt(values)).not.toContain('## 自定义补充')
  })

  it('JSON 导出使用新名称、说明仅试跑且包含实际自定义补充', () => {
    const cf: PromptFactorDef = {
      id: 'custom-one', category: 'prompt', name: '输出语言', desc: '', control: 'text',
      defaultValue: '中文', custom: true,
    }
    const out = JSON.parse(exportJson({ ...DEFAULT_VALUES, 'custom-one': '英文' }, [cf], 'SYS', 32768))
    expect(out.app).toBe('云枢 · 提示词影响因素')
    expect(out.scope).toContain('仅本页试跑')
    expect(out.prompt).toContain('- 输出语言：英文')
    expect(out.scope).not.toBe('线上生效')
  })

  it('因素 → 预览高亮片段：每段都真实出现在 buildPrompt / 请求参数里；关闭/空值不高亮', () => {
    const prompt = buildPrompt(DEFAULT_VALUES)
    for (const def of DEFAULT_FACTORS.filter((f) => f.category !== 'model')) {
      const snippet = factorHighlightText(def.id, DEFAULT_VALUES)
      expect(snippet, '默认值下应有高亮片段：' + def.id).toBeTruthy()
      expect(prompt, '高亮片段必须是试跑提示词原文的子串：' + def.id).toContain(snippet)
    }
    expect(factorHighlightText('role_setting', DEFAULT_VALUES)).toBe('## 角色\n你是一位资深技术顾问')
    expect(factorHighlightText('personality.tone', DEFAULT_VALUES)).toBe('- 语气（0 = 正式，1 = 随意）：0.60')
    expect(factorHighlightText('background_inject', { ...DEFAULT_VALUES, background_inject: false })).toBe('')
    expect(factorHighlightText('task_instruction', { ...DEFAULT_VALUES, task_instruction: '' })).toBe('')
    expect(factorHighlightText('temperature', DEFAULT_VALUES)).toBe('temperature=0.7')
    expect(factorHighlightText('top_p', DEFAULT_VALUES)).toBe('top_p=0.90')
    expect(factorHighlightText('max_tokens', DEFAULT_VALUES)).toBe('max_tokens=2048')
    expect(requestSummaryOf(DEFAULT_VALUES)).toBe('temperature=0.7 · top_p=0.90 · max_tokens=2048')

    const cf: PromptFactorDef = {
      id: 'custom-cite', category: 'prompt', name: '引用约束', desc: '测试', control: 'text',
      defaultValue: '不编造来源', custom: true,
    }
    const values = { ...DEFAULT_VALUES, 'custom-cite': '必须标注来源' }
    expect(factorHighlightText('custom-cite', values, [cf])).toBe('- 引用约束：必须标注来源')
    expect(buildPrompt(values, [cf])).toContain('- 引用约束：必须标注来源')
  })
})
