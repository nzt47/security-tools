/**
 * 知识库系统（统一工作台 · 记忆管理/知识库）—— 完整功能版（P1-1 自 legacy /knowledge 迁入）
 * --------------------------------------------------------------------------------
 * 功能：
 *   1) 列表与统计（默认）：只读统计（卡片总数/健康分/图谱节点/图谱连线）+ 状态/类型筛选
 *      的卡片表格（行点击打开详情、行内编辑/删除、新建入口）
 *   2) 融合检索：POST /api/knowledge/query（RRF 融合 + 双链扩展 + rerank 精排，命中可开详情）
 *   3) 健康巡检：GET /api/knowledge/lint（健康分 + 孤儿/死链/索引漂移/超期未访问/建议）
 *   4) 详情抽屉（CardDetail）：frontmatter + 正文 + 出链/入链 + 矛盾标记，双链可跳转
 *   5) 增删改：新建/编辑弹层（CardForm）+ 删除（409 入链保护提示）
 *
 * 数据层：统一使用 src/api/knowledge.ts（底层 lib/apiClient.request + ApiError）——
 *   与 legacy 页同一套 token（authHeader）注入与 JSON 错误体解析（404/409/422/503 可读文本）。
 * 组件：复用 src/components/Knowledge/{StatusBadge,CardDetail,CardForm}（自带深色 kb- 样式），
 *   页面外壳按工作台惯例（p-6 + hub 通用组件，外层 ContentPanel 已提供滚动区）。
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { BookOpen, Plus, RefreshCw, Search } from 'lucide-react'
import type { Card, CardDetail, CardInput, HealthReport, KnowledgeHit } from '../../../api/knowledge-types'
import {
  listCards,
  getCard,
  createCard,
  updateCard,
  deleteCard,
  searchKnowledge,
  getLint,
  getGraph,
} from '../../../api/knowledge'
import { ApiError } from '../../../lib/apiClient'
import { Button, Notice, SectionTitle, StatCard, Tabs } from '../components/ui'
import CardDetailView from '../../../components/Knowledge/CardDetail'
import CardForm from '../../../components/Knowledge/CardForm'
import KnowledgeListSection from '../../../components/Knowledge/KnowledgeListSection'
import KnowledgeSearchSection from '../../../components/Knowledge/KnowledgeSearchSection'
import KnowledgeLintSection from '../../../components/Knowledge/KnowledgeLintSection'

type TabKey = 'list' | 'search' | 'lint'

const TABS: { key: TabKey; label: string; hint: string }[] = [
  { key: 'list', label: '列表与统计', hint: '卡片 CRUD / 状态与类型筛选' },
  { key: 'search', label: '融合检索', hint: 'RRF 融合 + 双链 + 精排' },
  { key: 'lint', label: '健康巡检', hint: '孤儿 / 死链 / 索引漂移' },
]

/** 统一错误文本提取（ApiError 优先返回后端可读错误） */
function errText(e: unknown): string {
  return e instanceof Error ? e.message : String(e)
}

const selectCls =
  'rounded-lg border border-slate-700 bg-slate-900 px-2 py-1.5 text-xs text-slate-300 outline-hidden focus:border-cyan-600'

