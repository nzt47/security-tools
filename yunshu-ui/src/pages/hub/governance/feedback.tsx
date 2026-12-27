/**
 * 反馈中心 —— 用户反馈的受理、汇总、分析报告与优质案例（7 条端点）
 * ------------------------------------------------------------------
 *   GET  /api/feedback/list            列表（按类型/状态/分类/用户/trace 过滤 + 分页）
 *   GET  /api/feedback/summary         聚合统计（时间窗 days）
 *   GET  /api/feedback/report          分析报告（负面反馈 + 优化建议 + 优质案例）
 *   GET  /api/feedback/quality-cases    优质案例（tags / 分页）
 *   GET  /api/feedback/<id>             单条详情
 *   POST /api/feedback/<id>/resolve     标记已解决
 *   POST /api/feedback/submit           提交一条反馈
 *
 * 【为什么这页存在】反馈此前只有后端：/api/feedback 一族在前端零引用，
 * 用户提的问题进了一个没人打开的表。这里把它变成可处理的工作台面：
 * 看汇总 → 看报告 → 逐条查看 → 标记已解决。
 *
 * 【注意信封】这一族返回 {data, success}（不是 {ok, data}），与 /api/skills-mgmt
 * 等返回 {ok:true,...} 的端点不同。此处按真实契约读 data/success，不做"猜键"。
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import {
  BookOpen, CheckCircle2, Copy, FileText, Loader2, MessageSquare, Pencil, RefreshCw, Save, Send, Star,
} from 'lucide-react'
import { Button, CodeBlock, ErrorBox, hubGet, hubPost, hubPut, Input, ModalBase, Notice, PageTabsHeader, Pagination, Select, Tabs, Textarea } from '../components/ui'
import { copyText } from '@/utils/clipboard'
import {
  FEEDBACK_LIST,
  FEEDBACK_QUALITY_CASES,
  FEEDBACK_REPORT,
  FEEDBACK_SUBMIT,
  FEEDBACK_SUMMARY,
  feedbackById,
  feedbackResolve,
} from '@/api/endpoints'


interface FeedbackRow {
  feedback_id?: string
  id?: string
  feedback_type?: string
  category?: string
  status?: string
  rating?: number
  comment?: string
  created_at_iso?: string
  trace_id?: string
  user_id?: string
}

interface Summary {
  total_feedback?: number
  like_count?: number
  dislike_count?: number
  satisfaction_rate_percent?: number
  quality_cases_count?: number
  by_type?: Record<string, number>
  by_status?: Record<string, number>
  by_category?: Record<string, number>
  time_range_days?: number
}

// 【2026-12-03】「开发随记」并入「反馈列表」：两者本来就是同一张表 + 同一套端点
// （随记 = category=dev-note 的反馈），分两个 Tab 只会让同一条记录出现两次。
// 现在一个列表 + 「分类」筛选（全部 / 开发随记）+ 就地记一条；不再单开 Tab。
// 【2026-12-24】Owner：「反馈列表 与 提交反馈 是不是重复？可不可以合并？
//   优质案例和分析报告看上去没多少内容，是否也适合合并？」
//   - 提交反馈 = 同一张反馈表的另一种写入（需 trace_id 的手动补录）⇒ 收进列表页的
//     「提交反馈」弹窗，不再单开 Tab；
//   - 优质案例本质是分析报告的一部分（/api/feedback/report 本来就含 cases 口径）⇒
//     合到「报告与案例」一个 Tab 里上下两段，不再两个各自都只有一屏没多少内容的 Tab。
type Tab = 'list' | 'report'

/**
 * 反馈中心所有类型的用户可见中文名（后端 FeedbackType + 工作台自用的 dev-note 分类）。
 * value 仍是接口协议里的英文枚举；只有 label 上屏，筛选请求继续发 value。
 */
export const FEEDBACK_TYPE_LABELS: Record<string, string> = {
  like: '点赞',
  dislike: '点踩',
  report: '举报',
  suggestion: '建议',
}

