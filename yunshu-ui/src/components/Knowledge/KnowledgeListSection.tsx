/**
 * 知识库「列表与统计」Tab（2026-12-31 QuickNote 163④ 拆分重构）：筛选栏 + 主题类说明 + 可读范围面板
 * + 卡片表 + 新增知识文档 + 批量导入。父页 MemoryKnowledge 只保留状态/加载/弹层编排。
 */
import { BookOpen } from 'lucide-react'
import type { Card } from '@/api/knowledge-types'
import { Badge, Button, Card as HubCard, DataTable, ErrorBox, Loading, Select } from '@/pages/hub/components/ui'
import { TOPIC_VOCABULARY, topicLabel } from '@/lib/topics'
import StatusBadge from './StatusBadge'
import KnowledgeAddPanel from '@/pages/hub/memory/KnowledgeAddPanel'
import KnowledgeBatchImport from './KnowledgeBatchImport'
import KnowledgeVisibilityPanel from './KnowledgeVisibilityPanel'

const TYPE_LABEL: Record<string, string> = { concepts: '概念', entities: '实体', insights: '洞见' }
const TYPE_BADGE: Record<string, 'cyan' | 'green' | 'amber'> = {
  concepts: 'cyan',
  entities: 'green',
  insights: 'amber',
}

export interface KnowledgeListSectionProps {
  cards: Card[]
  visibleCards: Card[]
  loading: boolean
  listError: string
  statusFilter: string
  typeFilter: string
  topicFilter: string
  onStatusFilter: (v: string) => void
  onTypeFilter: (v: string) => void
  onTopicFilter: (v: string) => void
  onOpenDetail: (slug: string) => void
  onEdit: (card: Card) => void
  onDelete: (slug: string) => void
  onImported: () => void
}

export default function KnowledgeListSection({
  cards, visibleCards, loading, listError, statusFilter, typeFilter, topicFilter,
  onStatusFilter, onTypeFilter, onTopicFilter, onOpenDetail, onEdit, onDelete, onImported,
}: KnowledgeListSectionProps) {
  const countBy = (fn: (c: Card) => boolean) => cards.filter(fn).length
  return (
    <>
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <Select value={statusFilter} onChange={onStatusFilter} aria-label="状态筛选" size="sm" placeholder="全部状态" placeholderOptionDisabled={false} options={[{ label: '草稿', value: 'draft' }, { label: '有效', value: 'current' }, { label: '归档', value: 'archive' }, { label: '未知', value: 'unknown' }]} />
        <Select value={typeFilter} onChange={onTypeFilter} aria-label="类型筛选" size="sm" placeholder="全部类型" placeholderOptionDisabled={false} options={[{ label: '概念', value: 'concepts' }, { label: '实体', value: 'entities' }, { label: '洞见', value: 'insights' }]} />
        <Select value={topicFilter} onChange={onTopicFilter} aria-label="主题类筛选" size="sm" placeholder="全部主题类" placeholderOptionDisabled={false} options={TOPIC_VOCABULARY.map((t) => ({ label: t.label, value: t.id }))} />
        <span className="text-xs text-slate-500">
          全库 {cards.length} 张
          {(['concepts', 'entities', 'insights'] as const).map((t) => (
            <span key={t} className="ml-2">
              {TYPE_LABEL[t]} {countBy((c) => c.type === t)}
            </span>
          ))}
          <span className="ml-2 text-slate-600">当前筛选显示 {visibleCards.length} 张</span>
        </span>
      </div>

      <p className="mb-2 text-caption text-slate-500">
        主题类（业务域）决定智能体可读范围：由「智能工坊 → 智能体线」的 topics 白名单（分身：memory_topics）控制；
        <span className="text-slate-400">general 是默认公共类</span>，内置智能体线均包含，可作为跨智能体共享的知识。
      </p>

      <KnowledgeVisibilityPanel />

      <HubCard title={`知识卡片（${visibleCards.length}/${cards.length}）`}>
        {loading ? (
          <Loading text="卡片列表加载中…" />
        ) : listError ? (
          <ErrorBox message={`卡片列表加载失败：${listError}`} />
        ) : visibleCards.length === 0 ? (
          <div className="flex flex-col items-center gap-2 py-10 text-sm text-slate-500">
            <BookOpen size={22} />
            <span>暂无卡片（知识库为空或筛选无结果）</span>
          </div>
        ) : (
          <DataTable<Card>
            data={visibleCards}
            keyField="slug"
            columns={[
              {
                key: 'title',
                title: '标题',
                render: (r) => (
                  <Button aria-label={`打开卡片: ${r.slug}`} variant="plain" size="bare"
                    type="button"
                    className="max-w-[320px] justify-start truncate text-left text-cyan-300 hover:text-cyan-200 hover:underline"
                    hint={`打开卡片: ${r.slug}`}
                    onClick={() => onOpenDetail(r.slug)}
                  >
                    {r.title || r.slug}
                  </Button>
                ),
              },
              {
                key: 'slug',
                title: 'slug',
                render: (r) => (
                  <span className="font-mono text-xs text-slate-500">{r.slug}</span>
                ),
              },
              {
                key: 'type',
                title: '类型',
                render: (r) => (
                  <Badge color={TYPE_BADGE[r.type] ?? 'slate'}>
                    {TYPE_LABEL[r.type] ?? r.type}
                  </Badge>
                ),
              },
              {
                key: 'topic',
                title: '主题类',
                render: (r) => (
                  <Badge color={(r.topic || 'general') === 'general' ? 'slate' : 'cyan'}>
                    {topicLabel(r.topic || 'general')}
                  </Badge>
                ),
              },
              {
                key: 'status',
                title: '状态',
                render: (r) => <StatusBadge status={r.status} />,
              },
              {
                key: 'date',
                title: '日期',
                render: (r) => (
                  <span className="font-mono text-xs text-slate-500">{r.date || '-'}</span>
                ),
              },
              {
                key: 'tags',
                title: '标签',
                render: (r) => (
                  <div className="flex flex-wrap gap-1">
                    {(r.tags ?? []).slice(0, 4).map((t, i) => (
                      <span
                        key={i}
                        className="rounded-sm bg-slate-800 px-1.5 py-0.5 text-xs text-slate-400"
                      >
                        #{t}
                      </span>
                    ))}
                  </div>
                ),
              },
              {
                key: 'actions',
                title: '操作',
                render: (r) => (
                  <div className="flex items-center gap-1">
                    <Button type="button" hint="编辑" onClick={() => onEdit(r)} variant="default" size="xs">
                      ✏️
                    </Button>
                    <Button type="button" aria-label="删除" hint="删除" onClick={() => onDelete(r.slug)} variant="danger-outline" size="xs">
                      🗑
                    </Button>
                  </div>
                ),
              },
            ]}
          />
        )}
      </HubCard>

      {/* 新增知识文档（向量库直写）：从健康巡检移到「列表与统计」，只挂一处。 */}
      <KnowledgeAddPanel />

      {/* 批量导入多格式文档/图像（QuickNote 163②） */}
      <KnowledgeBatchImport onImported={onImported} />
    </>
  )
}
