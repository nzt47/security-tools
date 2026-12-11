/**
 * 语义与规划 —— 语义层热更 / 规划引擎开关（2 条）
 * ------------------------------------------------------------------
 *   GET  /api/orchestrator/semantic-config   当前生效语义层配置 + API 覆盖层
 *   POST /api/orchestrator/semantic-config   热更（只接受已知键，类型+范围严格校验）
 *   POST /api/planning/toggle                规划引擎运行开关（热生效）
 *
 * 【IA 复核 2026-12-09】原「编排与蒸馏」三块按语义拆开：
 *   · 语义层检索参数 / 规划引擎开关 = 系统运行行为 ⇒ 留在「调度与开关」
 *   · 知识/素材 → workflow/skill = 能力获取 ⇒ 移到「能力获取 · 过程蒸馏」
 * 这样「能力获取」有外来获取 + 内部蒸馏两个入口，「调度与开关」只留运行参数与开关。
 *
 * 【为什么"规划开关"要写明不持久】后端把它做成运行期翻转（_planning_enabled），
 * 重启后以 config.yaml 为准。不写清楚，用户会以为关掉就永久关了。
 */
import { useCallback, useEffect, useState } from 'react'
import { BookOpen, Loader2, Play, RefreshCw, Settings2 } from 'lucide-react'
import { Button, Checkbox, CodeBlock, ErrorBox, hubGet, hubPost, Notice, SectionTitle, Textarea } from '../components/ui'
import { ORCHESTRATOR_SEMANTIC_CONFIG, PLANNING_TOGGLE } from '@/api/endpoints'