/** 后端 FeedbackCategory 8 类 + 工作台自用 dev-note（开发随记），共 9 类（value 保持协议值） */
export const FEEDBACK_CATEGORY_LABELS: Record<string, string> = {
  quality: '质量问题',
  accuracy: '准确性问题',
  relevance: '相关性问题',
  completeness: '完整性问题',
  speed: '速度问题',
  safety: '安全问题',
  usability: '可用性问题',
  other: '其他',
  'dev-note': '开发随记',
}

/** 列表行里显示的状态中文；筛选选项仍由下方 Select 的固定 3 项（pending/analyzed/resolved）提供 */
export const FEEDBACK_STATUS_LABELS: Record<string, string> = {
  pending: '待处理',
  analyzed: '已分析',
  resolved: '已解决',
  archived: '已归档',
}

export const FEEDBACK_TYPE_OPTIONS = Object.entries(FEEDBACK_TYPE_LABELS).map(([value, label]) => ({ value, label }))
export const FEEDBACK_CATEGORY_OPTIONS = Object.entries(FEEDBACK_CATEGORY_LABELS).map(([value, label]) => ({ value, label }))

/** 已知枚举显示中文；后端允许自由文本的未知分类保留原值，避免把「未归类」误并进「其他」 */
const labelOf = (labels: Record<string, string>, value?: string): string => (value ? labels[value] ?? value : '')

/** 反馈列表每页条数（单页 50 保留；配合 Pagination 可翻页查看全部，Owner #150） */
const PAGE_SIZE = 50

/** 取某一页反馈（含真总数）。页码越界（如最后一页最后一条被解决后）自动回退到最后一页。 */
async function fetchFeedbackPage(
  targetPage: number, status: string, type: string, category: string,
): Promise<{ rows: FeedbackRow[]; total: number; page: number }> {
  const request = async (pageIndex: number) => {
    const params = `?limit=${PAGE_SIZE}&offset=${pageIndex * PAGE_SIZE}`
      + (status ? '&status=' + encodeURIComponent(status) : '')
      + (type ? '&feedback_type=' + encodeURIComponent(type) : '')
      + (category ? '&category=' + encodeURIComponent(category) : '')
    const r = await hubGet<unknown>(FEEDBACK_LIST + params)
    // 【2026-12-05】真后端把列表放在信封的 data（数组）里、total 在信封顶层；
    // 这里先读信封 total，再兼容 {items,total} 形态。
    const rec = r as { data?: unknown; total?: number; success?: boolean; error?: string } | null
    if (rec && rec.success === false) throw new Error('后端返回失败：' + (rec.error || 'success=false'))
    const envTotal = rec && typeof rec.total === 'number' ? rec.total : undefined
    const d = (rec?.data ?? r) as { items?: FeedbackRow[]; total?: number } | FeedbackRow[] | null
    const arr = Array.isArray(d) ? d : (d?.items ?? [])
    const total = envTotal ?? (Array.isArray(d) ? arr.length : (d?.total ?? arr.length))
    return { rows: arr, total, pageIndex }
  }
  const index = Math.max(0, Math.floor(Number(targetPage) || 1) - 1)
  let res = await request(index)
  const maxIndex = Math.max(0, Math.ceil(res.total / PAGE_SIZE) - 1)
  if (index > maxIndex) res = await request(maxIndex)
  return { rows: res.rows, total: res.total, page: res.pageIndex + 1 }
}

