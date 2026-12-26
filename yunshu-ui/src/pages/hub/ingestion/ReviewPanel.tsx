/**
 * 转化评审（2026-12-20 合并草稿评审 + 转化队列）
 *
 * 一个 Tab、一张统一作业台账（jobs）+ 一个详情抽屉。
 * - 主列表：GET /api/skills-mgmt/transforms → jobs（状态/归档/更新时间以 job ledger 为准）
 * - 详情：按 job.source_ref join GET /api/ingestion/drafts 的 manifest（安全 / 裁决 / 绑定 / AI 实现 …）
 * - 所有会改状态的入口仍走原有后端：登记 = /api/ingestion/drafts/<id>/register；启用 = transform enable
 *
 * 旧的「草稿评审」「转化队列」两个 Tab 已合并；旧组件不再被页面引用（仅保留迁移参考）。
 */
import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  CheckCircle2, Inbox, Loader2, RefreshCw, ShieldCheck, Trash2,
} from 'lucide-react'
import {
  Button, Checkbox, ErrorBox, hubDelete, hubGet, hubPost, Input, ModalBase, Notice, Select,
} from '../components/ui'
import ConfirmDialog from '@/components/ConfirmDialog'
import { authHeader } from '@/lib/apiToken'
import { hubHref } from '@/workbench/hubNav'
import {
  INGESTION_DRAFTS,
  SKILLS_MGMT_TRANSFORMS,
  SKILLS_MGMT_TRANSFORM_ENABLE,
  SKILLS_MGMT_TRANSFORM_JOB_ARCHIVE,
  SKILLS_MGMT_TRANSFORM_JOB_DELETE,
  SKILLS_MGMT_TRANSFORM_JOB_UNARCHIVE,
  ingestionDraft,
  ingestionDraftAutobind,
  ingestionDraftImplement,
  ingestionDraftRegister,
  ingestionDraftMerge,
  ingestionDraftText,
} from '@/api/endpoints'

type DraftRow = {
  draft_id: string
  form?: string
  status?: string
  enabled?: boolean
  skill_id?: string
  skill_name?: string
  created_at?: string
  warnings?: string[]
  security?: { blocked?: boolean; risk?: string; score?: number; findings?: { code?: string; severity?: string; message?: string; path?: string }[] } | null
  conversion?: { decision?: string; label?: string; reason?: string; target_id?: string } | null
  capability_card?: { runtime?: string[]; assets?: { count?: number; bytes?: number }; node_scripts?: string[] } | null
  draft_dir?: string
  source_ref?: string
  bound_steps?: number
  total_steps?: number
  implemented?: boolean
}

type Job = {
  job_id: string
  source: string
  source_ref: string
  form: string
  title: string
  status: string
  target?: { kind?: string; id?: string }
  artifacts?: string
  updated_at?: string
  created_at?: string
  note?: string
  target_missing?: boolean
  history?: { from?: string; to?: string; at?: string; note?: string }[]
}

type BindReport = {
  bound: number; total: number; model?: string; llm_steps?: number
  unbound?: { step_id?: string; reason?: string }[]
}
type ImplReport = { validation: { ok?: boolean; errors?: string[]; warnings?: string[] }; code: string }
type DeletePreview = {
  job: Job
  targets: { path: string; exists: boolean; allowed: boolean; files: string[] }[]
}

const FORM_LABEL: Record<string, string> = { skill: '技能', tool: '工具', workflow: '工作流' }
const SOURCE_LABEL: Record<string, string> = { ingestion: '能力获取', learning: '学习蒸馏', transform: '技能转化', intake: '入轨' }
const STATUS_LABEL: Record<string, string> = {
  candidate: '待评审', normalized: '已规范化', reviewed: '已评审', registered: '已登记',
  enabled: '已启用', archived: '已归档', failed: '失败', register_failed: '登记失败',
}
const JOB_STATUS_STYLE: Record<string, string> = {
  candidate: 'border-slate-700 text-slate-300', normalized: 'border-cyan-800/60 text-cyan-300',
  reviewed: 'border-violet-800/60 text-violet-300', registered: 'border-emerald-800/60 text-emerald-300',
  enabled: 'border-emerald-700 text-emerald-200', archived: 'border-slate-700 text-slate-500',
  failed: 'border-rose-800/60 text-rose-300', register_failed: 'border-rose-800/60 text-rose-300',
}

function JobBadge({ text, style }: { text: string; style: string }) {
  return <span className={'rounded border px-1.5 py-0.5 text-micro ' + style}>{text}</span>
}

/** 本地时间 YYYY-MM-DD HH:mm（解析失败就原样显示）。 */
function fmtTime(iso?: string): string {
  const raw = (iso ?? '').trim()
  if (!raw) return ''
  const t = Date.parse(raw)
  if (Number.isNaN(t)) return raw
  const d = new Date(t)
  const p = (n: number) => String(n).padStart(2, '0')
  return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes())
}

