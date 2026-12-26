/**
 * 回放中心 —— 会话回放的列表 / 详情 / 数据 / 清理 / 关联统计（5 条）
 * ------------------------------------------------------------------
 *   GET  /api/replay/list            查询回放列表（分页/过滤）
 *   GET  /api/replay/<id>            单条回放元数据
 *   GET  /api/replay/<id>/data       回放数据（rrweb 事件数组，原始 JSON —— 可能很大）
 *   GET  /api/replay/stats           与错误/追踪/会话的关联统计
 *   POST /api/replay/cleanup         清理过期回放（支持 dry_run 预览；2026-12-02 前被忽略）
 *
 * 【2026-12-02 改版：三处都是"看不见/会卡死"的真问题】
 *   1. 元数据 / 数据 原先渲染在**页面最底部**（列表 + 关联统计 + 清理之后）⇒ 点完看不到，
 *      还要自己往下滚（同 §11.40 的"点详情什么都不显示"）。改成**右侧抽屉**（ModalBase drawer），
 *      两个 Tab（元数据 / 数据）同处一屏。
 *   2. 「数据」原先 `JSON.stringify(data, null, 2)` 整段渲染 —— rrweb 事件动辄几十万字符，
 *      缩进版再翻倍，<pre> 直接把主线程卡死。现在**先取原始文本**（不 parse、不缩进），
 *      只渲染前 PREVIEW_MAX_CHARS 字符，并明确标注截断；全文可「复制」或「下载 JSON」。
 *   3. 「清理过期回放」原先常驻页面底部、且"预览"其实会真删（后端忽略 dry_run）。
 *      现在清理进**弹窗**，必须先预览（dry_run 只读，列出会删哪些）才能执行；
 *      后端已修成真 dry_run（见 routes_replay / replay_storage）。
 *
 * 【为什么详情与数据分两步拉】列表只带元数据（体积小、翻页快）；回放数据可能很大，
 * 必须点开某一条才拉，且要能单独失败而不影响列表。
 */
import { useCallback, useEffect, useState } from 'react'
import {
  BookOpen, Copy, Download, Film, Loader2, RefreshCw, Search, Trash2,
} from 'lucide-react'
import {
  Button, Checkbox, ErrorBox, hubGet, hubPost, Input, ModalBase, Notice, PageHeader, Select, Tabs,
} from '../components/ui'
import { getApiToken } from '@/lib/apiToken'
import ReplayHelp from '@/components/ReplayHelp'
import {
  REPLAY_CLEANUP,
  REPLAY_LIST,
  REPLAY_STATS,
  replayById,
  replayData,
} from '@/api/endpoints'

/** 数据预览上限（字符）：超过就只渲染这段，全文走复制/下载 —— 防大 JSON 卡死主线程 */
export const PREVIEW_MAX_CHARS = 120_000

interface ReplayRow {
  replay_id?: string
  id?: string
  created_at?: string
  size_bytes?: number
  url?: string
  user_session_id?: string
  error_id?: string
  trace_id?: string
  [k: string]: unknown
}

type ReplayRange = '24h' | '7d' | '30d' | 'all'

const RANGE_ITEMS: ReadonlyArray<{ value: ReplayRange; label: string }> = [
  { value: '24h', label: '最近 24 小时' },
  { value: '7d', label: '最近 7 天' },
  { value: '30d', label: '最近 30 天' },
  { value: 'all', label: '全部' },
]

const RANGE_HOURS: Record<Exclude<ReplayRange, 'all'>, number> = {
  '24h': 24,
  '7d': 24 * 7,
  '30d': 24 * 30,
}

/** 时间窗 → 查询串（**每个窗口都带 start/end**：后端"不带参数"的默认路径是"最近 24h"，
 *  不是"全部"；「全部」用 1970→现在 的显式范围表达，语义才和标签一致） */
