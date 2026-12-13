/**
 * InsightBanner —— 观测摘要（2026-12-12）
 * ------------------------------------------------------------------
 * 放在「观测（只读）」组每个叶子最上面的一句话摘要：只陈述**有依据的变化**
 * （事实 / 越阈值 / 反例），默认静默（没有变化就什么都不渲染）。
 *
 * 数据源：GET /api/cp/insights?leaf=<key>（后端 agent/monitoring/insights.py）
 * 纪律：横幅只引用该叶子自己那份读数（basis 里写明来源/窗口/基准），
 *      不在这里做任何计算，避免与下方卡片出现第二套数。
 */
import { useEffect, useState } from 'react'
import { AlertTriangle, Info, Lightbulb, Siren } from 'lucide-react'
import { Button } from '@/components/ui'
import { CP_INSIGHTS } from '@/api/endpoints'
import { request } from '@/lib/apiClient'
import { insightTargetText, isAppLink } from '@/lib/insightTarget'

export type InsightLevel = 'info' | 'warn' | 'critical'

export interface InsightItem {
  id: string
  level: InsightLevel
  kind?: string
  text: string
  basis?: Record<string, unknown>
  /** app 内深链（`#/workbench?panel=...&tab=...`；旧日志里可能是外部 URL） */
  link?: string
  /** 外部地址（如 GitHub 那次 run）—— 与 app 内深链分开：点进去是另一个站 */
  external?: string
  /** 归属：叶子（面板）与页签（"哪个 TAB 有变化"的唯一来源） */
  panel?: string
  tab?: string
}

/** 只在这些叶子上请求（其余叶子没有规则，省一次请求） */
export const INSIGHT_LEAVES = new Set([
  'panorama/health',
  'panorama/runtime',
  'observability/logs',
  'replay',
  'governance/board',
  'governance/business',
])

const TONE: Record<InsightLevel, string> = {
  info: 'border-cyan-800/50 bg-cyan-900/15 text-cyan-200',
  warn: 'border-amber-800/50 bg-amber-900/15 text-amber-200',
  critical: 'border-red-800/60 bg-red-900/20 text-red-200',
}

function LevelIcon({ level }: { level: InsightLevel }) {
  if (level === 'critical') return <Siren size={13} className="shrink-0" />
  if (level === 'warn') return <AlertTriangle size={13} className="shrink-0" />
  return <Lightbulb size={13} className="shrink-0" />
}

export function InsightBanner({ leaf, onJump }: {
  leaf: string
  /** app 内跳转（面板 + 页签）。由 ContentPanel 注入 navStore.jumpTo；本组件不碰路由 */
  onJump?: (panel: string, tab: string) => void
}) {
  const [items, setItems] = useState<InsightItem[]>([])
  const [open, setOpen] = useState<Record<string, boolean>>({})
  const enabled = INSIGHT_LEAVES.has(leaf)

  useEffect(() => {
    if (!enabled) return
    let alive = true
    void (async () => {
      try {
        // 【为什么用 request 而不是 getEnvelope】观测摘要端点返回**普通 JSON**（不是 v2 信封）；
        // 信封解析器对无信封头的响应会抛错 ⇒ 横幅永远取不到数据（真机实测：接口 200 但页面不显示）。
        const d = await request<{ items?: InsightItem[] }>(
          `${CP_INSIGHTS}?leaf=${encodeURIComponent(leaf)}`,
        )
        if (alive) setItems(Array.isArray(d?.items) ? d.items : [])
      } catch {
        // 摘要失败不得挡住页面：静默（不渲染）
        if (alive) setItems([])
      }
    })()
    return () => {
      alive = false
    }
  }, [leaf, enabled])

  if (!enabled || items.length === 0) return null

  return (
    <div className="mb-2 space-y-1" data-testid="insight-banner">
      {items.map((item) => {
        const level = (item.level || 'info') as InsightLevel
        return (
          <div
            key={item.id}
            className={`flex flex-wrap items-start gap-2 rounded-md border px-2.5 py-1.5 text-caption ${TONE[level] ?? TONE.info}`}
            data-testid={`insight-${item.id}`}
          >
            <span className="mt-0.5"><LevelIcon level={level} /></span>
            <span className="min-w-0 flex-1">{item.text}</span>
            <span className="flex shrink-0 items-center gap-1">
              {/* 归属：说清是**哪个叶子的哪个 TAB**（2026-12-13）——"日成本涨了"发生在
                  治理看板的「成本 ROI」，不是整页。有页签才显示，叶级读数只显示叶子。 */}
              <span
                className="rounded border border-slate-600/50 px-1 text-micro whitespace-nowrap text-slate-300"
                data-testid={`insight-target-${item.id}`}
              >
                {insightTargetText(item.panel || leaf, item.tab || '')}
              </span>
              {item.basis && Object.keys(item.basis).length > 0 && (
                <Button
                  type="button"
                  size="xs"
                  variant="ghost"
                  onClick={() => setOpen((v) => ({ ...v, [item.id]: !v[item.id] }))}
                  hint="展开这条摘要的依据：来源 / 窗口 / 基准"
                >
                  <Info size={11} /> 依据
                </Button>
              )}
              {/* app 内跳转：交给 navStore.jumpTo（会写 ?tab= 并让目标页重挂载） */}
              {onJump ? (
                <Button
                  type="button"
                  size="xs"
                  variant="ghost"
                  onClick={() => onJump(item.panel || leaf, item.tab || '')}
                  hint={`跳到「${insightTargetText(item.panel || leaf, item.tab || '')}」看这条读数（会切到该页签）`}
                >
                  去看
                </Button>
              ) : item.link && isAppLink(item.link) ? (
                <a className="text-micro underline-offset-2 hover:underline" href={item.link}>
                  去看
                </a>
              ) : null}
              {item.external ? (
                <a
                  className="text-micro underline-offset-2 hover:underline"
                  href={item.external}
                  target="_blank"
                  rel="noreferrer"
                >
                  外部
                </a>
              ) : null}
            </span>
            {open[item.id] && item.basis && (
              <div className="basis-full pl-5 font-mono text-micro text-slate-400" data-testid={`insight-basis-${item.id}`}>
                {Object.entries(item.basis).map(([k, v]) => (
                  <span key={k} className="mr-3">{k}={String(v)}</span>
                ))}
              </div>
            )}
          </div>
        )
      })}
    </div>
  )
}
