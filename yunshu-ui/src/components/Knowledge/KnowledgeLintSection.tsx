/** 知识库「健康巡检」Tab（2026-12-31 QuickNote 163④ 拆分重构）：健康分 / 孤儿 / 死链 / 索引漂移 / 超期 / 矛盾 / 建议。 */
import type { ReactNode } from 'react'
import { RefreshCw } from 'lucide-react'
import type { HealthReport } from '@/api/knowledge-types'
import { Button, Card as HubCard, ErrorBox, Loading } from '@/pages/hub/components/ui'

export interface KnowledgeLintSectionProps {
  loading: boolean
  error: string
  report: HealthReport | null
  scoreColor: string
  onReload: () => void
}

export default function KnowledgeLintSection({ loading, error, report, scoreColor, onReload }: KnowledgeLintSectionProps) {
  return (
    <HubCard
      title="健康巡检"
      actions={(
        <Button type="button" onClick={onReload} variant="default" size="xs">
          <RefreshCw size={11} /> 重新巡检
        </Button>
      )}
    >
      {loading ? (
        <Loading text="健康报告加载中…" />
      ) : error ? (
        <ErrorBox message={error} />
      ) : !report ? (
        <div className="py-8 text-center text-sm text-slate-600">暂无健康报告</div>
      ) : (
        <div>
          <div className="flex flex-wrap items-end gap-6 rounded-lg border border-slate-800 bg-slate-900/60 px-4 py-3">
            <div>
              <div className={`text-h1 font-bold ${scoreColor}`}>
                {report.health_score.toFixed(1)}
              </div>
              <div className="mt-1 text-caption text-slate-500">健康分（0-100）</div>
            </div>
            <div className="text-xs text-slate-500">
              共 {report.total_cards} 张卡片 · 巡检于 {report.checked_at}
            </div>
          </div>

          <div className="mt-4 grid grid-cols-2 gap-3 md:grid-cols-4">
            {[
              { label: '孤儿卡片', value: report.orphans.length },
              { label: '死链', value: report.broken_links.length },
              { label: '索引漂移', value: report.index_drift.length },
              { label: '超期未访问', value: report.stale_cards.length },
            ].map((s) => (
              <div key={s.label} className="rounded-lg border border-slate-800 bg-slate-900/60 p-3 text-center">
                <div className="text-xl font-semibold text-slate-100">{s.value}</div>
                <div className="mt-0.5 text-caption text-slate-500">{s.label}</div>
              </div>
            ))}
          </div>

          {report.broken_links.length > 0 && (
            <div className="mt-4">
              <div className="mb-1 text-xs font-semibold text-slate-400">死链明细</div>
              <div className="space-y-1 rounded-lg border border-slate-800 bg-slate-900/60 px-3 py-2 text-xs text-slate-400">
                {report.broken_links.map((b, i) => (
                  <div key={i} className="flex flex-wrap gap-1.5">
                    <span className="text-slate-300">{b.from_slug}</span>
                    <span className="text-slate-600">→</span>
                    <span className="text-red-400">{b.to_slug}</span>
                  </div>
                ))}
              </div>
            </div>
          )}

          {report.orphans.length > 0 && (
            <LintSection title={`孤儿卡片（${report.orphans.length} · 无入链）`}>
              <div className="break-all text-xs leading-relaxed text-slate-400">
                {report.orphans.join('，')}
              </div>
            </LintSection>
          )}

          {report.index_drift.length > 0 && (
            <LintSection title={`索引漂移（${report.index_drift.length} · index.md 不同步）`}>
              <div className="break-all text-xs leading-relaxed text-slate-400">
                {report.index_drift.join('，')}
              </div>
            </LintSection>
          )}

          {report.stale_cards.length > 0 && (
            <LintSection title={`超期未访问（${report.stale_cards.length}）`}>
              {report.stale_cards.map((s, i) => (
                <div key={i} className="text-xs text-slate-400">
                  {s.slug} · {s.days_unaccessed} 天未访问
                </div>
              ))}
            </LintSection>
          )}

          {report.unresolved_conflicts.length > 0 && (
            <LintSection title={`未裁决矛盾（${report.unresolved_conflicts.length}）`}>
              {report.unresolved_conflicts.map((c, i) => (
                <div key={i} className="text-xs text-amber-400/90">
                  {c.slug} → {c.target_slug}
                </div>
              ))}
            </LintSection>
          )}

          {report.suggestions.length > 0 && (
            <LintSection title="建议">
              <ul className="ml-4 list-disc space-y-0.5 text-xs leading-relaxed text-slate-400">
                {report.suggestions.map((s, i) => (
                  <li key={i}>{s}</li>
                ))}
              </ul>
            </LintSection>
          )}
        </div>
      )}
    </HubCard>
  )
}

/** 健康巡检段落小标题容器 */
function LintSection({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="mt-4">
      <div className="mb-1.5 text-xs font-semibold text-slate-400">{title}</div>
      <div className="space-y-1 rounded-lg border border-slate-800 bg-slate-900/60 px-3 py-2">{children}</div>
    </div>
  )
}
