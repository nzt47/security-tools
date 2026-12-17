/**
 * InsightHistoryButton —— 顶栏「观测摘要 · 最近 24h」入口（2026-12-12）
 * ------------------------------------------------------------------
 * 为什么要这个入口：横幅是**一次提示**（同一 key 在抑制窗口内只弹一次），弹过之后
 * 页面上就再也看不到它了 —— 用户会以为"没在观测"。这里把「最近 24 小时记录过什么」
 * 做成**只读历史**：后端 /api/cp/insights/history 只读回放日志，
 * **不读写抑制状态** ⇒ 点开历史不会把下一次提示吃掉，也不会因为弹过就查不到。
 *
 * 纪律（与横幅同一套）：
 *   · 只读：本组件只有 GET，没有任何写动作；
 *   · 不自算：文案/依据全部来自后端记录，不在前端做第二套判断；
 *   · 空态要说话：「最近 24 小时没有观测摘要」比一张空白弹窗诚实。
 */
import { useEffect, useState } from 'react'
import { History, Loader2 } from 'lucide-react'
import { Button, ModalBase } from '@/components/ui'
import { CP_INSIGHTS_HISTORY } from '@/api/endpoints'
import { request } from '@/lib/apiClient'
import { insightTargetText } from '@/lib/insightTarget'
import { useWorkbenchNav } from '../../workbench/navStore'

/** 回放日志一行（后端 agent/monitoring/insights.py::history 原样返回） */
interface InsightHistoryRow {
  ts?: number
  at?: string
  leaf?: string
  /** 面板 + 页签（2026-12-13 起落盘）：用来回答"叶子的哪个 TAB 变了" */
  panel?: string
  tab?: string
  link?: string
  external?: string
  id?: string
  level?: string
  text?: string
  basis?: Record<string, unknown>
}

interface InsightHistoryResp {
  ok?: boolean
  total?: number
  items?: InsightHistoryRow[]
  truncated?: boolean
}

const LEVEL_LABEL: Record<string, string> = { info: '提示', warn: '注意', critical: '严重' }
const LEVEL_TONE: Record<string, string> = {
  info: 'text-cyan-300',
  warn: 'text-amber-300',
  critical: 'text-red-300',
}

function timeText(row: InsightHistoryRow): string {
  if (row.at) return String(row.at).replace('T', ' ').slice(5, 16)
  if (typeof row.ts === 'number') {
    const d = new Date(row.ts * 1000)
    const p = (n: number) => String(n).padStart(2, '0')
    return p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes())
  }
  return '—'
}

export default function InsightHistoryButton({ hours = 24 }: { hours?: number }) {
  const [open, setOpen] = useState(false)
  const [rows, setRows] = useState<InsightHistoryRow[]>([])
  const [total, setTotal] = useState(0)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  // 跳转 = 关弹窗 + 交给 navStore（写 ?tab= 并让目标页重挂载）
  const jumpTo = useWorkbenchNav((s) => s.jumpTo)

  const load = async () => {
    setLoading(true)
    setError('')
    try {
      // 观测摘要端点是**裸 JSON**（不是 v2 信封）⇒ 用 request，不用 getEnvelope
      const d = await request<InsightHistoryResp>(
        CP_INSIGHTS_HISTORY + '?hours=' + String(hours) + '&limit=100',
      )
      setRows(Array.isArray(d?.items) ? d.items : [])
      setTotal(typeof d?.total === 'number' ? d.total : (d?.items?.length ?? 0))
    } catch (e) {
      setRows([])
      setTotal(0)
      setError(String(e))
    } finally {
      setLoading(false)
    }
  }

  // 打开时取一次（关着不发请求）；关掉不清数据，再开先看到上次结果、同时后台刷新
  useEffect(() => {
    if (open) void load()
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 只在打开时拉一次
  }, [open])

  return (
    <>
      <Button
        type="button"
        variant="ghost"
        size="icon-toolbar"
        aria-label="观测摘要历史（最近 24 小时）"
        hint="最近 24 小时的观测摘要（只读历史；看它不会让提示重新弹）"
        onClick={() => setOpen(true)}
      >
        <History size={11} />
      </Button>
      <ModalBase
        open={open}
        onClose={() => setOpen(false)}
        title="最近 24 小时的观测摘要"
        ariaLabel="最近 24 小时的观测摘要"
        width="max-w-2xl"
        footer={
          <div className="flex justify-end gap-2">
            <Button type="button" variant="ghost" size="sm" onClick={() => void load()} disabled={loading}>
              刷新
            </Button>
            <Button type="button" variant="primary" size="sm" onClick={() => setOpen(false)}>
              关闭
            </Button>
          </div>
        }
      >
        <div className="space-y-2">
          <div className="text-caption text-muted-foreground">
            共 {total} 条 · 只读回放日志（这里看历史<strong>不会</strong>让横幅重新弹）
          </div>
          {loading && (
            <div className="flex items-center gap-2 py-6 text-caption text-muted-foreground">
              <Loader2 size={14} className="animate-spin" /> 读取中…
            </div>
          )}
          {!loading && error && (
            <div className="rounded-md border border-red-800/50 bg-red-900/15 px-3 py-2 text-caption text-red-200">
              读取失败：{error}
            </div>
          )}
          {!loading && !error && rows.length === 0 && (
            <div className="py-8 text-center text-caption text-muted-foreground" data-testid="insight-history-empty">
              最近 24 小时没有观测摘要 —— 没有变化就不会记录（这是设计，不是坏了）
            </div>
          )}
          {!loading && rows.length > 0 && (
            <div className="max-h-[55vh] space-y-2 overflow-y-auto pr-1" data-testid="insight-history-list">
              {rows.map((row, i) => {
                const level = String(row.level || 'info')
                const key = String(row.id || 'row') + '-' + String(row.ts || i)
                const tone = 'text-micro ' + (LEVEL_TONE[level] ?? LEVEL_TONE.info)
                return (
                  <div key={key} className="rounded-md border border-border px-3 py-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className={tone}>{LEVEL_LABEL[level] ?? level}</span>
                      <span className="text-micro text-muted-foreground">{timeText(row)}</span>
                      <span className="text-micro text-muted-foreground">
                        · {insightTargetText(row.panel || row.leaf || '', row.tab || '')}
                      </span>
                      <Button
                        type="button"
                        size="xs"
                        variant="ghost"
                        className="ml-auto"
                        onClick={() => {
                          setOpen(false)
                          jumpTo(row.panel || row.leaf || '', { tab: row.tab || '' })
                        }}
                        hint="跳到这条变化所在的面板与页签（会切到该页签）"
                      >
                        去看
                      </Button>
                    </div>
                    <div className="mt-1 text-body text-foreground">{row.text || ''}</div>
                  </div>
                )
              })}
            </div>
          )}
        </div>
      </ModalBase>
    </>
  )
}
