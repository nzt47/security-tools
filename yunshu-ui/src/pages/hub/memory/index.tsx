/**
 * 向量记忆 —— 浏览、检索、手动写入与单条删除向量文档（2026-12-29 重构）
 * ---------------------------------------------------------------------
 * 口径（改版前是错的，这里钉住）：
 *  · 统计必须来自各自真源：向量文档 = GET /api/vector/stats（overview 根本没有 vector_docs）；
 *    对话缓冲消息 = GET /api/memory/overview.message_count；两者不同源、数字不必相等。
 *  · 本页「手动添加」直接 POST /api/vector/add 写向量库（旧实现写 /api/memory/manual 的对话
 *    缓冲，保存后既不在检索也不在向量列表里，口径错位）；保存即可被语义检索。
 *  · 删除只删向量文档（DELETE /api/vector/item/<id>），两步确认；对话缓冲消息按 msg_id
 *    删除已移到「记忆运维」的 MemoryMessageDeleteCard。
 *  · 外部记忆导入面板很长，默认折叠（展开才渲染）；原始会话导入走会话栏「导入会话」。
 */
import { useEffect, useState } from 'react'
import {
  Brain, ChevronDown, ChevronUp, MessageSquare, Plus, RefreshCw, Search, Trash2,
} from 'lucide-react'
import {
  Badge, Button, Card, ErrorBox, Input, Loading, Notice, SectionTitle, StatCard, Textarea,
} from '../components/ui'
import { getEnvelope } from '@/api/envelope'
import { MEMORY_OVERVIEW } from '@/api/endpoints'
import MemoryImportPanel from './MemoryImportPanel'
import {
  addVectorMemory, deleteVectorMemory, fetchRecentVectors, fetchVectorStats,
  searchVectorMemory, type VectorItem, type VectorStats,
} from '@/lib/vectorMemoryApi'

interface MemoryOverview {
  message_count?: number
  [k: string]: unknown
}

function errText(e: unknown): string {
  return e instanceof Error ? e.message : String(e)
}

function sourceLabel(item: VectorItem): string {
  const meta = item.metadata || {}
  const source = String(meta.source || '')
  if (source === 'memory_import') return '外部导入'
  if (source === 'manual') return '手动添加'
  if (source) return source
  if (String(meta.type || '') === 'conversation') return '对话沉淀'
  return '向量记忆'
}

function metricOf(item: VectorItem): { label: string; value: number } | null {
  const meta = item.metadata || {}
  const score = typeof meta._score === 'number'
    ? meta._score
    : (typeof item.score === 'number' ? item.score : null)
  if (score !== null && Number.isFinite(score)) return { label: '相关度', value: score }
  const distance = typeof meta._distance === 'number' ? meta._distance : null
  if (distance !== null && Number.isFinite(distance)) return { label: '距离', value: distance }
  return null
}

function timeText(item: VectorItem): string {
  const raw = String(item.timestamp || item.metadata?.created_at || '')
  return raw ? raw.slice(0, 19).replace('T', ' ') : ''
}

interface VectorRecordProps {
  item: VectorItem
  expanded: boolean
  onToggle: () => void
  pendingDelete: boolean
  deleting: boolean
  onAskDelete: () => void
  onCancelDelete: () => void
  onConfirmDelete: () => void
  testId: string
}

function VectorRecord({
  item, expanded, onToggle, pendingDelete, deleting, onAskDelete, onCancelDelete, onConfirmDelete, testId,
}: VectorRecordProps) {
  const metric = metricOf(item)
  const time = timeText(item)
  const long = item.content.length > 180
  return (
    <div data-testid={testId} className="rounded-md border border-slate-800 bg-slate-950/50 px-3 py-2">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone="neutral" size="sm">{sourceLabel(item)}</Badge>
        {metric !== null ? <Badge tone="neutral" size="sm" className="font-mono">{metric.label} {metric.value.toFixed(3)}</Badge> : null}
        {time ? <span className="font-mono text-micro text-slate-500">{time}</span> : null}
        <span className="text-micro text-slate-500">{item.content.length} 字</span>
        <div className="ml-auto flex items-center gap-1">
          {long ? (
            <Button variant="ghost" size="xs" onClick={onToggle} aria-label={expanded ? '收起全文' : '展开全文'}>
              {expanded ? <ChevronUp size={12} /> : <ChevronDown size={12} />}
              {expanded ? '收起' : '展开'}
            </Button>
          ) : null}
          {pendingDelete ? (
            <>
              <Button variant="danger" size="xs" onClick={onConfirmDelete} disabled={deleting} data-testid="vector-delete-confirm">
                {deleting ? '删除中…' : '确认删除'}
              </Button>
              <Button variant="ghost" size="xs" onClick={onCancelDelete} disabled={deleting} data-testid="vector-delete-cancel">
                取消
              </Button>
            </>
          ) : (
            <Button variant="ghost" size="xs" onClick={onAskDelete} aria-label={'删除向量记忆 ' + item.id}>
              <Trash2 size={12} />
            </Button>
          )}
        </div>
      </div>
      <div className={'mt-1 whitespace-pre-wrap text-ui leading-6 text-slate-300' + (long && !expanded ? ' line-clamp-3' : '')}>
        {item.content}
      </div>
    </div>
  )
}

