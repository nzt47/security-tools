/**
 * 智能体可读主题（只读，QuickNote 163①）：从 GET /api/agent-lines 读各条线的 topics 白名单，
 * 在知识库列表页把「哪些智能体读得到哪些主题类」摆出来。general = 默认公共类。
 * 修改入口在「智能工坊 → 智能体线」，本面板只读；取不到时不占版面。
 */
import { useEffect, useState } from 'react'
import { Users } from 'lucide-react'
import { hubGet } from '@/pages/hub/components/ui'
import { AGENT_LINES } from '@/api/endpoints'
import { normalizeTopics, topicLabel } from '@/lib/topics'

interface AgentLineLite { id: string; name?: string; enabled?: boolean; topics?: unknown }

export default function KnowledgeVisibilityPanel() {
  const [lines, setLines] = useState<AgentLineLite[] | null>(null)
  useEffect(() => {
    let alive = true
    ;(async () => {
      try {
        const resp = await hubGet<{ lines?: unknown; data?: { lines?: unknown } }>(AGENT_LINES)
        const root = resp && typeof resp === 'object' && 'data' in resp && resp.data ? resp.data : resp
        const arr = root && Array.isArray((root as { lines?: unknown }).lines)
          ? ((root as { lines: AgentLineLite[] }).lines) : []
        if (alive) setLines(arr)
      } catch {
        if (alive) setLines([])
      }
    })()
    return () => { alive = false }
  }, [])
  if (!lines || lines.length === 0) return null
  const enabled = lines.filter((l) => l.enabled !== false)
  if (enabled.length === 0) return null
  return (
    <div className="mb-3 rounded-lg border border-slate-800 bg-slate-900/40 p-2.5" data-testid="kb-visibility-panel">
      <div className="mb-1 flex flex-wrap items-center gap-1.5 text-caption text-slate-500">
        <Users size={11} className="text-cyan-400" />
        <span className="text-slate-300">智能体可读主题（只读）</span>
        <span>来自「智能工坊 → 智能体线」的 topics 白名单；general 为默认公共类；修改请到智能工坊</span>
      </div>
      <div className="flex flex-wrap gap-x-3 gap-y-1 text-micro text-slate-500">
        {enabled.map((l) => (
          <span key={l.id} className="whitespace-nowrap">
            <span className="text-slate-300">{l.name || l.id}</span>：
            {normalizeTopics(l.topics).map(topicLabel).join(' / ')}
          </span>
        ))}
      </div>
    </div>
  )
}
