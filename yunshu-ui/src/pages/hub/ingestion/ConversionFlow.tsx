/**
 * 转换过程一览（2026-12-19）：把「从来源到可用能力」的每一步摊开在预览上方。
 *
 * 只读展示 IngestPlan / IngestResult 已有事实，不发明状态、不复制后端判定：
 * 「完成 / 待进行 / 需处理 / 已阻断 / 跳过」由字段推得；缺字段 = 还没走到。
 */
import { AlertTriangle, CheckCircle2, CircleDashed, MinusCircle } from 'lucide-react'
import { Badge } from '../components/ui'
import type { IngestPlan, IngestResult } from './api'

export type FlowState = 'done' | 'pending' | 'blocked' | 'action' | 'skip'

export interface FlowStep {
  key: string
  label: string
  state: FlowState
  detail: string
}

export const FLOW_STATE_LABEL: Record<FlowState, string> = {
  done: '完成', pending: '待进行', blocked: '已阻断', action: '需处理', skip: '跳过',
}

const TONE: Record<FlowState, 'green' | 'slate' | 'red' | 'amber'> = {
  done: 'green', pending: 'slate', blocked: 'red', action: 'amber', skip: 'slate',
}

/** 纯函数：由 plan/result 推 8 步状态（可单测；不读 DOM、不发请求）。 */
export function conversionSteps(plan: IngestPlan | null, result?: IngestResult | null): FlowStep[] {
  if (!plan) {
    return [
      { key: 'read', label: '① 读取来源', state: 'pending', detail: '选择来源并点「预览计划」' },
      { key: 'assets', label: '② 资产 / 能力卡', state: 'pending', detail: '等预览后出能力卡' },
      { key: 'security', label: '③ 安全体检', state: 'pending', detail: '静态扫描，不执行来源脚本' },
      { key: 'dedupe', label: '④ 对比裁决', state: 'pending', detail: '对比既有能力后给裁决' },
      { key: 'form', label: '⑤ 形态', state: 'pending', detail: '技能 / 工具骨架 / 工作流骨架' },
      { key: 'rewrite', label: '⑥ 重写', state: 'pending', detail: '仅 L2 需要 LLM 重写' },
      { key: 'draft', label: '⑦ 生成草稿', state: 'pending', detail: '确认落库后写入隔离草稿' },
      { key: 'register', label: '⑧ 登记 / 启用', state: 'pending', detail: '转化评审或下方一键启用' },
    ]
  }
  const card = plan.capability_card
  const sec = plan.security
  const conv = plan.conversion
  const steps: FlowStep[] = []
  steps.push({ key: 'read', label: '① 读取来源', state: 'done',
    detail: `${plan.adapter} · ${plan.conformance.level}${plan.rewritten ? ' · 已重写' : ''}` })
  steps.push(card ? { key: 'assets', label: '② 资产 / 能力卡', state: 'done',
    detail: `${card.runtime.join(' + ') || 'text'} · 资产 ${card.assets.count} 个 / ${card.assets.bytes} 字节` }
    : { key: 'assets', label: '② 资产 / 能力卡', state: 'pending', detail: '未生成能力卡' })
  steps.push(sec ? { key: 'security', label: '③ 安全体检',
    state: sec.blocked ? 'blocked' : 'done',
    detail: `${sec.risk} · ${sec.score} 分 · finding ${sec.findings.length}` }
    : { key: 'security', label: '③ 安全体检', state: 'pending', detail: '未出安全体检' })
  steps.push({ key: 'dedupe', label: '④ 对比裁决',
    state: conv?.decision === 'blocked' ? 'blocked' : 'done',
    detail: `${conv?.decision || '未裁决'} · 去重 ${plan.dedupe.length} 条` })
  steps.push({ key: 'form', label: '⑤ 形态', state: 'done',
    detail: `推荐 ${plan.recommendation.form} · 置信度 ${plan.recommendation.confidence}` })
  steps.push(plan.rewritten
    ? { key: 'rewrite', label: '⑥ 重写', state: 'done', detail: 'LLM 重写完成' }
    : plan.requires_rewrite
      ? { key: 'rewrite', label: '⑥ 重写', state: 'action', detail: '需点「LLM 重写并预览」' }
      : { key: 'rewrite', label: '⑥ 重写', state: 'skip', detail: '无需重写' })
  steps.push(result?.draft
    ? { key: 'draft', label: '⑦ 生成草稿', state: 'done',
        detail: `${result.form} · ${result.draft_id || result.draft_dir || '已写入隔离区'}` }
    : result
      ? { key: 'draft', label: '⑦ 生成草稿', state: 'skip', detail: '本次没有落草稿' }
      : { key: 'draft', label: '⑦ 生成草稿', state: 'pending', detail: '确认落库后写入隔离草稿' })
  steps.push(result?.draft
    ? { key: 'register', label: '⑧ 登记 / 启用', state: 'action', detail: '可点下方「登记」「登记并启用」' }
    : { key: 'register', label: '⑧ 登记 / 启用', state: 'pending', detail: '草稿生成后才可登记（转化评审）' })
  return steps
}

function StepIcon({ state }: { state: FlowState }) {
  if (state === 'done') return <CheckCircle2 size={12} className="shrink-0 text-emerald-400" />
  if (state === 'blocked') return <AlertTriangle size={12} className="shrink-0 text-rose-400" />
  if (state === 'action') return <AlertTriangle size={12} className="shrink-0 text-amber-400" />
  if (state === 'skip') return <MinusCircle size={12} className="shrink-0 text-slate-600" />
  return <CircleDashed size={12} className="shrink-0 text-slate-600" />
}

export default function ConversionFlow({ plan, result }: { plan: IngestPlan | null; result?: IngestResult | null }) {
  const steps = conversionSteps(plan, result)
  return (
    <div className="rounded-sm border border-slate-800 bg-slate-950/50 p-2" data-testid="conversion-flow">
      <div className="mb-1 flex flex-wrap items-center gap-1.5 text-caption text-slate-300">
        <span className="font-medium">转换过程</span>
        <span className="text-micro text-slate-500">从来源到登记，每一步都摊开；未走到的步骤显示为「待进行」</span>
      </div>
      <ol className="grid gap-1 sm:grid-cols-2 xl:grid-cols-4">
        {steps.map((s) => (
          <li key={s.key} data-state={s.state} className="rounded-sm border border-slate-800/70 px-2 py-1">
            <div className="flex flex-wrap items-center gap-1.5">
              <StepIcon state={s.state} />
              <span className="text-caption text-slate-200">{s.label}</span>
              <Badge color={TONE[s.state]}>{FLOW_STATE_LABEL[s.state]}</Badge>
            </div>
            <p className="mt-0.5 break-words text-micro leading-4 text-slate-500">{s.detail}</p>
          </li>
        ))}
      </ol>
    </div>
  )
}
