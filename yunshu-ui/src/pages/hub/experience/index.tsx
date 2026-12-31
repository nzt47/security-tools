/**
 * 经验库面板（方案 P3 前端 ExperiencePanel）
 * ----------------------------------------------------------------
 * 数据源：/api/experience/*（见 lib/experienceApi.ts）
 * 后端：plugins/experience.py
 *
 * 【与方案的差异】方案原为「从历史会话导入」——P0 实测后改为：
 * 会话→经验的提炼由离线 CLI（extract.py）承担，本面板负责**审阅 / 检索预览 /
 * 统计 / 批次回滚**，ingest 接口保留供 CLI/外部写入。
 *
 * 【UI 纪律】工作台内扩展，不建独立 Web App；复用 pages/hub/components/ui 的
 * Card / StatCard / SectionTitle / Loading / ErrorBox / Badge。
 */
import LearningMetrics from './LearningMetrics'
import { useCallback, useEffect, useState } from 'react'
import { Search, RefreshCw, Undo2, CheckCircle2, XCircle, Archive } from 'lucide-react'
import { Badge, Button, Card, Checkbox, ErrorBox, Input, Loading, Notice, SectionTitle, RowButton, Select, StatCard, Textarea } from '../components/ui'
import {
  fetchDetail, fetchList, fetchStats, ingestSamples, reviewItem, rollbackBatch, searchPreview,
  type ExperienceHit, type ExperienceItem, type ExperienceStats,
} from '@/lib/experienceApi'

/** 解析手工粘贴的样本：单条 JSON 对象 / JSON 数组 / NDJSON 均可 */
function parseImportSamples(raw: string): unknown[] {
  const t = raw.trim()
  if (!t) throw new Error('内容为空：请粘贴经验样本 JSON')
  try {
    const j = JSON.parse(t)
    if (Array.isArray(j)) return j
    if (j && typeof j === 'object') return [j]
    throw new Error('JSON 必须是对象或数组')
  } catch (e) {
    // 单行 JSON 解析失败就直接报错；多行再按 NDJSON 尝试（错误信息保留首因）
    if (t.includes('\n')) {
      const lines = t.split(/\r?\n/).map((l) => l.trim()).filter(Boolean)
      try {
        return lines.map((l) => JSON.parse(l))
      } catch {
        /* fallthrough */
      }
    }
    throw new Error('不是合法 JSON/NDJSON：' + (e instanceof Error ? e.message : String(e)))
  }
}

const NOTICE = '投喂不等于学会。入库后请用一个真实问题验证是否命中。'
const VERIFIED_COLOR: Record<string, 'green' | 'red' | 'amber' | 'slate'> = {
  pass: 'green', fail: 'red', unverified: 'amber',
}