export default function MemoryKnowledge() {
  // ── 列表与统计 ──
  const [cards, setCards] = useState<Card[]>([])
  const [loading, setLoading] = useState(true)
  const [listError, setListError] = useState('')
  const [statusFilter, setStatusFilter] = useState('')
  const [typeFilter, setTypeFilter] = useState('')
  const [topicFilter, setTopicFilter] = useState('')

  // ── 图谱统计（只读视图保留 /graph 数据）──
  const [graphInfo, setGraphInfo] = useState<{ nodes: number; edges: number } | null>(null)

  // ── 融合检索 ──
  const [tab, setTab] = useState<TabKey>('list')
  const [query, setQuery] = useState('')
  const [hits, setHits] = useState<KnowledgeHit[]>([])
  const [searching, setSearching] = useState(false)
  const [searchError, setSearchError] = useState('')

  // ── 健康巡检 ──
  const [report, setReport] = useState<HealthReport | null>(null)
  const [lintLoading, setLintLoading] = useState(true)
  const [lintError, setLintError] = useState('')

  // ── 详情抽屉 ──
  const [detailCard, setDetailCard] = useState<CardDetail | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)

  // ── 新建/编辑 ──
  const [formOpen, setFormOpen] = useState(false)
  const [editing, setEditing] = useState<Card | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const [formError, setFormError] = useState('')

  // ── 操作提示 ──
  const [notice, setNotice] = useState('')

  // ── 数据加载 ──
  const loadCards = useCallback(async () => {
    setLoading(true)
    setListError('')
    try {
      const res = await listCards()
      setCards(res.cards)
    } catch (e) {
      setListError(errText(e))
      setCards([])
    } finally {
      setLoading(false)
    }
  }, [])

  const loadLint = useCallback(async () => {
    setLintLoading(true)
    setLintError('')
    try {
      const res = await getLint()
      setReport(res.report)
    } catch (e) {
      setLintError(errText(e))
      setReport(null)
    } finally {
      setLintLoading(false)
    }
  }, [])

  const loadGraph = useCallback(async () => {
    try {
      const res = await getGraph()
      setGraphInfo({ nodes: res.nodes.length, edges: res.edges.length })
    } catch {
      setGraphInfo(null)
    }
  }, [])

  const reloadAll = useCallback(() => {
    loadCards()
    loadLint()
    loadGraph()
  }, [loadCards, loadLint, loadGraph])

  // 初始化：列表 + 健康报告 + 图谱
  useEffect(() => {
    loadCards()
    loadLint()
    loadGraph()
  }, [loadCards, loadLint, loadGraph])

  // ── 客户端筛选（列表全量拉取后本地过滤，统计始终反映全量）──
  const visibleCards = cards.filter(
    (c) =>
      (!statusFilter || c.status === statusFilter) &&
      (!typeFilter || c.type === typeFilter) &&
      (!topicFilter || (c.topic || 'general') === topicFilter),
  )

  // ── 融合检索 ──
  const handleSearch = async () => {
    const q = query.trim()
    if (!q) return
    setSearching(true)
    setSearchError('')
    try {
      const res = await searchKnowledge(q, 5)
      setHits(res.hits)
    } catch (e) {
      setSearchError(errText(e))
      setHits([])
    } finally {
      setSearching(false)
    }
  }

  // ── 详情抽屉（竞态守卫：快速切换时丢弃过期响应）──
  const detailSeqRef = useRef(0)
  const openDetail = useCallback(async (slug: string) => {
    const seq = ++detailSeqRef.current
    setDetailLoading(true)
    setDetailCard(null)
    try {
      const res = await getCard(slug)
      if (seq !== detailSeqRef.current) return
      setDetailCard(res.card)
    } catch (e) {
      if (seq !== detailSeqRef.current) return
      setDetailCard(null)
      setListError(errText(e))
    } finally {
      if (seq === detailSeqRef.current) setDetailLoading(false)
    }
  }, [])

  // ── 新建/编辑提交 ──
  const handleSubmitForm = async (payload: CardInput) => {
    setSubmitting(true)
    setFormError('')
    try {
      if (editing) {
        await updateCard(editing.slug, payload)
        setNotice(`已更新卡片「${editing.slug}」`)
      } else {
        await createCard(payload)
        setNotice(`已创建卡片「${payload.slug}」`)
      }
      setFormOpen(false)
      setEditing(null)
      await loadCards()
      loadLint()
    } catch (e) {
      setFormError(errText(e))
    } finally {
      setSubmitting(false)
    }
  }

  // ── 删除（409 入链保护提示）──
  const handleDelete = async (slug: string) => {
    if (!window.confirm(`确认删除卡片「${slug}」？`)) return
    try {
      await deleteCard(slug)
      setNotice(`已删除卡片「${slug}」`)
      await loadCards()
      loadLint()
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) {
        const detail = e.details as { incoming_links?: string[] } | undefined
        const refs = detail?.incoming_links?.join(', ') ?? '未知'
        window.alert(`删除被拒：该卡片存在入链，引用方需先解除引用。引用方: ${refs}`)
      } else {
        setListError(errText(e))
      }
    }
  }

  // ── 状态/类型分布（统计行）──
  const countBy = (fn: (c: Card) => boolean) => cards.filter(fn).length

  const score = report?.health_score
  const scoreColor =
    score === undefined ? 'text-slate-500' : score >= 90 ? 'text-emerald-400' : score >= 70 ? 'text-amber-400' : 'text-red-400'

  return (
    <div className="p-6">
      <SectionTitle
        title="知识库系统"
        description="知识卡片管理 · 融合检索 · 健康巡检 · 双链图谱"
        actions={
          <>
            <Button
              variant="primary"
              size="sm"
              onClick={() => { setEditing(null); setFormError(''); setFormOpen(true) }}
            >
              <Plus size={13} /> 新建卡片
            </Button>
            <Button
              type="button"
              variant="default" size="sm"
              onClick={reloadAll}
            >
              <RefreshCw size={12} /> 刷新
            </Button>
          </>
        }
      />

      {notice && (
        <Notice tone="info" size="md" className="mb-4">
          {notice}
        </Notice>
      )}

      {/* ── 只读统计行（卡片总数 / 健康分 / 图谱节点 / 图谱连线）── */}
      <div className="mb-4 grid grid-cols-2 gap-4 md:grid-cols-4">
        <StatCard label="卡片总数" value={cards.length} icon={<BookOpen size={16} />} />
        <StatCard
          label="健康分"
          value={score === undefined ? '-' : score.toFixed(1)}
          icon={<RefreshCw size={16} />}
          color={scoreColor}
        />
        <StatCard
          label="图谱节点"
          value={graphInfo?.nodes ?? '-'}
          icon={<BookOpen size={16} />}
          color="text-emerald-400"
        />
        <StatCard
          label="图谱连线"
          value={graphInfo?.edges ?? '-'}
          icon={<RefreshCw size={16} />}
          color="text-amber-400"
        />
      </div>

      {/* ── Tab 导航 ── */}
      <div className="mb-4 flex flex-wrap gap-2">
        <Tabs
          variant="pill"
          size="sm"
          value={tab}
          onChange={(v) => setTab(v as typeof tab)}
          items={TABS.map((t) => ({
            value: t.key,
            label: <>{t.key === 'search' ? <Search size={12} /> : null}{t.label}</>,
            title: t.hint,
          }))}
        />
      </div>

      {/* ═══ Tab 1 · 列表与统计（独立加载/错误态）═══ */}
      {tab === 'list' && (
        <KnowledgeListSection
          cards={cards}
          visibleCards={visibleCards}
          loading={loading}
          listError={listError}
          statusFilter={statusFilter}
          typeFilter={typeFilter}
          topicFilter={topicFilter}
          onStatusFilter={setStatusFilter}
          onTypeFilter={setTypeFilter}
          onTopicFilter={setTopicFilter}
          onOpenDetail={openDetail}
          onEdit={(c) => { setEditing(c); setFormError(''); setFormOpen(true) }}
          onDelete={handleDelete}
          onImported={reloadAll}
        />
      )}

      {/* ═══ Tab 2 · 融合检索 ═══ */}
      {tab === 'search' && (
        <KnowledgeSearchSection
          query={query}
          onQueryChange={setQuery}
          searching={searching}
          error={searchError}
          hits={hits}
          onSearch={handleSearch}
          onOpenDetail={openDetail}
        />
      )}

      {/* ═══ Tab 3 · 健康巡检 ═══ */}
      {tab === 'lint' && (
        <KnowledgeLintSection
          loading={lintLoading}
          error={lintError}
          report={report}
          scoreColor={scoreColor}
          onReload={loadLint}
        />
      )}

      {/* ── 详情抽屉（复用 legacy CardDetail 组件）── */}
      {/* 弹层一律 createPortal 到 document.body：mosaic 面板 body 的 z-index:1 是层叠上下文，
          留在页面内会被右坞盖住（2026-12-31 遮挡修复） */}
      {detailLoading && createPortal(
        <div className="fixed inset-0 z-1100 flex items-center justify-center">
          <div className="rounded-lg border border-slate-700 bg-slate-900 px-5 py-3 text-sm text-slate-300 shadow-2xl">
            加载详情中…
          </div>
        </div>,
        document.body,
      )}
      {detailCard && (
        <CardDetailView
          card={detailCard}
          onOpenLink={openDetail}
          onClose={() => setDetailCard(null)}
        />
      )}

      {/* ── 新建/编辑弹层（表单复用 legacy CardForm 组件）── */}
      {formOpen && createPortal(
        <div
          className="fixed inset-0 z-1050 flex items-center justify-center bg-black/50"
          onClick={() => { if (!submitting) { setFormOpen(false); setEditing(null) } }}
        >
          <div
            className="max-h-[88vh] w-[560px] max-w-[94vw] overflow-y-auto rounded-xl border border-slate-700 bg-[#1b1e24] p-5 text-slate-200 shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <h3 className="mb-3 text-body font-semibold text-slate-100">
              {editing ? `编辑卡片: ${editing.slug}` : '新建卡片'}
            </h3>
            <CardForm
              initial={editing ?? undefined}
              onSubmit={handleSubmitForm}
              onCancel={() => { setFormOpen(false); setEditing(null) }}
              submitting={submitting}
            />
            {formError && (
              <Notice tone="danger" className="mt-3">
                {formError}
              </Notice>
            )}
          </div>
        </div>,
        document.body,
      )}
    </div>
  )
}