function rangeQuery(range: ReplayRange): string {
  const end = new Date()
  const start = range === 'all' ? new Date(0) : new Date(end.getTime() - RANGE_HOURS[range] * 3600_000)
  return '&start_time=' + encodeURIComponent(start.toISOString()) + '&end_time=' + encodeURIComponent(end.toISOString())
}

interface CleanupPreview {
  dry_run?: boolean
  days?: number
  count?: number
  bytes?: number
  records?: Array<{ replay_id?: string; timestamp?: string; size_bytes?: number }>
  truncated?: boolean
}

/** 取回放原始文本（不 JSON.parse、不缩进）：大对象在这里不会被放大 */
export async function fetchReplayDataText(id: string): Promise<string> {
  const headers: Record<string, string> = {}
  const token = getApiToken()
  if (token) headers.Authorization = 'Bearer ' + token
  const res = await fetch(replayData(id), { headers })
  if (!res.ok) throw new Error('读取回放数据失败（HTTP ' + res.status + '）')
  return res.text()
}

function fmtBytes(n?: number | null): string {
  const v = Number(n)
  if (!Number.isFinite(v) || v <= 0) return '0 B'
  if (v >= 1024 * 1024) return (v / 1024 / 1024).toFixed(1) + ' MB'
  if (v >= 1024) return Math.round(v / 1024) + ' KB'
  return v + ' B'
}