export default function EngineOrchestration() {
  const [busy, setBusy] = useState('')
  const [err, setErr] = useState('')
  const [msg, setMsg] = useState('')
  const [sem, setSem] = useState<Record<string, unknown> | null>(null)
  const [override, setOverride] = useState<Record<string, unknown> | null>(null)
  const [draft, setDraft] = useState('')
  const [planning, setPlanning] = useState<boolean | null>(null)
  const [confirmPlan, setConfirmPlan] = useState(false)
  const [showGuide, setShowGuide] = useState(true)

  const fail = (label: string, e: unknown) => setErr(label + '：' + (e instanceof Error ? e.message : String(e)))

  const load = useCallback(async () => {
    setBusy('load'); setErr('')
    try {
      const s = await hubGet<{ config?: Record<string, unknown>; api_override?: Record<string, unknown> }>(ORCHESTRATOR_SEMANTIC_CONFIG)
      setSem(s?.config ?? null)
      setOverride(s?.api_override ?? null)
      setDraft(JSON.stringify(s?.api_override ?? {}, null, 2))
    } catch (e) { fail('读取语义层配置失败', e) } finally { setBusy('') }
  }, [])

  useEffect(() => { void load() }, [load])

  const saveSemantic = async () => {
    setBusy('sem'); setErr(''); setMsg('')
    let payload: unknown
    try {
      payload = JSON.parse(draft || '{}')
    } catch { setErr('覆盖层不是合法 JSON —— 没有提交'); return }
    try {
      const r = await hubPost<{ ok?: boolean; error?: string }>(ORCHESTRATOR_SEMANTIC_CONFIG, payload as Record<string, unknown>)
      if (r?.ok === false) { setErr('热更被拒绝：' + (r.error || 'ok=false')); return }
      setMsg('语义层配置已热更（下次请求生效）')
      await load()
    } catch (e) { fail('热更失败', e) } finally { setBusy('') }
  }

  const togglePlanning = async (next: boolean) => {
    setBusy('plan'); setErr(''); setMsg('')
    try {
      const r = await hubPost<{ ok?: boolean; planning_enabled?: boolean; error?: string }>(PLANNING_TOGGLE, { enabled: next })
      if (r?.ok === false) { setErr('切换失败：' + (r.error || 'ok=false')); return }
      setPlanning(Boolean(r?.planning_enabled))
      setMsg('规划引擎已' + (r?.planning_enabled ? '启用' : '停用') + '（运行期；持久化请改 config.yaml planning.enabled）')
      setConfirmPlan(false)
    } catch (e) { fail('切换失败', e) } finally { setBusy('') }
  }

  const loading = busy !== ''

  return (
    <div className="h-full overflow-y-auto p-4">
      <SectionTitle
        icon={<Settings2 size={14} className="text-cyan-400" />}
        title="语义与规划"
        description="改系统运行行为：检索参数热更 / 规划引擎运行期开关（过程蒸馏已移到「能力获取」）"
        actions={(
          <Button type="button" variant="default" size="xs" onClick={() => void load()} disabled={loading} aria-label="刷新语义层配置">
            {busy === 'load' ? <Loader2 size={11} className="animate-spin" /> : <RefreshCw size={11} />} 刷新
          </Button>
        )}
      />

      <div className="mb-2 rounded-lg border border-slate-800 bg-slate-900/50 p-3" data-testid="orchestration-guide">
        <div className="flex flex-wrap items-center gap-2 text-caption text-slate-300">
          <BookOpen size={12} className="text-cyan-400" />
          <span className="font-medium">这个页面做什么 · 为什么在「调度与开关」里</span>
          <Button type="button" variant="default" size="xs"
            onClick={() => setShowGuide((v) => !v)}
            aria-expanded={showGuide}
            data-testid="orchestration-guide-toggle">
            {showGuide ? '收起说明' : '展开说明'}
          </Button>
        </div>
        {showGuide && (
          <div className="mt-2 space-y-2 text-caption leading-5 text-slate-400">
            <p>
              <strong className="text-slate-200">一句话：</strong>
              这里管「系统怎么找、怎么规划」，不改会话内容，也不产出能力；
              把知识/素材固化成 workflow/skill 的过程蒸馏在
              <strong className="text-slate-200">「能力获取 → 过程蒸馏」</strong>。
            </p>
            <div className="grid gap-2 lg:grid-cols-2">
              <div className="rounded-md border border-slate-800 bg-slate-950/40 p-2">
                <div className="mb-1 text-slate-200">语义层配置</div>
                检索/融合/重排参数（启用、min_score、top_k、向量、BM25、重排、融合方式）。
                改的是<strong>找得准不准</strong>；提交后下一次检索即生效。
              </div>
              <div className="rounded-md border border-slate-800 bg-slate-950/40 p-2">
                <div className="mb-1 text-slate-200">规划引擎</div>
                运行时开关：开 = 走多步规划；关 = 直接回答。
                <strong>热生效、不落 config.yaml</strong>，重启后以配置为准。
              </div>
            </div>
            <p>
              <strong className="text-slate-200">为什么留在「调度与开关」：</strong>
              这两项是低频、改系统运行行为的配置，和定时任务、任务队列、开关中心同属「引擎」域；
              不单独占一级导航，避免在「内容/知识」和「系统设置」之间来回跳。
            </p>
            <p className="text-micro text-amber-300/90">
              2026-12-09 IA 复核：过程蒸馏已移到「能力获取 → 过程蒸馏」——它产出 workflow/skill，
              与「能力获取」并列，不属于运行参数。
            </p>
            <div>
              <strong className="text-slate-200">操作指南：</strong>
              <ol className="mt-1 list-decimal space-y-1 pl-5">
                <li>
                  <strong>语义层热更</strong>：先看「当前生效」；在覆盖层 JSON 里只写要改的键
                  （enabled / min_score / top_k / use_vector / use_bm25 / use_reranker / fusion_mode）→
                  提交热更 → 看当前配置是否变化。非法键/类型/范围会被拒绝；生效范围是下一次检索。
                </li>
                <li>
                  <strong>规划引擎</strong>：勾「我确认切换」→ 点启用/停用。只影响当前运行期；
                  要永久修改请改 config.yaml 的 planning.enabled 并重启。
                </li>
              </ol>
            </div>
            <div>
              <strong className="text-slate-200">边界与注意：</strong>
              <ul className="mt-1 list-disc space-y-1 pl-5">
                <li>语义层覆盖层优先级高于 env/config.yaml；它持久化到 SQLite，重启后仍生效。</li>
                <li>规划开关是运行期翻转，<strong>不要当成永久开关</strong>；重启会回配置值。</li>
                <li>出问题先停用/回退，不要删配置；蒸馏产物在「能力获取」里单独验收。</li>
              </ul>
            </div>
            <p className="text-micro text-slate-600">
              详细口径见 <code className="text-cyan-400">docs/ui/编排与蒸馏说明.md</code>。
            </p>
          </div>
        )}
      </div>

      {err && <ErrorBox message={err} />}
      {msg && <Notice tone="success" size="sm" className="mb-2">{msg}</Notice>}

      <div className="grid gap-2 lg:grid-cols-2">
        <div className="rounded-lg border border-slate-800 bg-slate-900/50 p-3">
          <div className="mb-1 flex items-center gap-2 text-caption text-slate-400">
            <Settings2 size={11} className="text-cyan-400" /> 语义层配置（当前生效）
          </div>
          <CodeBlock maxH={224}>{JSON.stringify(sem ?? {}, null, 2)}</CodeBlock>
          <div className="mt-2 mb-1 text-caption text-slate-400">API 覆盖层（提交后即时生效；只接受已知键）</div>
          <Textarea
            size="sm"
            className="h-32 w-full font-mono"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            aria-label="语义层覆盖层 JSON"
          />
          <div className="mt-1.5 flex items-center gap-2">
            <Button type="button" variant="accent" size="xs" onClick={() => void saveSemantic()} disabled={loading} aria-label="提交语义层配置">
              {busy === 'sem' ? <Loader2 size={11} className="animate-spin" /> : null} 提交热更
            </Button>
            <span className="text-micro text-slate-500">已知键：enabled / min_score / top_k / use_vector / use_bm25 / use_reranker / fusion_mode</span>
          </div>
          {override && Object.keys(override).length === 0 && (
            <div className="mt-1 text-micro text-slate-600">当前没有 API 覆盖（用的是 env/config.yaml 的值）。</div>
          )}
        </div>

        <div className="rounded-lg border border-slate-800 bg-slate-900/50 p-3">
          <div className="mb-1 flex items-center gap-2 text-caption text-slate-400">
            <Play size={11} className="text-cyan-400" /> 规划引擎（运行期开关）
          </div>
          <div className="mb-1 text-micro text-amber-400">
            热生效、<strong>不落配置</strong>：重启后以 config.yaml 的 planning.enabled 为准。
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Checkbox checked={confirmPlan} onChange={(e) => setConfirmPlan(e.target.checked)} label="我确认切换" aria-label="确认切换规划引擎" />
            <Button type="button" variant="accent" size="xs" onClick={() => void togglePlanning(true)} disabled={loading || !confirmPlan} aria-label="启用规划引擎">
              启用
            </Button>
            <Button type="button" variant="default" size="xs" onClick={() => void togglePlanning(false)} disabled={loading || !confirmPlan} aria-label="停用规划引擎">
              停用
            </Button>
            {planning !== null && <span className="text-micro text-slate-400">上次结果：{planning ? '已启用' : '已停用'}</span>}
          </div>
        </div>
      </div>
    </div>
  )
}