export default function FeedbackCenter() {
  const [tab, setTab] = useState<Tab>('list')
  const [busy, setBusy] = useState('')
  const [err, setErr] = useState('')
  const [msg, setMsg] = useState('')

  const [summary, setSummary] = useState<Summary | null>(null)
  const [rows, setRows] = useState<FeedbackRow[]>([])
  const [total, setTotal] = useState<number>(0)
  //: 当前页码（从 1 开始；单页 50 条，配合底部 Pagination 翻页查看全部）
  const [page, setPage] = useState<number>(1)
  const [statusFilter, setStatusFilter] = useState('')
  const [typeFilter, setTypeFilter] = useState('')
  //: 分类筛选：'' = 全部；dev-note = 开发随记（与用户反馈区分的那一类）
  const [categoryFilter, setCategoryFilter] = useState('')
  const [noteText, setNoteText] = useState('')
  const [detail, setDetail] = useState<Record<string, unknown> | null>(null)
  //: 「未解决可再编辑」的编辑态（Owner 反馈 #56）。已解决的条目不给入口，后端也会 409。
  //: 【2026-12-08】正文不再进 state（改成非受控，见下方 Textarea）：只留预填原文 + 两个枚举/数值字段。
  const [editing, setEditing] = useState<{ id: string; initialComment: string; category: string; rating: string } | null>(null)
  //: 非受控正文输入框：保存时直接读 DOM，React 不在组词期间回写 value
  const commentRef = useRef<HTMLTextAreaElement | null>(null)

  const [report, setReport] = useState<Record<string, unknown> | null>(null)
  const [cases, setCases] = useState<Record<string, unknown>[]>([])

  const [subTrace, setSubTrace] = useState('')
  const [subType, setSubType] = useState('suggestion')
  const [subRating, setSubRating] = useState('5')
  const [subComment, setSubComment] = useState('')
  //: 手动提交反馈并入列表页后，表单收进弹窗（避免和「开发随记」抢列表上方空间）
  const [submitOpen, setSubmitOpen] = useState(false)

  const fail = (label: string, e: unknown) => setErr(label + '：' + (e instanceof Error ? e.message : String(e)))

  /** 这一族用 {data, success} 信封：读 data，遇 success=false 视为失败。 */
  const pickData = <T,>(r: unknown): T | null => {
    const rec = r as { data?: T; success?: boolean; error?: string } | null
    if (!rec) return null
    if (rec.success === false) {
      setErr('后端返回失败：' + (rec.error || 'success=false'))
      return null
    }
    return (rec.data ?? (r as T)) as T
  }

  const loadSummary = useCallback(async () => {
    setBusy('summary'); setErr('')
    try {
      const r = await hubGet<unknown>(FEEDBACK_SUMMARY + '?days=7')
      const d = pickData<Summary>(r)
      if (d) setSummary(d)
    } catch (e) { fail('读取反馈汇总失败', e) } finally { setBusy('') }
  }, [])

  const loadList = useCallback(async (targetPage = 1, status = statusFilter, type = typeFilter, category = categoryFilter) => {
    setBusy('list'); setErr('')
    try {
      const res = await fetchFeedbackPage(targetPage, status, type, category)
      setRows(res.rows)
      setTotal(res.total)
      setPage(res.page)
    } catch (e) { fail('读取反馈列表失败', e) } finally { setBusy('') }
  }, [statusFilter, typeFilter, categoryFilter])

  const loadReport = useCallback(async () => {
    setBusy('report'); setErr('')
    try {
      const r = await hubGet<unknown>(FEEDBACK_REPORT + '?days=7')
      const d = pickData<Record<string, unknown>>(r)
      setReport(d)
    } catch (e) { fail('读取反馈报告失败', e) } finally { setBusy('') }
  }, [])

  const loadCases = useCallback(async () => {
    setBusy('cases'); setErr('')
    try {
      const r = await hubGet<unknown>(FEEDBACK_QUALITY_CASES + '?limit=20')
      const d = pickData<Record<string, unknown>[]>(r)
      setCases(Array.isArray(d) ? d : [])
    } catch (e) { fail('读取优质案例失败', e) } finally { setBusy('') }
  }, [])

  useEffect(() => {
    void loadSummary()
    void loadList()
  }, [loadSummary, loadList])

  useEffect(() => {
    if (tab === 'report' && !report) void loadReport()
    if (tab === 'report' && cases.length === 0) void loadCases()
  }, [tab, report, cases.length, loadReport, loadCases])

  const openDetail = async (id: string) => {
    setBusy('detail'); setErr(''); setDetail(null)
    try {
      const r = await hubGet<unknown>(feedbackById(id))
      const d = pickData<Record<string, unknown>>(r)
      setDetail((d ?? r) as Record<string, unknown>)
    } catch (e) { fail('读取反馈详情失败', e) } finally { setBusy('') }
  }

  const startEdit = (r: FeedbackRow) => {
    const id = String(r.feedback_id ?? r.id ?? '')
    setEditing({
      id,
      initialComment: String(r.comment ?? ''),
      category: String(r.category ?? 'other'),
      rating: String(r.rating ?? 0),
    })
    setErr(''); setMsg('')
  }

  const saveEdit = async () => {
    if (!editing) return
    setBusy('edit:' + editing.id); setErr(''); setMsg('')
    // 【2026-12-08】正文从 DOM 读（非受控）。原先 value 绑 state、每次按键回写一遍：
    // 中文输入法组词提交与 React 回写各插一次 ⇒「打一个符号出现两个」。
    const comment = commentRef.current?.value ?? ''
    try {
      const r = await hubPut<{ success?: boolean; error?: string }>(feedbackById(editing.id), {
        comment,
        category: editing.category,
        rating: Number(editing.rating || 0),
      })
      if (r?.success === false) { setErr('保存失败：' + (r.error || 'success=false')); return }
      setMsg('已保存修改：' + editing.id)
      setEditing(null)
      await loadList(page)
    } catch (e) { fail('保存失败', e) } finally { setBusy('') }
  }

  const resolve = async (id: string) => {
    setBusy('resolve:' + id); setErr(''); setMsg('')
    try {
      const r = await hubPost<{ ok?: boolean; error?: string; data?: unknown }>(feedbackResolve(id), { resolution: '已在反馈中心处理' })
      if (r?.ok === false) { setErr('标记失败：' + (r.error || 'ok=false')); return }
      setMsg('已标记为已解决：' + id)
      await loadList(page)
    } catch (e) { fail('标记失败', e) } finally { setBusy('') }
  }

  /** 【2026-12-08】复制一条反馈的正文（Owner：条目上要能复制）。
   *  正文明文照抄即可；正文为空时退回整条 JSON，别复制一个空串出去。 */
  const copyRow = async (r: FeedbackRow) => {
    const id = String(r.feedback_id ?? r.id ?? '')
    const body = String(r.comment ?? '').trim()
    const ok = await copyText(body || JSON.stringify(r))
    if (ok) { setMsg('已复制反馈内容：' + id); setErr('') }
    else setErr('复制失败：浏览器拒绝了剪贴板写入（可选中文本手动复制）')
  }

  /** 就地记一条开发随记（不再单开 Tab）：约定 category=dev-note + type=suggestion，
   *  trace_id 仅作标识；写入后刷新列表与汇总，让新条目立刻出现在当前筛选里。 */
  const saveNote = async () => {
    const body = noteText.trim()
    if (!body) { setErr('先写点什么'); return }
    setBusy('note'); setErr(''); setMsg('')
    try {
      const r = await hubPost<{ ok?: boolean; success?: boolean; error?: string }>(FEEDBACK_SUBMIT, {
        trace_id: 'dev-note:' + Date.now(),
        feedback_type: 'suggestion',
        category: 'dev-note',
        rating: 0,
        comment: body,
        context: { source: 'workbench' },
      })
      if (r?.ok === false || r?.success === false) { setErr('记录失败：' + (r?.error || '后端拒绝')); return }
      setNoteText('')
      setMsg('已记下（反馈列表 · 开发随记）')
      await Promise.all([loadList(1), loadSummary()])
    } catch (e) { fail('记录失败', e) } finally { setBusy('') }
  }

  const submit = async () => {
    setBusy('submit'); setErr(''); setMsg('')
    try {
      const r = await hubPost<{ ok?: boolean; error?: string; success?: boolean }>(FEEDBACK_SUBMIT, {
        trace_id: subTrace.trim(),
        feedback_type: subType,
        rating: Number(subRating || 0),
        comment: subComment.trim(),
      })
      if (r?.ok === false || r?.success === false) { setErr('提交失败：' + (r?.error || '后端拒绝')); return }
      setMsg('反馈已提交')
      setSubComment('')
      setSubmitOpen(false)
      await Promise.all([loadSummary(), loadList(1)])
    } catch (e) { fail('提交失败', e) } finally { setBusy('') }
  }

  const loading = busy !== ''

  return (
    <div className="flex h-full min-h-0 flex-col">
      {/* 【2026-11-21 统一】页头改 PageTabsHeader，页签上移进页头（原来落在汇总卡之后），
          页签族统一 folder —— 与「工具/记忆/分身」等叶子页同位置、同字号。 */}
      <PageTabsHeader
        icon={<MessageSquare size={14} className="text-primary" />}
        title="反馈中心"
        hint="汇总 · 报告与优质案例 · 逐条受理（含开发随记与手动提交）"
        actions={(
          <Button
            type="button"
            variant="default" size="xs"
            aria-label="刷新反馈"
            disabled={loading}
            onClick={() => { void loadSummary(); void loadList(page); if (tab === 'report') { void loadReport(); void loadCases() } }}
          >
            {loading ? <Loader2 size={11} className="animate-spin" /> : <RefreshCw size={11} />} 刷新
          </Button>
        )}
        tabs={(
          <Tabs
            variant="folder"
            className="-mb-px"
            size="sm"
            value={tab}
            onChange={(v) => setTab(v as typeof tab)}
            items={([['list', '反馈列表'], ['report', '报告与案例']] as const).map(([id, label]) => ({ value: id, label }))}
          />
        )}
      />

      <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">

      {err && <ErrorBox message={err} />}
      {msg && <Notice tone="success" size="sm" className="mb-2">{msg}</Notice>}

      <div className="mb-2 grid grid-cols-2 gap-1.5 sm:grid-cols-5">
        {[
          ['总反馈', summary?.total_feedback],
          ['好评', summary?.like_count],
          ['差评', summary?.dislike_count],
          ['满意度', (summary?.satisfaction_rate_percent ?? 0) + '%'],
          ['优质案例', summary?.quality_cases_count],
        ].map(([k, v]) => (
          <div key={String(k)} className="rounded-sm border border-slate-800 bg-slate-900/50 px-2 py-1.5">
            <div className="text-micro text-slate-500">{String(k)}</div>
            <div className="font-mono text-body-lg text-cyan-300">{String(v ?? 0)}</div>
          </div>
        ))}
      </div>

      {/* 页签已上移到 PageTabsHeader（2026-11-21） */}


      {tab === 'list' && (
        <div className="rounded-lg border border-slate-800 bg-slate-900/50 p-3">
          {/* 就地记一条开发随记（原「开发随记」Tab 的写入能力，合并后仍在同一页） */}
          <div className="mb-2 flex items-start gap-2">
            <Textarea
              size="sm"
              className="min-h-[40px]"
              aria-label="记录问题或想法"
              placeholder="用着用着发现的问题、突然想到的做法……记在这里（分类=开发随记，可在下方筛选查看）"
              value={noteText}
              // 【2026-12-08 回退】这里曾加过"组词期间不写 state"的保护，实测会把输入框**锁死**：
              // 一次输入法组词（compositionend 没按预期到达）之后 composingRef 一直是 true，
              // 后续 onChange 全被跳过 ⇒ 框里什么都留不下（Owner："反馈中心目前不能录入"）。
              // 双字问题的根因在**编辑弹窗**（受控回写），已用非受控修掉；这里不需要保护，还原成直通。
              onChange={(e) => setNoteText(e.target.value)}
            />
            <Button type="button" onClick={() => void saveNote()} disabled={loading || !noteText.trim()} aria-label="记下来" variant="accent" size="xs" className="shrink-0">
              {busy === 'note' ? <Loader2 size={11} className="animate-spin" /> : <Save size={11} />} 记下来
            </Button>
            {/* 【2026-12-24】手动提交反馈并入本页（原「提交反馈」Tab）：需要 trace_id 的补录
                与「开发随记」是同一张表的两种写入，收进弹窗，页面不再为此单开一个 Tab。 */}
            <Button
              type="button"
              variant="default" size="xs" className="shrink-0"
              onClick={() => setSubmitOpen(true)}
              hint="手动补一条反馈（需要 trace_id，对回某一次具体调用）；随手记一条问题用左边输入框即可"
            >
              <Send size={11} /> 提交反馈
            </Button>
          </div>
          {/* 【2026-12-08】三个筛选放**一行**：Select 的根节点是 w-full，裸放进 flex-wrap
              时每个都占满整行 ⇒ 折成三行。这里给每个 Select 套固定宽容器 + nowrap，
              窗口再窄也是横向滚动，不再往上叠行。 */}
          <div className="mb-2 flex flex-nowrap items-center gap-2 overflow-x-auto pb-0.5">
            <div className="w-28 shrink-0"><Select value={statusFilter} onChange={(v) => setStatusFilter(v)} aria-label="反馈状态" size="sm" placeholder="全部状态" placeholderOptionDisabled={false} options={[{ label: '待处理', value: 'pending' }, { label: '已分析', value: 'analyzed' }, { label: '已解决', value: 'resolved' }]} /></div>
            <div className="w-28 shrink-0"><Select value={typeFilter} onChange={(v) => setTypeFilter(v)} aria-label="反馈类型" size="sm" placeholder="全部类型" placeholderOptionDisabled={false} options={FEEDBACK_TYPE_OPTIONS} /></div>
            <div className="w-28 shrink-0"><Select value={categoryFilter} onChange={(v) => setCategoryFilter(v)} aria-label="反馈分类" size="sm" placeholder="全部分类" placeholderOptionDisabled={false} options={FEEDBACK_CATEGORY_OPTIONS} /></div>
            <Button type="button" variant="accent" size="xs" className="shrink-0" onClick={() => void loadList()} disabled={loading} aria-label="按条件查询反馈">
              {busy === 'list' ? <Loader2 size={11} className="animate-spin" /> : null} 查询
            </Button>
            {/* Owner #56：云枢没启动时也能看 —— 就地告诉入口，别让人去翻文档 */}
            <span className="ml-auto shrink-0 text-micro text-slate-500">云枢没启动时：双击桌面「云枢反馈快照」看只读快照（反馈 + 本地资产）</span>
          </div>

          <div className="flex flex-col gap-1">
            {rows.map((r, i) => {
              const id = r.feedback_id ?? r.id ?? ''
              const typeLabel = labelOf(FEEDBACK_TYPE_LABELS, r.feedback_type) || '?'
              const categoryLabel = labelOf(FEEDBACK_CATEGORY_LABELS, r.category)
              const statusLabel = labelOf(FEEDBACK_STATUS_LABELS, r.status)
              return (
                <div key={id + i} className="rounded-sm border border-slate-800 bg-slate-950/60 px-2 py-1.5 text-caption">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="rounded-sm bg-slate-800 px-1.5 text-micro text-slate-400">{typeLabel}</span>
                    {categoryLabel && (
                      <span className={r.category === 'dev-note' ? 'rounded-sm bg-cyan-900/40 px-1.5 text-micro text-cyan-300' : 'text-slate-300'}>{categoryLabel}</span>
                    )}
                    <span className={'text-micro ' + (r.status === 'resolved' ? 'text-emerald-400' : 'text-amber-400')}>{statusLabel}</span>
                    <span className="font-mono text-micro text-slate-600">{r.created_at_iso ?? ''}</span>
                    <span className="ml-auto flex items-center gap-1">
                      <Button type="button" variant="default" size="xs" onClick={() => void copyRow(r)} disabled={loading} aria-label={'复制反馈 ' + id}>
                        <Copy size={11} /> 复制
                      </Button>
                      <Button type="button" variant="default" size="xs" onClick={() => void openDetail(id)} disabled={loading} aria-label={'查看反馈 ' + id}>详情</Button>
                      {r.status !== 'resolved' && (
                        <Button type="button" variant="default" size="xs" onClick={() => startEdit(r)} disabled={loading} aria-label={'编辑反馈 ' + id}>
                          <Pencil size={11} /> 编辑
                        </Button>
                      )}
                      <Button type="button" variant="accent" size="xs" onClick={() => void resolve(id)} disabled={loading || r.status === 'resolved'} aria-label={'解决反馈 ' + id}>
                        {busy === 'resolve:' + id ? <Loader2 size={11} className="animate-spin" /> : <CheckCircle2 size={11} />} 标记已解决
                      </Button>
                    </span>
                  </div>
                  <div className="mt-0.5 line-clamp-2 text-slate-400">{r.comment ?? ''}</div>
                </div>
              )
            })}
            {rows.length === 0 && <div className="text-caption text-slate-500">没有符合条件的反馈。</div>}
          </div>
          {/* 【2026-12-27 Owner #150】单页 50 保留，底部提供翻页查看全部（共用 ui/Pagination 原语） */}
          {total > 0 && (
            <Pagination
              page={page}
              pageSize={PAGE_SIZE}
              total={total}
              onChange={(p) => void loadList(p)}
            />
          )}

          {/* 【2026-12-01】详情改成**弹窗**：原先追加在列表下方，50 条时详情块 top≈1259（视口 908）⇒
              点「详情」看起来什么都没发生。弹窗不受列表长度与滚动位置影响。 */}
          {detail && (
            <ModalBase
              open
              onClose={() => setDetail(null)}
              title="反馈详情"
              closeButton
              width="max-w-3xl"
              scrollable
              bodyClassName="space-y-2"
            >
              <CodeBlock maxH={400}>{JSON.stringify(detail, null, 2)}</CodeBlock>
            </ModalBase>
          )}

          {/* 未解决可再编辑：改评论/分类/评分；已解决走 409（结论不能被事后改写） */}
          {editing && (
            <ModalBase
              open
              onClose={() => setEditing(null)}
              title="编辑反馈"
              closeButton
              width="max-w-2xl"
              scrollable
              bodyClassName="space-y-2"
              footer={(
                <>
                  <Button type="button" variant="default" size="sm" onClick={() => setEditing(null)}>取消</Button>
                  <Button type="button" variant="primary" size="sm" onClick={() => void saveEdit()} disabled={loading}>
                    {busy === 'edit:' + editing.id ? <Loader2 size={11} className="animate-spin" /> : <Save size={11} />} 保存
                  </Button>
                </>
              )}
            >
              <div className="text-micro text-slate-500">只改这一条的内容；标记已解决后不可再编辑（要补充请新提一条）。</div>
              {/* 非受控：defaultValue 预填原文，保存时读 commentRef。
                  【2026-12-08】原先是受控（value + onChange 回写 state），中文输入法组词提交后
                  React 又把上一版 value 写回 DOM，输入法再提交一次 ⇒ 一个符号出现两个。 */}
              <Textarea
                key={editing.id}
                ref={commentRef}
                size="md"
                rows={6}
                aria-label="编辑反馈内容"
                defaultValue={editing.initialComment}
                spellCheck={false}
              />
              <div className="flex flex-wrap items-center gap-2">
                <label className="flex items-center gap-1 text-caption text-slate-400">
                  分类
                  <Select
                    size="sm"
                    value={editing.category}
                    onChange={(v) => setEditing({ ...editing, category: v })}
                    aria-label="编辑反馈分类"
                    hidePlaceholder
                    options={FEEDBACK_CATEGORY_OPTIONS}
                  />
                </label>
                <label className="flex items-center gap-1 text-caption text-slate-400">
                  评分(0-5)
                  <Input
                    size="sm"
                    className="w-16"
                    value={editing.rating}
                    onChange={(e) => setEditing({ ...editing, rating: e.target.value })}
                    aria-label="编辑反馈评分"
                  />
                </label>
              </div>
            </ModalBase>
          )}
        </div>
      )}

      {tab === 'report' && (
        <div className="flex flex-col gap-2">
          <div className="rounded-lg border border-slate-800 bg-slate-900/50 p-3">
            <div className="mb-2 flex items-center gap-2 text-caption text-slate-400">
              <FileText size={11} className="text-cyan-400" /> 近 7 天分析报告
            </div>
            {report ? <CodeBlock maxH={448}>{JSON.stringify(report, null, 2)}</CodeBlock>
              : <div className="text-caption text-slate-500">加载中…</div>}
          </div>
          {/* 【2026-12-24】优质案例并入报告页：原「优质案例」Tab 只有这一列表，
              与分析报告一样内容不多，合在一页上下看更顺。 */}
          <div className="rounded-lg border border-slate-800 bg-slate-900/50 p-3">
            <div className="mb-2 flex items-center gap-2 text-caption text-slate-400">
              <Star size={11} className="text-amber-400" /> 优质案例（{cases.length}）
            </div>
            <div className="flex flex-col gap-1">
              {cases.map((c, i) => (
                <div key={i} className="rounded-sm border border-slate-800 bg-slate-950/60 px-2 py-1 text-caption">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-slate-300">{String(c.title ?? c.case_id ?? '案例')}</span>
                    <span className="ml-auto font-mono text-micro text-amber-300">score={String(c.quality_score ?? '-')}</span>
                  </div>
                  <div className="line-clamp-2 text-slate-400">{String(c.content_summary ?? '')}</div>
                </div>
              ))}
              {cases.length === 0 && <div className="text-caption text-slate-500">还没有优质案例（正反馈达到阈值后自动沉淀）。</div>}
            </div>
          </div>
        </div>
      )}

      {/* 【2026-12-24】原「提交反馈」Tab 并入列表页：同一个表的另一种写入，改成弹窗。
          入口在列表页输入框右侧的「提交反馈」按钮。 */}
      {submitOpen && (
        <ModalBase
          open
          onClose={() => setSubmitOpen(false)}
          title="提交反馈"
          closeButton
          width="max-w-2xl"
          scrollable
          bodyClassName="space-y-2"
          footer={(
            <>
              <Button type="button" variant="default" size="sm" onClick={() => setSubmitOpen(false)}>取消</Button>
              <Button
                type="button"
                variant="primary" size="sm"
                onClick={() => void submit()}
                disabled={loading || subTrace.trim() === ''}
                title={subTrace.trim() === '' ? '先填 trace_id' : '提交'}
                aria-label="提交新反馈"
              >
                {busy === 'submit' ? <Loader2 size={11} className="animate-spin" /> : <Send size={11} />} 提交
              </Button>
            </>
          )}
        >
          <div className="flex items-center gap-2 text-caption text-slate-400">
            <Send size={11} className="text-cyan-400" /> 提交一条反馈（需要 trace_id 对回具体一次调用）
          </div>
          <label className="mb-2 block text-caption text-slate-400">
            trace_id
            <Input size="sm" className="mt-1 w-full" value={subTrace} onChange={(e) => setSubTrace(e.target.value)} aria-label="反馈 trace_id" />
          </label>
          <div className="mb-2 flex flex-wrap items-center gap-2">
            <label className="flex items-center gap-1 text-caption text-slate-400">
              类型
              <Select value={subType} onChange={(v) => setSubType(v)} aria-label="反馈类型选择" size="sm" hidePlaceholder options={FEEDBACK_TYPE_OPTIONS} />
            </label>
            <label className="flex items-center gap-1 text-caption text-slate-400">
              评分(0-5)
              <Input size="sm" className="w-16" value={subRating} onChange={(e) => setSubRating(e.target.value)} aria-label="反馈评分" />
            </label>
          </div>
          <label className="mb-2 block text-caption text-slate-400">
            备注
            <Textarea size="sm" className="mt-1 h-20 w-full" value={subComment} onChange={(e) => setSubComment(e.target.value)} aria-label="反馈备注" />
          </label>
          <p className="mt-2 flex items-center gap-1 text-micro text-slate-600">
            <BookOpen size={10} /> 后端要求 trace_id 非空；空值会被 400 拒绝，故此处先校验。
          </p>
        </ModalBase>
      )}
      </div>
    </div>
  )
}