export default function ReplayCenter() {
  const [busy, setBusy] = useState('')
  const [err, setErr] = useState('')
  const [msg, setMsg] = useState('')

  const [rows, setRows] = useState<ReplayRow[]>([])
  const [total, setTotal] = useState(0)
  const [limit, setLimit] = useState('20')
  // 【2026-12-02】列表时间窗：24h / 7 天 / 30 天 / 全部。后端 /api/replay/list 支持
  // start_time+end_time（两者都给才走范围查询）⇒ 这里只负责算窗口，规则仍以后端为准。
  const [range, setRange] = useState<ReplayRange>('24h')
  const [stats, setStats] = useState<Record<string, unknown> | null>(null)

  // 抽屉：元数据 / 数据（同一条回放的两个 Tab）
  const [drawerOpen, setDrawerOpen] = useState(false)
  const [drawerId, setDrawerId] = useState('')
  const [drawerTab, setDrawerTab] = useState<'meta' | 'data'>('meta')
  const [meta, setMeta] = useState<Record<string, unknown> | null>(null)
  const [metaBusy, setMetaBusy] = useState(false)
  const [metaErr, setMetaErr] = useState('')
  const [dataText, setDataText] = useState('')
  const [dataBusy, setDataBusy] = useState(false)
  const [dataErr, setDataErr] = useState('')

  // 清理弹窗：必须先预览（dry_run）才能执行
  const [cleanupOpen, setCleanupOpen] = useState(false)
  const [cleanupDays, setCleanupDays] = useState('30')
  const [preview, setPreview] = useState<CleanupPreview | null>(null)
  const [confirmCleanup, setConfirmCleanup] = useState(false)
  const [cleanupBusy, setCleanupBusy] = useState('')
  const [helpOpen, setHelpOpen] = useState(false)

  const fail = (label: string, e: unknown) => setErr(label + '：' + (e instanceof Error ? e.message : String(e)))

  const load = useCallback(async (lim = limit, win = range) => {
    setBusy('load'); setErr('')
    try {
      const [l, s] = await Promise.allSettled([
        hubGet<{ records?: ReplayRow[]; total?: number }>(REPLAY_LIST + '?limit=' + encodeURIComponent(lim) + rangeQuery(win)),
        hubGet<{ stats?: Record<string, unknown> }>(REPLAY_STATS),
      ])
      if (l.status === 'fulfilled') {
        setRows(l.value?.records ?? [])
        setTotal(l.value?.total ?? (l.value?.records ?? []).length)
      }
      if (s.status === 'fulfilled') setStats(s.value?.stats ?? null)
    } catch (e) { fail('读取回放列表失败', e) } finally { setBusy('') }
  }, [limit, range])

  useEffect(() => { void load() }, [load])

  const loadMeta = useCallback(async (id: string) => {
    setMetaBusy(true); setMetaErr(''); setMeta(null)
    try {
      const r = await hubGet<Record<string, unknown>>(replayById(id))
      // 路由回 {ok, record}；旧替身/旧版可能直接回 record —— 两种形状都认
      const rec = (r as { record?: Record<string, unknown> }).record
      setMeta(rec ?? r)
    } catch (e) { setMetaErr('读取回放元数据失败：' + (e instanceof Error ? e.message : String(e))) }
    finally { setMetaBusy(false) }
  }, [])

  const loadData = useCallback(async (id: string) => {
    setDataBusy(true); setDataErr(''); setDataText('')
    try {
      setDataText(await fetchReplayDataText(id))
    } catch (e) { setDataErr(e instanceof Error ? e.message : String(e)) }
    finally { setDataBusy(false) }
  }, [])

  const openDetail = (id: string, tab: 'meta' | 'data') => {
    setDrawerOpen(true); setDrawerId(id); setDrawerTab(tab); setErr('')
    if (tab === 'meta') void loadMeta(id)
    if (tab === 'data') void loadData(id)
  }

  const switchTab = (tab: 'meta' | 'data') => {
    setDrawerTab(tab)
    if (!drawerId) return
    if (tab === 'meta' && meta === null && !metaBusy) void loadMeta(drawerId)
    if (tab === 'data' && !dataText && !dataBusy) void loadData(drawerId)
  }

  const closeDrawer = () => { setDrawerOpen(false) }

  const daysNumber = () => {
    const n = Number.parseInt(cleanupDays, 10)
    if (!Number.isFinite(n)) return 30
    return Math.min(365, Math.max(1, n))
  }

  const runPreview = async () => {
    setCleanupBusy('preview'); setErr(''); setMsg(''); setPreview(null); setConfirmCleanup(false)
    try {
      const r = await hubPost<CleanupPreview>(REPLAY_CLEANUP, { days: daysNumber(), dry_run: true })
      setPreview(r)
      const n = Number(r?.count ?? 0)
      setMsg(n > 0 ? '预览完成：将删除 ' + n + ' 条（未删除任何数据）' : '预览完成：没有过期回放（未删除任何数据）')
    } catch (e) { fail('预览清理失败', e) } finally { setCleanupBusy('') }
  }

  const runCleanup = async () => {
    setCleanupBusy('cleanup'); setErr(''); setMsg('')
    try {
      const r = await hubPost<{ cleaned?: number }>(REPLAY_CLEANUP, { days: daysNumber(), dry_run: false })
      const n = Number(r?.cleaned ?? 0)
      setMsg('已清理过期回放：' + n + ' 条（物理删除，不可恢复）')
      setPreview(null); setConfirmCleanup(false)
      await load()
    } catch (e) { fail('清理失败', e) } finally { setCleanupBusy('') }
  }

  const copyText = async (text: string) => {
    try { await navigator.clipboard.writeText(text); setMsg('已复制到剪贴板') }
    catch { setMsg('复制失败：浏览器未授权剪贴板（可改用「下载 JSON」）') }
  }

  const downloadText = (text: string, id: string) => {
    try {
      const blob = new Blob([text], { type: 'application/json' })
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = 'replay-' + (id || 'data') + '.json'
      document.body.appendChild(a)
      a.click()
      a.remove()
      URL.revokeObjectURL(url)
      setMsg('已开始下载（' + fmtBytes(blob.size) + '）')
    } catch {
      setMsg('下载失败：浏览器不允许创建下载')
    }
  }

  const loading = busy !== ''
  const previewText = dataText.length > PREVIEW_MAX_CHARS
    ? dataText.slice(0, PREVIEW_MAX_CHARS)
    : dataText

  return (
    <div className="h-full overflow-y-auto p-4">
      <PageHeader
        icon={<Film size={14} className="text-primary" />}
        title="回放中心"
        description="会话回放：排障时唯一的现场 —— 数据可能很大，清理前必须先预览"
        actions={
          <>
            <Button type="button" variant="default" size="xs" onClick={() => setHelpOpen(true)} aria-label="回放中心帮助" hint="回放中心使用手册：它是什么、怎么读、怎么清理">
              <BookOpen size={11} /> 帮助
            </Button>
            <Button type="button" variant="default" size="xs" onClick={() => { setCleanupOpen(true); setPreview(null); setConfirmCleanup(false); setMsg('') }} aria-label="打开清理过期回放" hint="清理过期回放（先预览，再确认执行）">
              <Trash2 size={11} /> 清理
            </Button>
            <Select
              value={range}
              onChange={(v) => { const next = v as ReplayRange; setRange(next); void load(limit, next) }}
              aria-label="回放时间范围"
              size="sm"
              hidePlaceholder
              options={RANGE_ITEMS.map((r) => ({ label: r.label, value: r.value }))}
            />
            <Select value={limit} onChange={(v) => { setLimit(v); void load(v) }} aria-label="回放条数" size="sm" hidePlaceholder options={[{ label: '20 条', value: '20' }, { label: '50 条', value: '50' }, { label: '100 条', value: '100' }]} />
            <Button type="button" variant="default" size="xs" onClick={() => void load()} disabled={loading} aria-label="刷新回放列表">
              {busy === 'load' ? <Loader2 size={11} className="animate-spin" /> : <RefreshCw size={11} />} 刷新
            </Button>
          </>
        }
      />

      {err && <ErrorBox message={err} />}
      {msg && <Notice tone="success" size="sm" className="mb-2">{msg}</Notice>}

      <div className="mb-2 grid grid-cols-2 gap-1.5 sm:grid-cols-4">
        {[
          ['回放总数', total],
          ['窗口时长', (stats?.window_hours as number) ?? 24],
          ['完全关联', (stats?.fully_correlated as number) ?? 0],
          ['带 trace', (stats?.with_trace_id as number) ?? 0],
        ].map(([k, v]) => (
          <div key={String(k)} className="rounded-sm border border-slate-800 bg-slate-900/50 px-2 py-1.5">
            <div className="text-micro text-slate-500">{String(k)}</div>
            <div className="font-mono text-body-lg text-cyan-300">{String(v ?? 0)}</div>
          </div>
        ))}
      </div>

      <div className="mb-2 rounded-lg border border-slate-800 bg-slate-900/50 p-3">
        <div className="mb-2 flex items-center gap-2 text-caption text-slate-400">
          <Search size={11} className="text-cyan-400" /> 回放列表（{RANGE_ITEMS.find((r) => r.value === range)?.label}，{rows.length}/{total}）
          <span className="text-micro text-slate-600" title="列表只显示所选时间窗；清理按保留期覆盖全部历史，两者范围不同">· 列表窗口 {RANGE_ITEMS.find((r) => r.value === range)?.label}</span>
        </div>
        <div className="flex flex-col gap-1">
          {rows.map((r) => {
            const id = (r.replay_id ?? r.id ?? '') as string
            return (
              <div key={id} className="flex flex-wrap items-center gap-2 rounded-sm border border-slate-800 bg-slate-950/60 px-2 py-1 text-caption">
                <span className="font-mono text-micro text-cyan-300">{id}</span>
                <span className="text-slate-300">{String(r.url ?? '')}</span>
                <span className="font-mono text-micro text-slate-600">{String(r.created_at ?? '')}</span>
                {r.size_bytes != null && <span className="text-micro text-slate-500">{fmtBytes(Number(r.size_bytes))}</span>}
                <span className="ml-auto flex items-center gap-1">
                  <Button type="button" variant="default" size="xs" onClick={() => openDetail(id, 'meta')} aria-label={'回放元数据 ' + id}>元数据</Button>
                  <Button type="button" variant="default" size="xs" onClick={() => openDetail(id, 'data')} aria-label={'回放数据 ' + id} hint="查看该回放的原始数据内容；只读">数据</Button>
                </span>
              </div>
            )
          })}
          {rows.length === 0 && <div className="text-caption text-slate-500">没有回放记录（采样率 VITE_REPLAY_SAMPLE_RATE 默认 1%）。</div>}
        </div>
      </div>

      <div className="mb-2 rounded-lg border border-slate-800 bg-slate-900/50 p-3">
        <div className="mb-1 text-caption text-slate-400">关联统计（错误 / 追踪 / 会话）</div>
        <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-all rounded-sm bg-slate-950/60 p-2 font-mono text-micro text-slate-300" data-testid="replay-stats">
          {JSON.stringify(stats ?? {}, null, 2)}
        </pre>
      </div>

      {/* 元数据 / 数据：右侧抽屉（同一条回放两个 Tab），不再渲染到页面底部 */}
      <ModalBase
        open={drawerOpen}
        onClose={closeDrawer}
        variant="drawer"
        width="max-w-3xl"
        title="回放详情"
        header={(
          <span className="flex flex-wrap items-center gap-2">
            <Film size={14} className="text-primary" /> 回放详情
            <span className="font-mono text-caption font-normal text-muted-foreground">{drawerId}</span>
          </span>
        )}
        closeButton
        testId="replay-drawer"
        footer={<Button type="button" size="xs" variant="accent" onClick={closeDrawer}>关闭</Button>}
      >
        <Tabs
          aria-label="回放详情视图"
          value={drawerTab}
          onChange={(v) => switchTab(v as 'meta' | 'data')}
          items={[{ value: 'meta', label: '元数据' }, { value: 'data', label: '数据' }]}
        />
        {drawerTab === 'meta' && (
          <div className="mt-2" data-testid="replay-meta-pane">
            {metaBusy && <div className="text-caption text-slate-400"><Loader2 size={11} className="inline animate-spin" /> 读取元数据…</div>}
            {metaErr && <ErrorBox message={metaErr} />}
            {!metaBusy && !metaErr && meta && (
              <>
                <div className="mb-1 flex items-center gap-2 text-caption text-slate-500">
                  <span>元数据（文件大小、事件数、关联 id —— 不含事件正文）</span>
                  <Button type="button" variant="default" size="xs" className="ml-auto" onClick={() => void copyText(JSON.stringify(meta, null, 2))}>
                    <Copy size={11} /> 复制
                  </Button>
                </div>
                <pre className="max-h-[60vh] overflow-auto whitespace-pre-wrap break-all rounded-sm bg-slate-950/60 p-2 font-mono text-micro text-slate-300" data-testid="replay-meta">
                  {JSON.stringify(meta, null, 2)}
                </pre>
              </>
            )}
          </div>
        )}
        {drawerTab === 'data' && (
          <div className="mt-2" data-testid="replay-data-pane">
            {dataBusy && <div className="text-caption text-slate-400"><Loader2 size={11} className="inline animate-spin" /> 读取回放数据…（大文件可能需要几秒）</div>}
            {dataErr && <ErrorBox message={dataErr} />}
            {!dataBusy && !dataErr && dataText && (
              <>
                <div className="mb-1 flex flex-wrap items-center gap-2 text-caption text-slate-500">
                  <span data-testid="replay-data-size">原始 {fmtBytes(dataText.length)} / {dataText.length.toLocaleString()} 字符</span>
                  {dataText.length > PREVIEW_MAX_CHARS && (
                    <span className="text-amber-400" data-testid="replay-data-truncated">
                      预览只显示前 {PREVIEW_MAX_CHARS.toLocaleString()} 字符（折叠面板会卡死，全文请复制/下载）
                    </span>
                  )}
                  <span className="ml-auto flex items-center gap-1">
                    <Button type="button" variant="default" size="xs" onClick={() => void copyText(dataText)}> <Copy size={11} /> 复制全文</Button>
                    <Button type="button" variant="default" size="xs" onClick={() => downloadText(dataText, drawerId)}> <Download size={11} /> 下载 JSON</Button>
                  </span>
                </div>
                <pre className="max-h-[60vh] overflow-auto whitespace-pre-wrap break-all rounded-sm bg-slate-950/60 p-2 font-mono text-micro text-slate-300" data-testid="replay-data">
                  {previewText}
                </pre>
              </>
            )}
          </div>
        )}
      </ModalBase>

      {/* 清理过期回放：弹窗 + 先预览（真 dry_run）再执行 */}
      <ModalBase
        open={cleanupOpen}
        onClose={() => setCleanupOpen(false)}
        title="清理过期回放"
        testId="replay-cleanup-modal"
        width="max-w-2xl"
        closeButton
        footer={(
          <>
            <Button type="button" size="sm" variant="default" onClick={() => setCleanupOpen(false)}>取消</Button>
            <Button
              type="button"
              size="sm"
              variant="danger-outline"
              disabled={!preview || !confirmCleanup || cleanupBusy !== ''}
              onClick={() => void runCleanup()}
              data-testid="replay-cleanup-execute"
            >
              {cleanupBusy === 'cleanup' ? <Loader2 size={11} className="animate-spin" /> : null} 执行清理
            </Button>
          </>
        )}
      >
        <p className="text-caption text-slate-400">
          按保留期<strong className="text-red-300">物理删除</strong>回放文件与索引（删了不可恢复）。
          回放是排障现场，<strong className="text-slate-200">必须先预览</strong>看清会删哪些，再勾确认执行。
        </p>
        <p className="mt-1 text-micro text-slate-500">
          注意：清理范围是<strong className="text-slate-300">全部历史</strong>（按保留期），不是上面列表的
          「最近 24 小时」窗口 —— 预览里的条数才是这次会删的数量。
        </p>
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <span className="text-caption text-slate-500">保留最近</span>
          <Input
            size="xs"
            className="w-20"
            value={cleanupDays}
            inputMode="numeric"
            aria-label="保留天数"
            data-testid="replay-cleanup-days"
            onChange={(e) => { setCleanupDays(e.target.value); setPreview(null); setConfirmCleanup(false) }}
          />
          <span className="text-caption text-slate-500">天（1~365）</span>
          <Button type="button" variant="default" size="xs" onClick={() => void runPreview()} disabled={cleanupBusy !== ''} aria-label="预览清理回放" data-testid="replay-cleanup-preview">
            {cleanupBusy === 'preview' ? <Loader2 size={11} className="animate-spin" /> : null} 预览（dry_run，不删除）
          </Button>
        </div>
        {preview && (
          <div className="mt-2 rounded-sm border border-slate-800 bg-slate-950/50 p-2" data-testid="replay-cleanup-preview-result">
            <div className="text-caption text-slate-300">
              保留 {preview.days} 天 ⇒ 将删除 <strong className="text-red-300">{preview.count ?? 0}</strong> 条，
              共 {fmtBytes(preview.bytes)}。
            </div>
            {(preview.records ?? []).length > 0 && (
              <ul className="mt-1 max-h-48 overflow-auto font-mono text-micro text-slate-400">
                {(preview.records ?? []).map((r) => (
                  <li key={String(r.replay_id)}>
                    {String(r.replay_id)} · {String(r.timestamp ?? '')} · {fmtBytes(r.size_bytes)}
                  </li>
                ))}
              </ul>
            )}
            {preview.truncated && <div className="mt-1 text-micro text-amber-400">只列出前 200 条（删除仍按全部过期记录执行）</div>}
            <div className="mt-2">
              <Checkbox checked={confirmCleanup} onChange={(e) => setConfirmCleanup(e.target.checked)} label="我确认删除这些过期回放" aria-label="确认清理回放" />
            </div>
          </div>
        )}
      </ModalBase>

      <ReplayHelp open={helpOpen} onClose={() => setHelpOpen(false)} />
    </div>
  )
}