export default function ReviewPanel() {
  const [jobs, setJobs] = useState<Job[]>([])
  const [drafts, setDrafts] = useState<DraftRow[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [showArchived, setShowArchived] = useState(false)
  const [query, setQuery] = useState('')
  const [statusFilter, setStatusFilter] = useState('all')
  const [detailId, setDetailId] = useState('')
  const [busy, setBusy] = useState('')
  const [bind, setBind] = useState<{ id: string; report: BindReport } | null>(null)
  const [impl, setImpl] = useState<{ id: string; validation: ImplReport['validation']; code: string } | null>(null)
  const [deletePreview, setDeletePreview] = useState<DeletePreview | null>(null)
  const [draftTextFile, setDraftTextFile] = useState<'SKILL.md' | 'CARD.md'>('SKILL.md')
  const [draftText, setDraftText] = useState<{ draft_id: string; file: string; text: string; bytes: number; truncated: boolean } | null>(null)
  const [draftTextErr, setDraftTextErr] = useState('')
  const [draftTextLoading, setDraftTextLoading] = useState(false)

  const load = useCallback(async () => {
    setLoading(true); setError('')
    try {
      const tj = await hubGet<{ ok?: boolean; error?: string; jobs?: Job[] }>(
        SKILLS_MGMT_TRANSFORMS + (showArchived ? '?include_archived=1' : ''))
      if (tj?.ok === false) throw new Error(tj.error || '读取作业台账失败')
      const rows = Array.isArray(tj?.jobs) ? tj.jobs : []
      setJobs(rows)
      setDetailId((prev) => (rows.some((j) => j.job_id === prev) ? prev : ''))
      try {
        const dj = await hubGet<{ data?: { items?: DraftRow[] }; items?: DraftRow[] }>(INGESTION_DRAFTS)
        const ds = dj?.data?.items ?? dj?.items ?? []
        setDrafts(ds.filter((d) => d && d.draft_id))
      } catch (e) {
        setError('读取草稿明细失败：' + (e instanceof Error ? e.message : String(e)) + '（主列表仍以作业台账为准）')
      }
    } catch (e) {
      setError('读取转化作业失败：' + (e instanceof Error ? e.message : String(e)))
    } finally { setLoading(false) }
  }, [showArchived])

  useEffect(() => { void load() }, [load])


  const draftById = useMemo(() => {
    const m: Record<string, DraftRow> = {}
    for (const d of drafts) m[d.draft_id] = d
    return m
  }, [drafts])

  const detailJob = detailId ? jobs.find((j) => j.job_id === detailId) ?? null : null
  const detailDraft = detailJob ? draftById[detailJob.source_ref] : undefined

  // 详情抽屉的草稿正文：按 job.source_ref join 出来的 draft_id 只读拉取（白名单 SKILL.md / CARD.md）。
  useEffect(() => {
    setDraftTextFile('SKILL.md')
    setDraftText(null); setDraftTextErr('')
  }, [detailId])

  useEffect(() => {
    const did = detailDraft?.draft_id
    if (!did) { setDraftText(null); setDraftTextErr(''); return }
    let alive = true
    setDraftTextLoading(true); setDraftTextErr('')
    hubGet<{ data?: { text?: typeof draftText }; text?: typeof draftText }>(ingestionDraftText(did, draftTextFile))
      .then((r) => { if (alive) setDraftText(r?.data?.text ?? r?.text ?? null) })
      .catch((e) => { if (alive) { setDraftText(null); setDraftTextErr(e instanceof Error ? e.message : String(e)) } })
      .finally(() => { if (alive) setDraftTextLoading(false) })
    return () => { alive = false }
  }, [detailDraft?.draft_id, draftTextFile])

  const statusCounts = useMemo(() => {
    const m: Record<string, number> = {}
    for (const j of jobs) m[j.status] = (m[j.status] || 0) + 1
    return m
  }, [jobs])
  const statusOptions = useMemo(() => {
    const order = ['candidate', 'normalized', 'reviewed', 'registered', 'enabled', 'archived', 'failed', 'register_failed']
    const keys = Object.keys(statusCounts).sort((a, b) => {
      const ai = order.indexOf(a); const bi = order.indexOf(b)
      return (ai < 0 ? 999 : ai) - (bi < 0 ? 999 : bi)
    })
    return [{ value: 'all', label: '全部状态 (' + jobs.length + ')' },
      ...keys.map((k) => ({ value: k, label: (STATUS_LABEL[k] || k) + ' ' + k + ' (' + statusCounts[k] + ')' }))]
  }, [jobs.length, statusCounts])
  const visibleJobs = useMemo(() => {
    const q = query.trim().toLowerCase()
    return jobs.filter((j) => {
      if (statusFilter !== 'all' && j.status !== statusFilter) return false
      if (!q) return true
      const d = draftById[j.source_ref]
      return [j.title, j.job_id, j.source_ref, j.source, j.form, d?.skill_name, d?.skill_id,
        d?.conversion?.label, d?.conversion?.target_id]
        .some((v) => String(v || '').toLowerCase().includes(q))
    })
  }, [jobs, statusFilter, query, draftById])

  const jobName = (j: Job) => j.title || j.source_ref || j.job_id
  const regBlocked = (d: DraftRow): string => {
    if (d.security?.blocked) return '安全体检有 critical 项：先修安全项再登记'
    if (d.form === 'workflow' && (d.total_steps ?? 0) === 0) return '工作流 0 步：先补步骤（或改用技能形态）'
    return ''
  }
  const regHint = (d: DraftRow): string => {
    if (d.form !== 'workflow') return ''
    const total = d.total_steps ?? 0
    const bound = d.bound_steps ?? 0
    if (total === 0 || bound >= total) return ''
    return '（还有 ' + (total - bound) + ' 步没有对应工具：登记时会按「LLM 步骤」处理）'
  }
  const registerDraft = async (d: DraftRow, enable: boolean) => {
    const label = enable ? '登记并启用' : '登记'
    if (enable && !window.confirm('登记并启用「' + (d.skill_name || d.skill_id || d.draft_id) + '」？启用后模型即可调用。')) return
    setBusy((enable ? 'reg-on:' : 'reg:') + d.draft_id); setError(''); setNotice('')
    try {
      const r = await hubPost<{ data?: { result?: Record<string, unknown> }; message?: string }>(
        ingestionDraftRegister(d.draft_id), { enable, confirm: enable })
      const result = (r?.data?.result ?? {}) as Record<string, unknown>
      const target = String(result.skill_id || result.tool_name || result.workflow_id || '')
      setNotice(label + '成功：' + (target || d.draft_id) + (enable ? '（已启用）' : '（未启用）'))
      await load()
    } catch (e) { setError(label + '失败：' + (e instanceof Error ? e.message : String(e))) }
    finally { setBusy('') }
  }

  const mergeDraft = async (d: DraftRow) => {
    const target = d.conversion?.target_id || ''
    if (!target) return
    if (!window.confirm('把「' + (d.skill_name || d.skill_id || d.draft_id) + '」合并进 ' + target + '？' +
      '会先登记此草稿，再并入目标并删除被并方（保留目标）。')) return
    setBusy('merge:' + d.draft_id); setError(''); setNotice('')
    try {
      const r = await hubPost<{ data?: { result?: Record<string, unknown> } }>(
        ingestionDraftMerge(d.draft_id), { confirm: true, target_id: target })
      const result = (r?.data?.result ?? {}) as Record<string, unknown>
      setNotice('已合并到 ' + String(result.merged_into || target) + '；被并方 ' + String(result.removed_id || '') + ' 已删除')
      await load()
    } catch (e) { setError('合并失败：' + (e instanceof Error ? e.message : String(e))) }
    finally { setBusy('') }
  }

  const removeDraft = async (d: DraftRow) => {
    if (!window.confirm('确定删除骨架草稿「' + d.draft_id + '」？整个目录会删除，不可恢复。')) return
    setBusy('draft-del:' + d.draft_id); setError(''); setNotice('')
    try {
      await hubDelete(ingestionDraft(d.draft_id))
      setNotice('已删除骨架草稿 ' + d.draft_id); await load()
    } catch (e) { setError('删除骨架草稿失败：' + (e instanceof Error ? e.message : String(e))) }
    finally { setBusy('') }
  }

  /** 后端 RFC9457 的 detail 比 hubPost 的 HTTP 文案更有用（会列出未绑定步骤）。 */
  const postJson = async <T,>(url: string, body: unknown): Promise<T> => {
    const res = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', ...authHeader() },
      body: JSON.stringify(body),
    })
    const json = await res.json().catch(() => null)
    if (!res.ok) {
      const detail = json?.detail || json?.error || json?.title || ('HTTP ' + res.status)
      throw new Error(String(detail))
    }
    return (json?.data ?? json) as T
  }

  const bindDraft = async (d: DraftRow) => {
    setBusy('bind:' + d.draft_id); setError(''); setNotice('')
    try {
      const r = await postJson<{ report: BindReport }>(ingestionDraftAutobind(d.draft_id), { apply: false })
      setBind({ id: d.draft_id, report: r.report })
    } catch (e) { setError('AI 绑定失败：' + (e instanceof Error ? e.message : String(e))) }
    finally { setBusy('') }
  }
  const applyBind = async (d: DraftRow) => {
    if (!bind || bind.id !== d.draft_id) return
    const { bound, total } = bind.report
    const full = total > 0 && bound >= total
    if (!window.confirm(full
      ? '将把 ' + bound + '/' + total + ' 步写回草稿（写回后再点「登记为工作流」）。继续？'
      : '只绑定 ' + bound + '/' + total + ' 步（仍有未绑定）；先写回草稿，不会登记。继续？')) return
    setBusy('apply:' + d.draft_id); setError(''); setNotice('')
    try {
      const r = await postJson<{ report: BindReport }>(ingestionDraftAutobind(d.draft_id), { apply: true, confirm: true })
      const rep = r.report
      setNotice('已写回绑定 ' + rep.bound + '/' + rep.total +
        (rep.llm_steps ? '（' + rep.llm_steps + ' 步为 LLM 步骤）' : '') +
        (rep.unbound && rep.unbound.length ? '；未绑定：' + rep.unbound.map((u) => u.step_id).join('、') : '；再点「登记」'))
      setBind(null); await load()
    } catch (e) { setError('应用绑定失败：' + (e instanceof Error ? e.message : String(e))) }
    finally { setBusy('') }
  }

  const implementDraft = async (d: DraftRow) => {
    setBusy('impl:' + d.draft_id); setError(''); setNotice('')
    try {
      const r = await postJson<ImplReport>(ingestionDraftImplement(d.draft_id), { apply: false })
      setImpl({ id: d.draft_id, validation: r.validation, code: r.code })
    } catch (e) { setError('AI 实现失败：' + (e instanceof Error ? e.message : String(e))) }
    finally { setBusy('') }
  }
  const applyImpl = async (d: DraftRow) => {
    if (!impl || impl.id !== d.draft_id) return
    if (!impl.validation.ok) { setError('校验未通过，不能写回：' + (impl.validation.errors || []).join('；')); return }
    if (!window.confirm('把 AI 实现写回草稿（工具文件 / schema / 测试），不登记、不启用。继续？')) return
    setBusy('impl-apply:' + d.draft_id); setError(''); setNotice('')
    try {
      await postJson(ingestionDraftImplement(d.draft_id), { apply: true, confirm: true })
      setNotice('已写回实现草稿；点「登记」才会进仓库'); setImpl(null); await load()
    } catch (e) { setError('写回实现失败：' + (e instanceof Error ? e.message : String(e))) }
    finally { setBusy('') }
  }

  const enableJob = async (j: Job) => {
    if (!window.confirm('启用「' + jobName(j) + '」？会双写文件轨 + 主轨（带审计）。')) return
    setBusy('job:' + j.job_id + ':enable'); setError(''); setNotice('')
    try {
      const r = await hubPost<{ ok?: boolean; error?: string; skill_id?: string }>(SKILLS_MGMT_TRANSFORM_ENABLE, { job_id: j.job_id, confirm: true })
      if (r?.ok === false) throw new Error(r.error || '启用失败')
      setNotice('已启用 ' + (r?.skill_id || j.target?.id || jobName(j)) + '（文件轨 + 主轨双写）')
      await load()
    } catch (e) { setError('启用失败：' + (e instanceof Error ? e.message : String(e))) }
    finally { setBusy('') }
  }

  const archiveJob = async (j: Job) => {
    setBusy('archive:' + j.job_id); setError(''); setNotice('')
    try {
      const r = await hubPost<{ ok?: boolean; error?: string }>(SKILLS_MGMT_TRANSFORM_JOB_ARCHIVE, { job_id: j.job_id, note: 'UI 归档' })
      if (r?.ok === false) throw new Error(r.error || '归档失败')
      setNotice('已归档 ' + jobName(j) + '：从队列隐藏，台账仍保留证据')
      await load()
    } catch (e) { setError('归档失败：' + (e instanceof Error ? e.message : String(e))) }
    finally { setBusy('') }
  }

  const unarchiveJob = async (j: Job) => {
    setBusy('unarchive:' + j.job_id); setError(''); setNotice('')
    try {
      const r = await hubPost<{ ok?: boolean; error?: string; job?: { status?: string } }>(SKILLS_MGMT_TRANSFORM_JOB_UNARCHIVE, { job_id: j.job_id, note: 'UI 取消归档' })
      if (r?.ok === false) throw new Error(r.error || '取消归档失败')
      setNotice('已取消归档 ' + jobName(j) + '：退回状态 ' + (r?.job?.status || '（归档前状态）') + '，队列里重新可见')
      await load()
    } catch (e) { setError('取消归档失败：' + (e instanceof Error ? e.message : String(e))) }
    finally { setBusy('') }
  }

  const openDelete = async (j: Job) => {
    setBusy('preview:' + j.job_id); setError(''); setNotice('')
    try {
      const r = await hubPost<{ ok?: boolean; error?: string; targets?: DeletePreview['targets'] }>(
        SKILLS_MGMT_TRANSFORM_JOB_DELETE, { job_id: j.job_id, dry_run: true })
      if (r?.ok === false) throw new Error(r.error || '删除预览失败')
      setDeletePreview({ job: j, targets: Array.isArray(r?.targets) ? r.targets : [] })
    } catch (e) { setError('删除预览失败：' + (e instanceof Error ? e.message : String(e))) }
    finally { setBusy('') }
  }
  const doDelete = async () => {
    const p = deletePreview
    if (!p) return
    setBusy('delete:' + p.job.job_id); setError('')
    try {
      const r = await hubPost<{ ok?: boolean; error?: string; deleted?: unknown[]; skipped?: unknown[] }>(
        SKILLS_MGMT_TRANSFORM_JOB_DELETE, { job_id: p.job.job_id, dry_run: false, confirm: true })
      if (r?.ok === false) throw new Error(r.error || '删除失败')
      setNotice('已彻底删除 ' + jobName(p.job) + '（台账行 + ' + ((r?.deleted || []).length) + ' 个工件目录）')
      setDeletePreview(null); setDetailId(''); await load()
    } catch (e) { setError('彻底删除失败：' + (e instanceof Error ? e.message : String(e))) }
    finally { setBusy('') }
  }

  const status = detailJob?.status || ''
  const canRegister = detailDraft && ['candidate', 'normalized', 'reviewed'].includes(status)
  const isRegisteredSkill = detailJob?.form === 'skill' && status === 'registered'

  return (
    <div className="flex min-h-0 flex-col rounded-xl border border-slate-800 bg-slate-900/60">
      <div className="flex flex-wrap items-center gap-2 border-b border-slate-800 px-3 py-2">
        <ShieldCheck size={14} className="text-cyan-400" />
        <span className="text-body font-semibold text-slate-100">转化评审</span>
        <span className="text-caption text-slate-500">统一作业台账 · 一行一个对象 · 状态以 jobs 为准</span>
        <span className="text-micro text-slate-500">显示 {visibleJobs.length} / {jobs.length} 条</span>
        <div className="ml-auto flex items-center gap-2">
          <Checkbox checked={showArchived} onChange={(e) => setShowArchived(e.target.checked)} label="显示已归档" />
          <Button type="button" variant="default" size="xs" onClick={() => void load()} disabled={loading} aria-label="刷新转化评审">
            {loading ? <Loader2 size={11} className="animate-spin" /> : <RefreshCw size={11} />} 刷新
          </Button>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2 border-b border-slate-800 px-3 py-1.5">
        <Input size="sm" className="w-64" value={query} aria-label="搜索转化作业"
          placeholder="搜索标题 / id / 来源 / 裁决…"
          onChange={(e) => setQuery(e.target.value)} />
        <Select size="sm" className="w-48" value={statusFilter} aria-label="按状态筛选" hidePlaceholder
          onChange={(v) => setStatusFilter(v)} options={statusOptions} />
        {(query || statusFilter !== 'all') && (
          <Button type="button" variant="default" size="xs"
            onClick={() => { setQuery(''); setStatusFilter('all') }}>清除筛选</Button>
        )}
        <span className="text-micro text-slate-500">搜索 {visibleJobs.length} 条</span>
      </div>

      {error && <div className="px-3 pt-2"><ErrorBox message={error} /></div>}
      {notice && <Notice tone="success" size="sm" icon={<CheckCircle2 size={12} />} className="mx-3 mt-2">{notice}</Notice>}

      <div className="min-h-0 flex-1 overflow-auto px-3 py-2">
        {jobs.length === 0 && !loading ? (
          <div className="flex items-center gap-1.5 px-1 py-4 text-caption text-slate-500">
            <Inbox size={12} /> 还没有转化作业。在「能力获取」生成草稿后，这里会出现待评审对象。
          </div>
        ) : visibleJobs.length === 0 ? (
          <div className="flex items-center gap-1.5 px-1 py-4 text-caption text-slate-500">
            <Inbox size={12} /> 没有匹配的作业；可改搜索词或清除筛选。
          </div>
        ) : (
          <ul className="divide-y divide-slate-800/70">
            {visibleJobs.map((j) => {
              const d = draftById[j.source_ref]
              const name = jobName(j)
              const regReason = d ? regBlocked(d) : ''
              const rowCanRegister = !!d && ['candidate', 'normalized', 'reviewed'].includes(j.status)
              return (
                <li key={j.job_id} className="flex flex-wrap items-center gap-1.5 px-1 py-1.5 text-caption">
                  <span className="max-w-[280px] truncate text-slate-200" title={name}>{name}</span>
                  <JobBadge text={SOURCE_LABEL[j.source] || j.source} style="border-slate-700 text-slate-400" />
                  <JobBadge text={FORM_LABEL[j.form] || j.form || '?'} style="border-slate-700 text-slate-400" />
                  <JobBadge text={j.status} style={JOB_STATUS_STYLE[j.status] || 'border-slate-700 text-slate-400'} />
                  <span className="text-micro text-slate-500" title={STATUS_LABEL[j.status] || j.status}>{STATUS_LABEL[j.status] || ''}</span>
                  {d?.security ? (
                    <span className={'text-micro ' + (d.security.blocked ? 'text-rose-300' : 'text-slate-500')}
                      title={(d.security.findings ?? []).slice(0, 8).map((f) => (f.severity ?? '') + ' ' + (f.code ?? '') + ' ' + (f.message ?? '')).join('\n') || '未发现静态安全命中项'}>
                      安全 {d.security.risk || '?'} {d.security.score ?? '—'}{d.security.blocked ? ' · 已阻断' : ''}
                    </span>
                  ) : <span className="text-micro text-slate-600">安全 —</span>}
                  {d?.conversion?.label ? (
                    <span className="max-w-[190px] truncate text-micro text-slate-400" title={d.conversion.reason}>{d.conversion.label}</span>
                  ) : <span className="text-micro text-slate-600">裁决 —</span>}
                  <span className="text-micro text-slate-500" title={j.updated_at}>{fmtTime(j.updated_at || j.created_at) || '—'}</span>

                  <span className="ml-auto flex flex-wrap items-center gap-1.5">
                    <Button type="button" variant="default" size="xs" onClick={() => setDetailId(j.job_id)}
                      aria-label={'打开详情 ' + name}>打开详情</Button>
                    {rowCanRegister && (
                      <>
                        <Button type="button" variant="accent" size="xs" disabled={busy !== '' || regReason !== ''}
                          onClick={() => void registerDraft(d, false)}
                          title={regReason || '登记进仓库/台账，不启用'
                            + (d.form === 'tool' ? '；写实现 → 治理 YAML → 单测' : '') + regHint(d)}
                          aria-label={'登记 ' + name}>
                          {busy === 'reg:' + d.draft_id ? <Loader2 size={11} className="animate-spin" /> : null} 登记
                        </Button>
                        <Button type="button" variant="default" size="xs" disabled={busy !== '' || regReason !== ''}
                          onClick={() => void registerDraft(d, true)}
                          title={regReason || '登记并直接启用（会再确认；工具仍受审批边界约束）' + regHint(d)}
                          aria-label={'登记并启用 ' + name}>
                          {busy === 'reg-on:' + d.draft_id ? <Loader2 size={11} className="animate-spin" /> : null} 登记并启用
                        </Button>
                      </>
                    )}
                    {j.form === 'skill' && j.status === 'registered' && (j.target_missing ? (
                      <Button type="button" disabled variant="default" size="xs"
                        title="该技能在两轨都不存在（演示数据或已被删除）：启用不适用，请重新登记或把作业归档">启用（目标已不存在）</Button>
                    ) : (
                      <Button type="button" variant="accent" size="xs" disabled={busy !== ''}
                        onClick={() => void enableJob(j)} hint="启用这条已登记的技能（文件轨 + 主轨双写）">
                        {busy === 'job:' + j.job_id + ':enable' ? <Loader2 size={11} className="animate-spin" /> : null} 启用
                      </Button>
                    ))}
                    {j.status === 'registered' && j.form !== 'skill' && (
                      <a href={j.form === 'tool' ? hubHref('tools', { tab: 'toolset', tool: String(j.target?.id ?? '') }) : hubHref('workflow', { workflow: String(j.target?.id ?? '') })}
                        className="rounded border border-slate-700 px-1.5 py-0.5 text-micro text-slate-300 hover:border-cyan-700"
                        title="启用留在该页：工具要先补实现/测试并过审批，工作流要先试跑">
                        去{j.form === 'tool' ? '工具页' : '工作流页'}启用
                      </a>
                    )}
                    {j.status !== 'archived' && (
                      <Button type="button" variant="default" size="xs" disabled={busy !== ''}
                        onClick={() => void archiveJob(j)} title="归档：从队列隐藏、台账保留证据（不删任何文件）">
                        {busy === 'archive:' + j.job_id ? '归档中…' : '归档'}
                      </Button>
                    )}
                    {j.status === 'archived' && (
                      <>
                        <Button type="button" variant="success-outline" size="xs" disabled={busy !== ''}
                          onClick={() => void unarchiveJob(j)} title="取消归档：退回归档前状态，队列重新可见">
                          {busy === 'unarchive:' + j.job_id ? '取消归档中…' : '取消归档'}
                        </Button>
                        <Button type="button" variant="danger-outline" size="xs" disabled={busy !== ''}
                          onClick={() => void openDelete(j)} title="彻底删除：台账行 + 该作业工件目录（先预览再确认）">
                          {busy === 'preview:' + j.job_id ? '准备中…' : '彻底删除'}
                        </Button>
                      </>
                    )}
                    {j.status === 'register_failed' && (
                      <span className="max-w-[340px] truncate text-micro text-rose-300" title={j.note || ''}>{j.note || '登记失败'}</span>
                    )}
                  </span>
                </li>
              )
            })}
          </ul>
        )}
        {loading && jobs.length === 0 && (
          <div className="flex items-center gap-2 px-1 py-3 text-caption text-slate-400"><Loader2 size={12} className="animate-spin" /> 读取中…</div>
        )}
      </div>

      {detailJob && (
        <ModalBase
          open
          onClose={() => setDetailId('')}
          variant="drawer"
          title={'转化详情：' + jobName(detailJob)}
          ariaLabel={'转化详情：' + jobName(detailJob)}
          closeButton
          scrollable
          className="max-w-3xl"
        >
          <div className="flex flex-col gap-4 text-caption">
            <div className="flex flex-wrap items-center gap-1.5">
              <JobBadge text={detailJob.status} style={JOB_STATUS_STYLE[detailJob.status] || 'border-slate-700 text-slate-400'} />
              <JobBadge text={FORM_LABEL[detailJob.form] || detailJob.form || '?'} style="border-slate-700 text-slate-400" />
              <JobBadge text={SOURCE_LABEL[detailJob.source] || detailJob.source} style="border-slate-700 text-slate-400" />
              <span className="text-micro text-slate-500">{STATUS_LABEL[detailJob.status] || ''}</span>
            </div>

            <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-slate-400">
              <dt>作业</dt><dd className="break-all font-mono text-slate-300">{detailJob.job_id}</dd>
              <dt>来源引用</dt><dd className="break-all">{detailJob.source_ref || '—'}</dd>
              <dt>产物</dt><dd className="break-all">{detailJob.artifacts || detailDraft?.draft_dir || '—'}</dd>
              <dt>目标</dt><dd>{(detailJob.target?.kind ? detailJob.target.kind + ':' : '') + (detailJob.target?.id || '—')}</dd>
              <dt>更新时间</dt><dd>{detailJob.updated_at || '—'}</dd>
              {detailJob.note && <><dt>备注</dt><dd className="break-all">{detailJob.note}</dd></>}
            </dl>

            {!detailDraft ? (
              <Notice tone="warning" size="sm">
                这条作业没有对应的草稿目录（可能已删除 / 已合并）；状态仍以作业台账为准，无可操作草稿。
              </Notice>
            ) : (
              <>
                <section className="rounded-md border border-slate-800 bg-slate-950/40 p-3">
                  <div className="text-body font-medium text-slate-200">安全体检</div>
                  {detailDraft.security ? (
                    <>
                      <div className="mt-1 flex flex-wrap items-center gap-2 text-micro">
                        <span className={detailDraft.security.blocked ? 'text-rose-300' : 'text-slate-300'}>
                          风险 {detailDraft.security.risk || '?'} · 分数 {detailDraft.security.score ?? '—'}
                        </span>
                        {detailDraft.security.blocked && <span className="text-rose-300">已阻断（critical 不可登记）</span>}
                      </div>
                      {(detailDraft.security.findings ?? []).length > 0 ? (
                        <ul className="mt-1 max-h-40 space-y-0.5 overflow-auto text-micro">
                          {(detailDraft.security.findings ?? []).map((f, i) => (
                            <li key={i} className={f.severity === 'critical' ? 'text-rose-300' : f.severity === 'error' ? 'text-amber-300' : 'text-slate-400'}>
                              {f.severity || '?'} · {f.code || '?'} · {f.message || ''}{f.path ? ' · ' + f.path : ''}
                            </li>
                          ))}
                        </ul>
                      ) : <div className="mt-1 text-micro text-slate-500">未发现静态安全命中项。</div>}
                    </>
                  ) : <div className="mt-1 text-micro text-slate-500">该草稿没有安全体检结果。</div>}
                </section>

                <section className="rounded-md border border-slate-800 bg-slate-950/40 p-3">
                  <div className="text-body font-medium text-slate-200">转化裁决</div>
                  {detailDraft.conversion?.label ? (
                    <div className="mt-1 text-slate-300">
                      <span>{detailDraft.conversion.label}</span>
                      {detailDraft.conversion.target_id && <span className="ml-2 font-mono text-micro text-cyan-300">目标 {detailDraft.conversion.target_id}</span>}
                      {detailDraft.conversion.reason && <div className="mt-1 text-micro text-slate-500">{detailDraft.conversion.reason}</div>}
                    </div>
                  ) : <div className="mt-1 text-micro text-slate-500">无转化裁决（旧草稿 manifest 可能没有这一字段）。</div>}
                </section>

                {detailDraft.capability_card && (
                  <section className="rounded-md border border-slate-800 bg-slate-950/40 p-3">
                    <div className="text-body font-medium text-slate-200">能力卡</div>
                    <div className="mt-1 flex flex-wrap gap-2 text-micro text-slate-400">
                      <span>运行时：{(detailDraft.capability_card.runtime || []).join(' / ') || '—'}</span>
                      <span>资产：{detailDraft.capability_card.assets?.count ?? 0} 个 / {detailDraft.capability_card.assets?.bytes ?? 0} B</span>
                    </div>
                  </section>
                )}

                {detailDraft.form === 'workflow' && (
                  <section className="rounded-md border border-slate-800 bg-slate-950/40 p-3">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-body font-medium text-slate-200">步骤绑定</span>
                      <span className="text-micro text-slate-400">绑定 {detailDraft.bound_steps ?? 0}/{detailDraft.total_steps ?? 0}</span>
                      <Button type="button" variant="accent" size="xs" disabled={busy !== ''}
                        onClick={() => void bindDraft(detailDraft)} aria-label={'AI 绑定 ' + detailDraft.draft_id}
                        title="用 LLM 把步骤映射到真实工具与参数；判断/评审/写作类步骤会标成「LLM 步骤」。先预览，不写盘">
                        {busy === 'bind:' + detailDraft.draft_id ? <Loader2 size={11} className="animate-spin" /> : null} AI 绑定
                      </Button>
                    </div>
                    {bind?.id === detailDraft.draft_id && (
                      <div className="mt-2 flex flex-col gap-1 rounded-sm border border-cyan-900/60 bg-cyan-950/20 p-2 text-micro text-slate-300">
                        <div>AI 建议：落地 <b className="text-cyan-300">{bind.report.bound}/{bind.report.total}</b> 步
                          {bind.report.llm_steps ? '（其中 ' + bind.report.llm_steps + ' 步为 LLM 步骤）' : ''}
                          {bind.report.model ? '（模型 ' + bind.report.model + '）' : ''}</div>
                        {(bind.report.unbound ?? []).length > 0 && (
                          <div className="text-amber-300">未绑定：{(bind.report.unbound ?? []).slice(0, 12).map((u) => (u.step_id || '?') + (u.reason ? '（' + u.reason + '）' : '')).join('、')}</div>
                        )}
                        <div className="flex flex-wrap items-center gap-1.5">
                          <Button type="button" variant="accent" size="xs" disabled={busy !== ''} onClick={() => void applyBind(detailDraft)} aria-label={'应用绑定 ' + detailDraft.draft_id}>
                            {busy === 'apply:' + detailDraft.draft_id ? <Loader2 size={11} className="animate-spin" /> : null}
                            {bind.report.total > 0 && bind.report.bound >= bind.report.total ? '应用并登记' : '仅写回'}
                          </Button>
                          <Button type="button" variant="default" size="xs" disabled={busy !== ''} onClick={() => setBind(null)}>取消</Button>
                        </div>
                      </div>
                    )}
                  </section>
                )}

                {detailDraft.form === 'tool' && (
                  <section className="rounded-md border border-slate-800 bg-slate-950/40 p-3">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-body font-medium text-slate-200">AI 实现</span>
                      <span className="text-micro text-slate-500">{detailDraft.implemented ? '已写回实现' : '尚未写回实现'}</span>
                      <Button type="button" variant="accent" size="xs" disabled={busy !== ''}
                        onClick={() => void implementDraft(detailDraft)} aria-label={'AI 实现 ' + detailDraft.draft_id}
                        title="用 LLM 读取来源 SKILL.md/脚本并生成实现（先校验，不写盘）">
                        {busy === 'impl:' + detailDraft.draft_id ? <Loader2 size={11} className="animate-spin" /> : null} AI 实现
                      </Button>
                    </div>
                    {impl?.id === detailDraft.draft_id && (
                      <div className="mt-2 flex flex-col gap-1 rounded-sm border border-cyan-900/60 bg-cyan-950/20 p-2 text-micro text-slate-300">
                        <div>AI 实现：<b className={impl.validation.ok ? 'text-emerald-300' : 'text-red-300'}>{impl.validation.ok ? '静态校验通过' : '校验未通过'}</b></div>
                        {(impl.validation.errors ?? []).length > 0 && <div className="text-red-300">{(impl.validation.errors ?? []).slice(0, 5).join('；')}</div>}
                        {(impl.validation.warnings ?? []).length > 0 && <div className="text-amber-300">{(impl.validation.warnings ?? []).slice(0, 3).join('；')}</div>}
                        <div className="flex flex-wrap items-center gap-1.5">
                          <Button type="button" variant="accent" size="xs" disabled={busy !== '' || !impl.validation.ok}
                            onClick={() => void applyImpl(detailDraft)} aria-label={'应用实现 ' + detailDraft.draft_id}>
                            {busy === 'impl-apply:' + detailDraft.draft_id ? <Loader2 size={11} className="animate-spin" /> : null} 应用实现
                          </Button>
                          <Button type="button" variant="default" size="xs" disabled={busy !== ''} onClick={() => setImpl(null)}>取消</Button>
                        </div>
                      </div>
                    )}
                  </section>
                )}

                {(detailDraft.warnings ?? []).length > 0 && (
                  <section className="rounded-md border border-amber-900/40 bg-amber-950/20 p-3">
                    <div className="text-body font-medium text-amber-200">警告 {detailDraft.warnings?.length} 条</div>
                    <ul className="mt-1 list-disc space-y-0.5 pl-4 text-micro text-amber-200/80">
                      {(detailDraft.warnings ?? []).slice(0, 12).map((w, i) => <li key={i}>{w}</li>)}
                    </ul>
                  </section>
                )}

                <section className="rounded-md border border-slate-800 bg-slate-950/40 p-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-body font-medium text-slate-200">草稿正文</span>
                    {(['SKILL.md', 'CARD.md'] as const).map((file) => (
                      <Button key={file} type="button" size="xs" variant={draftTextFile === file ? 'accent' : 'default'}
                        aria-label={'查看正文 ' + file} onClick={() => setDraftTextFile(file)} hint={'查看草稿正文 ' + file + '；只读'}>{file}</Button>
                    ))}
                    {draftText && <span className="text-micro text-slate-500">{draftText.bytes} B{draftText.truncated ? ' · 已截断' : ''}</span>}
                  </div>
                  {draftTextLoading ? (
                    <div className="mt-2 flex items-center gap-1 text-micro text-slate-500"><Loader2 size={11} className="animate-spin" /> 读取正文…</div>
                  ) : draftTextErr ? (
                    <div className="mt-2 text-micro text-amber-300">{draftTextErr}</div>
                  ) : draftText ? (
                    <pre className="mt-2 max-h-72 overflow-auto whitespace-pre-wrap rounded border border-slate-800 bg-slate-950/60 p-2 text-micro leading-relaxed text-slate-300">{draftText.text}</pre>
                  ) : <div className="mt-2 text-micro text-slate-500">暂无正文。</div>}
                </section>

                <div className="flex flex-wrap items-center gap-2 border-t border-slate-800 pt-3">
                  {canRegister && (
                    <>
                      <Button type="button" variant="accent" size="xs" disabled={busy !== '' || regBlocked(detailDraft) !== ''}
                        onClick={() => void registerDraft(detailDraft, false)}
                        title={regBlocked(detailDraft) || '登记进仓库/台账，不启用' + regHint(detailDraft)}
                        aria-label={'登记草稿 ' + detailDraft.draft_id}>登记</Button>
                      <Button type="button" variant="default" size="xs" disabled={busy !== '' || regBlocked(detailDraft) !== ''}
                        onClick={() => void registerDraft(detailDraft, true)}
                        title={regBlocked(detailDraft) || '登记并直接启用（会再确认）' + regHint(detailDraft)}
                        aria-label={'登记并启用草稿 ' + detailDraft.draft_id}>登记并启用</Button>
                    </>
                  )}
                  {detailDraft.form === 'skill' && detailDraft.conversion?.decision === 'merge_candidate' && detailDraft.conversion?.target_id && (
                    <Button type="button" variant="default" size="xs" disabled={busy !== ''}
                      onClick={() => void mergeDraft(detailDraft)}
                      title={'按 preview 的合并建议：并入 ' + detailDraft.conversion.target_id + '（先登记→合并→删除被并方，保留目标）'}
                      aria-label={'合并草稿 ' + detailDraft.draft_id}>
                      {busy === 'merge:' + detailDraft.draft_id ? <Loader2 size={11} className="animate-spin" /> : null} 合并到建议目标
                    </Button>
                  )}
                  {isRegisteredSkill && (detailJob.target_missing ? (
                    <Button type="button" disabled variant="default" size="xs" title="目标技能在两轨都不存在：启用不适用">启用（目标已不存在）</Button>
                  ) : (
                    <Button type="button" variant="accent" size="xs" disabled={busy !== ''}
                      onClick={() => void enableJob(detailJob)} hint="启用这条已登记的技能（文件轨 + 主轨双写）">启用</Button>
                  ))}
                  {detailJob.status === 'registered' && detailJob.form !== 'skill' && (
                    <a href={detailJob.form === 'tool' ? hubHref('tools', { tab: 'toolset', tool: String(detailJob.target?.id ?? '') }) : hubHref('workflow', { workflow: String(detailJob.target?.id ?? '') })}
                      className="rounded border border-slate-700 px-1.5 py-0.5 text-micro text-slate-300 hover:border-cyan-700"
                      title="启用留在该页：工具要先补实现/测试并过审批，工作流要先试跑">
                      去{detailJob.form === 'tool' ? '工具页' : '工作流页'}启用
                    </a>
                  )}
                  {detailDraft.status !== 'merged' && (
                    <Button type="button" variant="danger-outline" size="xs" disabled={busy !== ''}
                      onClick={() => void removeDraft(detailDraft)} aria-label={'删除骨架草稿 ' + detailDraft.draft_id}>
                      {busy === 'draft-del:' + detailDraft.draft_id ? <Loader2 size={11} className="animate-spin" /> : <Trash2 size={11} />} 删除草稿
                    </Button>
                  )}
                  {detailJob.status !== 'archived' && (
                    <Button type="button" variant="default" size="xs" disabled={busy !== ''}
                      onClick={() => void archiveJob(detailJob)} title="归档：从队列隐藏、台账保留证据（不删任何文件）">归档</Button>
                  )}
                  {detailJob.status === 'archived' && (
                    <>
                      <Button type="button" variant="success-outline" size="xs" disabled={busy !== ''} onClick={() => void unarchiveJob(detailJob)}>取消归档</Button>
                      <Button type="button" variant="danger-outline" size="xs" disabled={busy !== ''} onClick={() => void openDelete(detailJob)}>彻底删除</Button>
                    </>
                  )}
                </div>
              </>
            )}
          </div>
        </ModalBase>
      )}

      <ConfirmDialog
        open={!!deletePreview}
        title="彻底删除这条作业？"
        message={deletePreview ? ('作业：' + jobName(deletePreview.job) + '（' + deletePreview.job.job_id + '）。删除范围 = 台账行 + 下列工件目录；已入库的技能/工具与文件轨不受影响。') : ''}
        details={deletePreview ? deletePreview.targets.flatMap((t) => [t.path, ...t.files.slice(0, 20).map((f) => '  ' + t.path + '/' + f)]) : []}
        confirmText="彻底删除"
        danger
        loading={busy.startsWith('delete:')}
        onCancel={() => setDeletePreview(null)}
        onConfirm={() => void doDelete()}
      />
    </div>
  )
}
