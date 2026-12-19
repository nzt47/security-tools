/** ConversionFlow 纯函数契约：8 步状态由 plan/result 字段推得。 */
import { describe, expect, it } from 'vitest'
import { conversionSteps } from './ConversionFlow'
import type { IngestPlan, IngestResult } from './api'

function p(over: Record<string, unknown> = {}): IngestPlan {
  return {
    plan_id: 'ig_1', source: {}, source_ref: 'x', adapter: 'skill_md', adapter_scores: {},
    conformance: { level: 'L1', reasons: [] },
    recommendation: { form: 'skill', reason: 'r', confidence: 0.6 },
    skill: null, actions: [], warnings: [], requires_rewrite: false, requires_confirm: true,
    rewritten: false, archive_id: '', rewrite_errors: [], dedupe: [], merge_suggestion: null,
    capability_card: { schema: 'x', id: 'a', name: 'A', description: '', version: '1', author: '',
      source: '', adapter: 'skill_md', license: '', runtime: ['python'], python_scripts: [],
      node_scripts: [], assets: { count: 2, bytes: 12, by_top: {}, by_ext: {}, names: [] },
      body_chars: 1, requires: [] },
    security: { schema: 'x', blocked: false, risk: 'low', score: 100, counts: {}, findings: [],
      scanned_parts: 1, note: '' },
    conversion: { decision: 'new_draft', label: 'x', target_id: '', reason: 'r', next_step: 'n' },
    raw: {}, ...over,
  } as unknown as IngestPlan
}

describe('conversionSteps', () => {
  it('没有计划时 8 步全部 pending', () => {
    expect(conversionSteps(null)).toHaveLength(8)
    expect(conversionSteps(null).every((s) => s.state === 'pending')).toBe(true)
  })

  it('有 plan 时：读取/资产/安全/裁决/形态 done，重写 skip，草稿与登记 pending', () => {
    const steps = conversionSteps(p())
    const by = Object.fromEntries(steps.map((s) => [s.key, s.state]))
    expect(by).toMatchObject({ read: 'done', assets: 'done', security: 'done', dedupe: 'done',
      form: 'done', rewrite: 'skip', draft: 'pending', register: 'pending' })
    expect(steps.find((s) => s.key === 'assets')?.detail).toContain('python')
  })

  it('安全 blocked → security 步 blocked；has result.draft → draft done、register action', () => {
    const blocked = conversionSteps(p({ security: { schema: 'x', blocked: true, risk: 'high', score: 0,
      counts: {}, findings: [], scanned_parts: 1, note: '' } }))
    expect(blocked.find((s) => s.key === 'security')?.state).toBe('blocked')
    const res = { draft: true, draft_id: 'draft_1', form: 'skill' } as unknown as IngestResult
    const steps = conversionSteps(p(), res)
    expect(steps.find((s) => s.key === 'draft')?.state).toBe('done')
    expect(steps.find((s) => s.key === 'draft')?.detail).toContain('draft_1')
    expect(steps.find((s) => s.key === 'register')?.state).toBe('action')
  })

  it('L2 requires_rewrite → rewrite 为 action', () => {
    const steps = conversionSteps(p({ requires_rewrite: true }))
    expect(steps.find((s) => s.key === 'rewrite')?.state).toBe('action')
  })
})
