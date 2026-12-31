/** 知识库「融合检索」Tab（2026-12-31 QuickNote 163④ 拆分重构）：纯展示，状态与检索由父页持有。 */
import { Search } from 'lucide-react'
import type { KnowledgeHit } from '@/api/knowledge-types'
import { Button, Card as HubCard, ErrorBox, Input, Loading } from '@/pages/hub/components/ui'
import StatusBadge from './StatusBadge'

export interface KnowledgeSearchSectionProps {
  query: string
  onQueryChange: (v: string) => void
  searching: boolean
  error: string
  hits: KnowledgeHit[]
  onSearch: () => void
  onOpenDetail: (slug: string) => void
}

export default function KnowledgeSearchSection({
  query, onQueryChange, searching, error, hits, onSearch, onOpenDetail,
}: KnowledgeSearchSectionProps) {
  return (
    <HubCard title="融合检索" actions={<span className="text-caption text-slate-500">RRF 融合 + 双链扩展 + 精排</span>}>
      <div className="flex gap-2">
        <Input
          value={query}
          onChange={(e) => onQueryChange(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter') onSearch() }}
          placeholder="输入问题，检索知识库（RRF 融合）"
          size="md"
          className="flex-1"
        />
        <Button
          variant="primary"
          size="md"
          onClick={onSearch}
          disabled={searching || !query.trim()}
        >
          <Search size={14} /> {searching ? '检索中…' : '检索'}
        </Button>
      </div>

      {error && <div className="mt-3"><ErrorBox message={error} /></div>}
      {searching && <div className="mt-3"><Loading text="检索中…" /></div>}

      <div className="mt-4 space-y-2">
        {!searching && hits.length === 0 && (
          <div className="py-8 text-center text-sm text-slate-600">
            {query.trim() ? '未命中任何卡片' : '输入问题开始融合检索'}
          </div>
        )}
        {hits.map((h) => (
          <div key={h.slug} className="rounded-lg border border-slate-800 bg-slate-900/60 px-3 py-2.5">
            <Button type="button" onClick={() => onOpenDetail(h.slug)} hint={`打开卡片: ${h.slug}`} variant="accent" size="sm">
              {h.title}
            </Button>
            <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-caption text-slate-500">
              <StatusBadge status={h.status} />
              <span className="font-mono text-slate-400">{h.source_ref}</span>
              <span className="font-mono text-cyan-500">
                score {h.score.toFixed(3)}
                {h.rerank_score != null && ` · rerank ${h.rerank_score.toFixed(3)}`}
              </span>
            </div>
            {h.snippet && <p className="mt-1.5 text-xs leading-relaxed text-slate-400">{h.snippet}</p>}
          </div>
        ))}
      </div>
    </HubCard>
  )
}