export default function MemoryPage() {
  const [overview, setOverview] = useState<MemoryOverview | null>(null)
  const [vectorStats, setVectorStats] = useState<VectorStats | null>(null)
  const [recent, setRecent] = useState<VectorItem[]>([])
  const [manualText, setManualText] = useState('')
  const [saving, setSaving] = useState(false)
  const [searchQ, setSearchQ] = useState('')
  const [searchedQ, setSearchedQ] = useState('')
  const [results, setResults] = useState<VectorItem[]>([])
  const [searching, setSearching] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [pendingDelete, setPendingDelete] = useState('')
  const [deleting, setDeleting] = useState('')
  const [expandedId, setExpandedId] = useState('')
  const [showImport, setShowImport] = useState(false)

  useEffect(() => {
    let alive = true
    ;(async () => {
      setLoading(true)
      setError('')
      try {
        const [ov, st, items] = await Promise.all([
          getEnvelope<MemoryOverview | null>(MEMORY_OVERVIEW),
          fetchVectorStats(),
          fetchRecentVectors(20),
        ])
        if (!alive) return
        setOverview(ov ?? {})
        setVectorStats(st)
        setRecent(items)
      } catch (e) {
        if (alive) setError('加载失败：' + errText(e))
      } finally {
        if (alive) setLoading(false)
      }
    })()
    return () => { alive = false }
  }, [])

  async function refreshVectors() {
    try {
      const [st, items] = await Promise.all([fetchVectorStats(), fetchRecentVectors(20)])
      setVectorStats(st)
      setRecent(items)
    } catch (e) {
      setError('刷新向量记忆失败：' + errText(e))
    }
  }

  async function saveManual() {
    const content = manualText.trim()
    if (!content || saving) return
    setSaving(true)
    setError('')
    setNotice('')
    try {
      const res = await addVectorMemory(content, { source: 'manual', origin: 'memory_page' })
      setNotice(res.item_id ? `已写入向量库 · id ${res.item_id}` : '已写入向量库')
      setManualText('')
      await refreshVectors()
    } catch (e) {
      setError('写入失败：' + errText(e))
    } finally {
      setSaving(false)
    }
  }

  async function doSearch() {
    const q = searchQ.trim()
    if (!q || searching) return
    setSearching(true)
    setError('')
    setNotice('')
    try {
      const items = await searchVectorMemory(q, 10)
      setResults(items)
      setSearchedQ(q)
    } catch (e) {
      setError('检索失败：' + errText(e))
    } finally {
      setSearching(false)
    }
  }

  async function confirmDelete(id: string) {
    if (deleting) return
    setDeleting(id)
    setError('')
    setNotice('')
    try {
      await deleteVectorMemory(id)
      setRecent((prev) => prev.filter((it) => it.id !== id))
      setResults((prev) => prev.filter((it) => it.id !== id))
      setPendingDelete('')
      setNotice('已删除这条向量记忆（不可恢复）')
      void refreshVectors()
    } catch (e) {
      setError('删除失败：' + errText(e))
    } finally {
      setDeleting('')
    }
  }

  const docCount = vectorStats?.count ?? vectorStats?.total_memories ?? null
  const renderRecord = (item: VectorItem, testId: string) => (
    <VectorRecord
      key={item.id}
      item={item}
      testId={testId}
      expanded={expandedId === item.id}
      onToggle={() => setExpandedId((prev) => (prev === item.id ? '' : item.id))}
      pendingDelete={pendingDelete === item.id}
      deleting={deleting === item.id}
      onAskDelete={() => setPendingDelete(item.id)}
      onCancelDelete={() => setPendingDelete('')}
      onConfirmDelete={() => void confirmDelete(item.id)}
    />
  )

  return (
    <div className="p-6">
      <div className="flex flex-col gap-4">
        <SectionTitle
          title="向量记忆"
          description="搜索、浏览和管理长期记忆；本页的检索、添加与删除只作用于向量库。"
        />
        {error ? <ErrorBox message={error} /> : null}
        {notice ? <Notice tone="success" size="sm" data-testid="memory-page-notice">{notice}</Notice> : null}

        {loading && !vectorStats ? <Loading /> : (
          <>
            <div className="grid gap-4 sm:grid-cols-2">
              <StatCard label="向量文档" value={docCount ?? '-'} icon={<Brain size={16} />} color="text-emerald-400" />
              <StatCard label="对话缓冲消息" value={overview?.message_count ?? '-'} icon={<MessageSquare size={16} />} color="text-amber-400" />
            </div>
            <p className="text-caption leading-5 text-slate-500">
              两份存储：向量文档用于本页的语义检索与增删；对话缓冲是会话消息（在「记忆运维」压缩、清空或按 msg_id 删除）。数字来源不同，不必相等。
            </p>

            <Card title="语义检索">
              <p className="text-caption leading-5 text-slate-500">
                用一句话描述想找的内容（不是关键词精确匹配）。按语义相关性返回记忆；结果会标出后端给出的「距离」（越小越相关）或「相关度」。
              </p>
              <div className="mt-2 flex gap-2">
                <Input
                  value={searchQ}
                  onChange={(e) => setSearchQ(e.target.value)}
                  onKeyDown={(e) => e.key === 'Enter' && void doSearch()}
                  placeholder="例如：我之前约定的发布流程是什么？"
                  aria-label="语义检索输入"
                  size="md"
                  className="flex-1"
                />
                <Button onClick={() => void doSearch()} variant="default" size="sm" disabled={searching || !searchQ.trim()} data-testid="vector-search-submit">
                  <Search size={14} /> {searching ? '检索中…' : '检索'}
                </Button>
              </div>
              {searching ? (
                <p className="mt-3 text-caption text-slate-500">检索中…</p>
              ) : searchedQ ? (
                results.length > 0 ? (
                  <div className="mt-3 flex flex-col gap-2" data-testid="vector-search-results">
                    {results.map((item) => renderRecord(item, 'vector-search-row'))}
                  </div>
                ) : (
                  <p className="mt-3 text-caption text-slate-500">没有检索到相关记忆。换个说法，或先在右侧添加 / 导入一条。</p>
                )
              ) : (
                <p className="mt-3 text-caption text-slate-500">输入一句话后按「检索」，这里会显示最相关的记忆。</p>
              )}
            </Card>

            <div className="grid gap-4 lg:grid-cols-2">
              <Card title="最近写入">
                <div className="flex items-start justify-between gap-2">
                  <p className="text-caption leading-5 text-slate-500">
                    最近 20 条向量文档（按写入时间倒序）；可展开看全文或删除单条。
                  </p>
                  <Button variant="ghost" size="xs" onClick={() => void refreshVectors()} disabled={loading} aria-label="刷新最近写入">
                    <RefreshCw size={12} /> 刷新
                  </Button>
                </div>
                <div className="mt-3 flex max-h-96 flex-col gap-2 overflow-auto pr-1" data-testid="vector-recent-list">
                  {recent.length === 0 ? (
                    <p className="text-caption text-slate-500">还没有向量记忆。可以在右侧手动添加，或导入外部记忆。</p>
                  ) : recent.map((item) => renderRecord(item, 'vector-recent-row'))}
                </div>
              </Card>

              <Card title="手动添加">
                <p className="text-caption leading-5 text-slate-500">
                  直接写入向量库，保存后即可被语义检索；不会出现在会话消息里。适合记事实、偏好、约定或经验。
                </p>
                <Textarea
                  value={manualText}
                  onChange={(e) => setManualText(e.target.value)}
                  rows={5}
                  placeholder="要长期记住什么？例如：回答先给结论，再给依据……"
                  aria-label="要写入向量库的内容"
                  className="mt-2 text-ui"
                />
                <Button variant="primary" size="md" className="mt-3" onClick={() => void saveManual()} disabled={saving || !manualText.trim()}>
                  <Plus size={14} /> {saving ? '写入中…' : '写入向量库'}
                </Button>
              </Card>
            </div>

            <Card title="导入外部记忆">
              <p className="text-caption leading-5 text-slate-500">
                从 Claude Code / Trae / DeepSeek Harness 的本地记录提炼记忆（DSH 只取真人提问；先预览、勾选后再写入知识卡片或向量记忆）。
                原始会话（DSH / Claude / Trae）请走会话栏「导入会话」。
              </p>
              <Button variant="default" size="sm" className="mt-2" onClick={() => setShowImport((v) => !v)} aria-expanded={showImport} data-testid="memory-import-toggle">
                {showImport ? '收起导入面板' : '展开导入面板'}
              </Button>
            </Card>
            {showImport ? <MemoryImportPanel /> : null}
          </>
        )}
      </div>
    </div>
  )
}