export default function ExperiencePanel() {
  const [stats, setStats] = useState<ExperienceStats | null>(null)
  const [items, setItems] = useState<ExperienceItem[]>([])
  const [total, setTotal] = useState(0)
  const [selected, setSelected] = useState<ExperienceItem | null>(null)
  const [hits, setHits] = useState<ExperienceHit[]>([])
  const [q, setQ] = useState('')
  const [lang, setLang] = useState('')
  const [status, setStatus] = useState('')
  const [batchId, setBatchId] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [msg, setMsg] = useState('')

  // ── 手工导入经验（2026-12-31 QuickNote 165：其他智能体的经验 UI 手工入口）──
  const [importOpen, setImportOpen] = useState(false)
  const [importText, setImportText] = useState('')
  const [importPreview, setImportPreview] = useState<{ count: number; withId: number; backendAccepted?: number; backendRejected?: number } | null>(null)
  const [importConfirm, setImportConfirm] = useState(false)
  const [importing, setImporting] = useState(false)
  const [importErr, setImportErr] = useState('')
  const [importMsg, setImportMsg] = useState('')

  const load = useCallback(async () => {
    setLoading(true); setError('')
    try {
      const [s, l] = await Promise.all([
        fetchStats(),
        fetchList({ lang, status, limit: 100 }),
      ])
      setStats(s.stats)
      setItems(l.items || [])
      setTotal(l.total || 0)
    } catch (e) {
      setError(String(e))
    } finally {
      setLoading(false)
    }
  }, [lang, status])

  useEffect(() => { void load() }, [load])

  const onSearch = async () => {
    if (!q.trim()) return
    setError('')
    try {
      const r = await searchPreview(q.trim(), 5, lang || undefined)
      setHits(r.hits || [])
    } catch (e) {
      setError(String(e))
    }
  }

  const onOpen = async (id: string) => {
    setError('')
    try {
      const r = await fetchDetail(id)
      setSelected(r.item)
    } catch (e) {
      setError(String(e))
    }
  }

  const onReview = async (action: 'accept' | 'reject' | 'deprecate') => {
    if (!selected) return
    setError(''); setMsg('')
    try {
      await reviewItem(selected.id, action)
      setMsg(`已 ${action}：${selected.id}`)
      setSelected({ ...selected, review_status: action })
      void load()
    } catch (e) {
      setError(String(e))
    }
  }

  const errText = (e: unknown) => (e instanceof Error ? e.message : String(e))

  const previewImport = async () => {
    setImportErr(''); setImportMsg('')
    let arr: unknown[]
    try {
      arr = parseImportSamples(importText)
    } catch (e) {
      setImportPreview(null); setImportErr(errText(e)); return
    }
    const withId = arr.filter((x) => x && typeof x === 'object' && 'id' in (x as Record<string, unknown>)).length
    setImportPreview({ count: arr.length, withId })
    // 再让后端按真实 ingest 判据做 dry-run（不写库）：提前看到会被拒的样本
    try {
      const r = await ingestSamples(arr as ExperienceItem[], true)
      if (r?.ok === false) { setImportErr(r.error || '后端校验预览失败'); return }
      setImportPreview({ count: arr.length, withId,
        backendAccepted: (r?.accepted || []).length, backendRejected: (r?.rejected || []).length })
    } catch (e) {
      setImportErr('后端校验预览失败（仍可点确认导入，由后端最终判定）：' + errText(e))
    }
  }

  const doImport = async () => {
    setImportErr(''); setImportMsg('')
    let arr: unknown[]
    try { arr = parseImportSamples(importText) } catch (e) { setImportErr(errText(e)); return }
    if (!importConfirm) { setImportErr('请先勾选确认：导入会写经验库并按批次留痕'); return }
    setImporting(true)
    try {
      const r = await ingestSamples(arr as ExperienceItem[])
      if (r?.ok === false) { setImportErr(r.error || '导入失败'); return }
      const rejected = r.rejected || []
      setImportMsg('已导入：接受 ' + (r.accepted?.length ?? 0) + ' 条' +
        (r.batch_id ? '，批次 ' + r.batch_id : '') +
        (rejected.length ? '；拒绝 ' + rejected.length + ' 条（' + rejected.map((x) => x.reason || '?').join('、') + '）' : ''))
      setImportText(''); setImportPreview(null); setImportConfirm(false)
      void load()
    } catch (e) {
      setImportErr('导入失败：' + errText(e))
    } finally { setImporting(false) }
  }

  const onRollback = async () => {
    if (!batchId.trim()) return
    setError(''); setMsg('')
    try {
      const r = await rollbackBatch(batchId.trim())
      setMsg(`批次已回滚：移除 ${r.removed ?? 0} 条，剩余 ${r.remaining ?? 0} 条`)
      setBatchId('')
      setSelected(null)
      void load()
    } catch (e) {
      setError(String(e))
    }
  }

  return (
    <div className="p-6">
      <SectionTitle
        title="经验库"
        description="手工提炼/导入的经验样本（不自动生成）：审阅 / 检索预览 / 统计 / 批次回滚"
        actions={
          <>
            <Button onClick={() => setImportOpen((v) => !v)} variant="default" size="xs" aria-expanded={importOpen} hint="其他智能体的经验样本（samples.ndjson / JSON）手工导入；只收元数据+diff">
              <Archive size={13} /> {importOpen ? '收起导入' : '导入经验样本'}
            </Button>
            <Button onClick={() => void load()} variant="accent" size="xs">
              <RefreshCw size={13} /> 刷新
            </Button>
          </>
        }
      />

      {/* 方案要求：面板顶部固定提示 */}
      <div data-testid="experience-notice" className="mb-4 rounded-lg border border-amber-900/60 bg-amber-950/30 px-3 py-2 text-xs text-amber-400">
        {NOTICE}
      </div>

      {error && <div className="mb-4"><ErrorBox message={error} /></div>}
      {msg && <Notice tone="success" size="md" className="mb-4">{msg}</Notice>}

      {/* 手工导入经验样本（其他智能体 / 外部环境） */}
      {importOpen && (
        <Card className="mb-5" data-testid="experience-import-panel">
          <div className="mb-2 text-sm font-medium text-slate-300">手工导入经验样本（其他智能体 / 外部环境）</div>
          <p className="text-xs leading-relaxed text-slate-500">
            经验不会随对话自动生成：其他智能体的经验可先用离线 CLI 提炼（DSH .zstd / Claude Code .jsonl）：
            <code className="mx-1 text-cyan-400">python -m agent.experience_cli extract &lt;会话目录或文件&gt; --out samples.ndjson</code>
            ，再把 samples.ndjson 的内容粘贴到下面导入（单条 JSON / JSON 数组 / NDJSON 均可）。
            接口只收<b>元数据 + diff</b>：含 messages / turns / transcript / raw / reasoning 等原始会话字段的样本会被拒；
            含密钥/凭据的样本也会被拒。导入只是入库，不等于已验证——之后请用检索预览确认命中。
          </p>
          {importErr && <Notice tone="danger" size="sm" className="mb-2 mt-2">{importErr}</Notice>}
          {importMsg && <Notice tone="success" size="sm" className="mb-2 mt-2">{importMsg}</Notice>}
          <Textarea className="mt-2" rows={8} value={importText} spellCheck={false}
            onChange={(e) => { setImportText(e.target.value); setImportPreview(null) }}
            placeholder='粘贴经验样本 JSON，如：{"id":"…","task":"…","task_type":"bugfix","verified":"unverified"}'
            aria-label="经验样本 JSON" />
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <Button type="button" variant="default" size="sm" onClick={() => void previewImport()} disabled={!importText.trim()}>解析预览</Button>
            {importPreview && (
              <span className="text-xs text-slate-400">
                解析到 {importPreview.count} 条，其中带 id {importPreview.withId} 条（无 id 的会被后端拒收）
                {importPreview.backendAccepted != null && `；后端校验：可接受 ${importPreview.backendAccepted} 条、拒绝 ${importPreview.backendRejected ?? 0} 条`}
              </span>
            )}
          </div>
          <div className="mt-2">
            <Checkbox size="sm" checked={importConfirm} onChange={(e) => setImportConfirm(e.target.checked)}
              label="我确认导入：写入经验库并记录批次（可按 batch_id 回滚整批，不可恢复）" />
          </div>
          <div className="mt-2 flex items-center gap-2">
            <Button type="button" variant="primary" size="sm" onClick={() => void doImport()} disabled={importing || !importText.trim() || !importConfirm}>
              {importing ? '导入中…' : '确认导入'}
            </Button>
            <span className="text-micro text-slate-600">导入成功后返回 batch_id；用上方「按 batch_id 回滚」可整批撤回。</span>
          </div>
        </Card>
      )}

      {/* 统计 */}
      {stats && (
        <div className="mb-5 grid grid-cols-2 gap-3 md:grid-cols-4">
          <StatCard label="库规模" value={stats.corpus_size} />
          <StatCard label="已验证 (pass)" value={stats.by_verified?.pass ?? 0} />
          <StatCard label="踩坑条目" value={stats.pitfalls_total} />
          <StatCard label="入库批次" value={stats.batches} />
        </div>
      )}

      {/* 检索预览（本地 BM25，不走 DeepSeek） */}
      <Card className="mb-5">
        <div className="mb-2 text-sm font-medium text-slate-300">检索预览</div>
        <div className="flex gap-2">
          <Input value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && void onSearch()} placeholder="输入一个真实问题，看能否命中…" aria-label="检索预览输入" size="md" className="flex-1" />
          <Button variant="primary" size="md" onClick={() => void onSearch()} hint="按当前问题跑一次本地 BM25 检索预览；只读，不入库">
            <Search size={14} /> 预览
          </Button>
        </div>
        {hits.length > 0 && (
          <div className="mt-3 space-y-1.5">
            {hits.map((h) => (
              <div key={h.id} className="flex items-start gap-2 rounded-lg border border-slate-800 bg-slate-900/60 px-3 py-2">
                <span className="font-mono text-xs text-cyan-500">{h.score.toFixed(4)}</span>
                <span className="flex-1 text-xs text-slate-300">{h.task}</span>
                <Badge color={VERIFIED_COLOR[h.verified || ''] || 'slate'}>{h.verified || '?'}</Badge>
                <span className="text-micro text-slate-600">{h.legs.join('+')}</span>
              </div>
            ))}
          </div>
        )}
        {q && hits.length === 0 && <div className="mt-3 text-xs text-slate-600">未命中。注意：语料过少时 BM25 可能不返回结果。</div>}
      </Card>

      {/* 批次回滚 */}
      <Card className="mb-5">
        <div className="mb-2 text-sm font-medium text-slate-300">按 batch_id 回滚</div>
        <div className="flex gap-2">
          <Input value={batchId} onChange={(e) => setBatchId(e.target.value)} placeholder="batch_id" aria-label="批次 ID" size="md" className="flex-1" inputClassName="font-mono" />
          <Button onClick={() => void onRollback()} disabled={!batchId.trim()} variant="danger-outline" size="sm" hint="按 batch_id 回滚该批入库；会写审计留痕，确认后再执行">
            <Undo2 size={14} /> 回滚
          </Button>
        </div>
        <div className="mt-1.5 text-micro text-slate-600">回滚会写审计链留痕，batch_id 即回滚凭据。</div>
      </Card>

      {/* 列表 + 详情 */}
      <div className="grid gap-5 lg:grid-cols-2">
        <Card>
          <div className="mb-3 flex items-center gap-2">
            <span className="text-sm font-medium text-slate-300">样本（{total}）</span>
            <Select value={lang} onChange={(v) => setLang(v)} aria-label="语言筛选" size="sm" placeholder="全部语言" placeholderOptionDisabled={false} options={[{ label: 'python', value: 'python' }, { label: 'typescript', value: 'typescript' }, { label: 'markdown', value: 'markdown' }, { label: 'yaml', value: 'yaml' }]} />
            <Select value={status} onChange={(v) => setStatus(v)} aria-label="状态筛选" size="sm" placeholder="全部状态" placeholderOptionDisabled={false} options={[{ label: '待审', value: 'pending' }, { label: '已入库', value: 'accept' }, { label: '已拒收', value: 'reject' }, { label: '已废弃', value: 'deprecate' }]} />
          </div>
          {loading && <Loading />}
          <div className="max-h-[460px] space-y-1.5 overflow-y-auto">
            {items.map((it) => (
              <RowButton key={it.id} selected={selected?.id === it.id} onClick={() => void onOpen(it.id)}
                className="rounded-lg border border-border px-3 py-2">
                <div className="flex items-center gap-2">
                  <span className="flex-1 truncate text-xs text-slate-300">{it.task || it.id}</span>
                  <Badge color={VERIFIED_COLOR[it.verified || ''] || 'slate'}>{it.verified || '?'}</Badge>
                </div>
                <div className="mt-1 flex gap-2 font-mono text-micro text-slate-600">
                  <span>{it.task_type}</span>
                  <span>{it.stack?.lang}</span>
                  <span>diff×{it.diffs?.length ?? 0}</span>
                  <span>pitfall×{it.pitfalls?.length ?? 0}</span>
                  <span>{it.review_status || 'pending'}</span>
                </div>
              </RowButton>
            ))}
            {!loading && items.length === 0 && <div className="py-8 text-center text-xs text-slate-600">库为空。请先运行 extract.py 产出语料。</div>}
          </div>
        </Card>

        <Card>
          <div className="mb-3 text-sm font-medium text-slate-300">详情</div>
          {!selected && <div className="py-8 text-center text-xs text-slate-600">从左侧选择一个样本</div>}
          {selected && (
            <div className="space-y-3">
              <div className="text-sm text-slate-200">{selected.task}</div>
              <div className="flex flex-wrap gap-1.5">
                <Badge color={VERIFIED_COLOR[selected.verified || ''] || 'slate'}>{selected.verified}</Badge>
                <Badge color="slate">{selected.task_type}</Badge>
                <Badge color="slate">{selected.stack?.lang}</Badge>
                <Badge color="slate">{selected.review_status || 'pending'}</Badge>
              </div>

              <div className="flex gap-2">
                <Button onClick={() => void onReview('accept')} variant="success-outline" size="xs" hint="把选中的样本标记为已入库；会改变其审核状态并写入台账">
                  <CheckCircle2 size={13} /> 入库
                </Button>
                <Button onClick={() => void onReview('reject')} variant="danger-outline" size="xs">
                  <XCircle size={13} /> 拒收
                </Button>
                <Button onClick={() => void onReview('deprecate')} variant="default" size="xs">
                  <Archive size={13} /> 废弃
                </Button>
              </div>

              <div className="max-h-[420px] space-y-2 overflow-y-auto">
                {(selected.diffs || []).map((d, i) => (
                  <div key={i} className="rounded-lg border border-slate-800 bg-slate-950/60">
                    <div className="flex items-center gap-2 border-b border-slate-800 px-2 py-1 font-mono text-micro text-slate-500">
                      <span>{d.op}</span><span className="flex-1 truncate">{d.path}</span>
                      <span>{d.bytes}B{d.truncated ? ' 已截断' : ''}</span>
                    </div>
                    <pre className="max-h-52 overflow-auto px-2 py-1.5 font-mono text-caption leading-relaxed text-slate-400 whitespace-pre-wrap">{d.diff}</pre>
                  </div>
                ))}
                {(selected.pitfalls || []).length > 0 && (
                  <div className="rounded-lg border border-amber-900/50 bg-amber-950/20 px-2 py-1.5">
                    <div className="mb-1 text-micro text-amber-500">踩坑（{selected.pitfalls?.length}）</div>
                    {(selected.pitfalls || []).map((p, i) => (
                      <div key={i} className="font-mono text-micro text-amber-600/80">{p.symptom} · {p.verified_by}</div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          )}
        </Card>
      </div>
      <LearningMetrics />
    </div>
  )
}
