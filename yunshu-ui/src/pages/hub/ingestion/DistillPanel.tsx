/**
 * 过程蒸馏（能力获取 · 过程蒸馏 Tab）
 * ------------------------------------------------------------------
 * 原先是「调度与开关 · 编排与蒸馏」的第三块；2026-12-09 IA 复核后拆出：
 *   · 语义层检索参数 / 规划引擎开关 = 系统运行行为 → 留在「调度与开关」
 *   · 知识/素材 → workflow/skill = 能力获取 → 放到「能力获取」
 *
 * 接口：
 *   GET  /api/process-distill/health   蒸馏可用性（LLM 配置 / 产物数）
 *   POST /api/process-distill/distill  从知识库/素材蒸馏并固化为 workflow/skill
 *
 * 边界：query 与 paths 至少一个；蒸馏依赖 LLM、可能耗时；产物仍需人工验收。
 */
import { useCallback, useEffect, useState } from 'react'
import { FileStack, Loader2, RefreshCw, Wand2 } from 'lucide-react'
import { Button, CodeBlock, ErrorBox, hubGet, hubPost, Input, Notice, useRevealOnChange } from '../components/ui'
import { PROCESS_DISTILL, PROCESS_DISTILL_HEALTH } from '@/api/endpoints'
import MemoryDraftPanel from './MemoryDraftPanel'

export default function DistillPanel() {
  const [busy, setBusy] = useState('')
  const [err, setErr] = useState('')
  const [msg, setMsg] = useState('')
  const [health, setHealth] = useState<Record<string, unknown> | null>(null)
  const [query, setQuery] = useState('')
  const [paths, setPaths] = useState('')
  const [distill, setDistill] = useState<Record<string, unknown> | null>(null)
  // 结果是“点了才出现”的：卡片在页面底部时，288px 的结果会落在视口外
  const distillRef = useRevealOnChange<HTMLDivElement>(Boolean(distill))

  const load = useCallback(async () => {
    setBusy('load'); setErr('')
    try {
      setHealth(await hubGet<Record<string, unknown>>(PROCESS_DISTILL_HEALTH))
    } catch (e) {
      setErr('读取蒸馏可用性失败：' + (e instanceof Error ? e.message : String(e)))
    } finally {
      setBusy('')
    }
  }, [])

  useEffect(() => { void load() }, [load])

  const runDistill = async () => {
    const list = paths.split(/[\n,]/).map((s) => s.trim()).filter(Boolean)
    if (!query.trim() && list.length === 0) {
      setErr('query 与 paths 至少提供一个 —— 没有素材无法蒸馏')
      return
    }
    setBusy('distill'); setErr(''); setMsg(''); setDistill(null)
    try {
      const r = await hubPost<Record<string, unknown>>(PROCESS_DISTILL, {
        query: query.trim(), paths: list, top_k: 5,
      })
      setDistill(r)
      setMsg((r as { ok?: boolean })?.ok === false ? '蒸馏未成功' : '蒸馏完成（产物见下方结果）')
    } catch (e) {
      setErr('蒸馏失败：' + (e instanceof Error ? e.message : String(e)))
    } finally {
      setBusy('')
    }
  }

  const loading = busy !== ''

  return (
    <div data-testid="process-distill-panel">
      <div className="mb-3 rounded-md border border-cyan-900/50 bg-cyan-950/20 px-3 py-2 text-caption leading-5 text-cyan-100">
        <strong>过程蒸馏：</strong>把内部知识主题（query）或素材文件（paths）蒸馏成
        <strong> workflow / skill</strong>。它和「能力获取」并列：一个从外部拿，一个从内部过程固化；
        产物仍需到技能中心 / 工作流验收，不等于已上线。
        下方「从记忆生成技能草稿」同属内部来源（此前放在「能力获取」页签，2026-12-19 并入本页签）。
      </div>

      <div className="grid gap-2 lg:grid-cols-2">
        <div className="rounded-lg border border-slate-800 bg-slate-900/50 p-3">
          <div className="mb-1 flex items-center gap-2 text-caption text-slate-400">
            <FileStack size={11} className="text-cyan-400" /> 过程蒸馏可用性
            <Button type="button" variant="default" size="xs" onClick={() => void load()}
              disabled={loading} aria-label="刷新蒸馏可用性" className="ml-auto">
              {busy === 'load' ? <Loader2 size={11} className="animate-spin" /> : <RefreshCw size={11} />} 刷新
            </Button>
          </div>
          <CodeBlock maxH={224}>{JSON.stringify(health ?? {}, null, 2)}</CodeBlock>
        </div>

        <div className="rounded-lg border border-slate-800 bg-slate-900/50 p-3">
          <div className="mb-1 flex items-center gap-2 text-caption text-slate-400">
            <Wand2 size={11} className="text-cyan-400" /> 从素材蒸馏（query 与 paths 至少一个）
          </div>
          <div className="space-y-2">
            <Input
              size="sm"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="query：要蒸馏的主题/问题"
              aria-label="蒸馏 query"
            />
            <Input
              size="sm"
              value={paths}
              onChange={(e) => setPaths(e.target.value)}
              placeholder="paths：素材路径（逗号或换行分隔，可空）"
              aria-label="蒸馏素材路径"
            />
          </div>
          <div className="mt-2 flex items-center gap-2">
            <Button type="button" variant="accent" size="xs" onClick={() => void runDistill()}
              disabled={loading} aria-label="执行蒸馏">
              {busy === 'distill' ? <Loader2 size={11} className="animate-spin" /> : <Wand2 size={11} />} 开始蒸馏
            </Button>
            <span className="text-micro text-slate-500">产物会固化为 workflow / skill；这里是唯一入口（此前只有 API）。</span>
          </div>
        </div>
      </div>

      {err && <div className="mt-2"><ErrorBox message={err} /></div>}
      {msg && <Notice tone="success" size="sm" className="mt-2">{msg}</Notice>}
      <div ref={distillRef} data-testid="distill-reveal">
        {distill && <CodeBlock maxH={288} className="mt-2">{JSON.stringify(distill, null, 2)}</CodeBlock>}
      </div>
      <div className="mt-4" data-testid="memory-draft-slot">
        <MemoryDraftPanel />
      </div>
    </div>
  )
}
