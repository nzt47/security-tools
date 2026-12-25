/**
 * InterruptedTurnsCard —— 上次中断的会话回合「待决定」卡片（P3 P1）
 * ------------------------------------------------------------------
 * 位置：会话任务页右栏页头与 ChatPanel 之间（不新开页面）。
 * 数据：GET /api/sessions/interrupted（默认关 CP_SESSION_TURNS_ENABLED，关时 404 disabled）。
 * 动作：
 *   - 恢复：POST /api/sessions/<id>/resume（后台开新一轮；按当前权限/主线/工具集重算，
 *     不继承旧授权/审批；不重复追加用户消息）。连续中断 >=2 时先就地确认再带
 *     confirm_crash_loop=true。
 *   - 丢弃：POST /api/sessions/<id>/dismiss（幂等；标记 dismissed 后不再提示）。
 * 只在有候选时出现；特性关闭（404 disabled）时静默隐藏，不打扰正常对话。
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import { AlertTriangle, Loader2, RotateCcw, Trash2 } from 'lucide-react'
import { Badge, Button, Card, Notice } from '@/components/ui'
import { ApiError } from '@/lib/apiClient'
import { sessionApi, type InterruptedTurn } from '@/lib/sessionApi'

export interface InterruptedTurnsCardProps {
  /** 当前会话 id（用于标出哪个候选属于当前会话） */
  activeSessionId?: string | null
  /** 恢复已发起：切到该会话并重新加载历史 */
  onResumed?: (sessionId: string) => void
  /** 轮询发现恢复轮产生新回复后，刷新当前会话消息 */
  onRefresh?: (sessionId: string) => void
}

const MAX_SHOWN = 3
const POLL_INTERVAL_MS = 3000
const POLL_MAX_TRIES = 80 // 约 4 分钟

type LastMessage = { timestamp: string; content: string }
type PendingResume = {
  sessionId: string
  baseline: LastMessage
  startedAt: number
  tries: number
}

function fmtTime(value?: string): string {
  if (!value) return ''
  const d = new Date(value)
  if (Number.isNaN(d.getTime())) return value
  return d.toLocaleString('zh-CN', { hour12: false })
}

function humanError(e: unknown): string {
  if (e instanceof ApiError) return e.message || `请求失败（${e.status}）`
  return e instanceof Error ? e.message : String(e)
}

async function readLastMessage(sessionId: string): Promise<LastMessage> {
  try {
    const msgs = await sessionApi.messages(sessionId, 20)
    const last = Array.isArray(msgs) && msgs.length ? msgs[msgs.length - 1] : null
    return { timestamp: String(last?.timestamp ?? ''), content: String(last?.content ?? '') }
  } catch {
    return { timestamp: '', content: '' }
  }
}

export function InterruptedTurnsCard({
  activeSessionId,
  onResumed,
  onRefresh,
}: InterruptedTurnsCardProps) {
  const [items, setItems] = useState<InterruptedTurn[]>([])
  const [disabled, setDisabled] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [busyKey, setBusyKey] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const [actionNotice, setActionNotice] = useState<string | null>(null)
  const [confirmResumeId, setConfirmResumeId] = useState<string | null>(null)
  const [confirmDismissId, setConfirmDismissId] = useState<string | null>(null)
  const [pending, setPending] = useState<{ sessionId: string; label: string } | null>(null)
  const pendingRef = useRef<PendingResume | null>(null)

  const load = useCallback(async () => {
    try {
      const resp = await sessionApi.interrupted()
      const list = Array.isArray(resp?.sessions) ? resp.sessions : []
      setItems(list)
      setDisabled(false)
      setLoadError(null)
    } catch (e) {
      if (e instanceof ApiError && e.status === 404 && e.code === 'disabled') {
        setDisabled(true)
        setItems([])
        setLoadError(null)
        return
      }
      setLoadError(humanError(e))
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  // 恢复轮在后台执行；轮询消息，发现新的 assistant 回复后通知页面刷新
  useEffect(() => {
    if (!pending) return
    const timer = window.setInterval(async () => {
      const p = pendingRef.current
      if (!p || p.sessionId !== pending.sessionId) return
      p.tries += 1
      if (p.tries > POLL_MAX_TRIES) {
        pendingRef.current = null
        setPending(null)
        setActionNotice('恢复已发起，但 4 分钟内未见新回复；可稍后刷新会话查看。')
        return
      }
      try {
        const msgs = await sessionApi.messages(p.sessionId, 20)
        const last = Array.isArray(msgs) && msgs.length ? msgs[msgs.length - 1] : null
        if (!last) return
        const role = String(last.role ?? '')
        if (role !== 'assistant' && role !== 'model') return
        const ts = String(last.timestamp ?? '')
        const content = String(last.content ?? '')
        const tsMs = Date.parse(ts)
        const isNew =
          (Number.isFinite(tsMs) && tsMs >= p.startedAt - 5000) ||
          (p.baseline.timestamp !== '' && ts !== p.baseline.timestamp) ||
          (p.baseline.content !== '' && content !== p.baseline.content)
        if (isNew) {
          pendingRef.current = null
          setPending(null)
          onRefresh?.(p.sessionId)
        }
      } catch {
        /* 单次轮询失败忽略，下一轮继续 */
      }
    }, POLL_INTERVAL_MS)
    return () => window.clearInterval(timer)
  }, [pending, onRefresh])

  const handleResume = async (it: InterruptedTurn, confirmed: boolean) => {
    if (busyKey) return
    if (it.crash_loop && !confirmed) {
      setConfirmResumeId(it.turn_id)
      setConfirmDismissId(null)
      return
    }
    setBusyKey(`resume:${it.turn_id}`)
    setActionError(null)
    setActionNotice(null)
    try {
      const baseline = await readLastMessage(it.session_id)
      const startedAt = Date.now()
      const res = await sessionApi.resumeInterrupted(
        it.session_id,
        it.turn_id,
        Boolean(it.crash_loop),
      )
      setItems((prev) => prev.filter((x) => x.turn_id !== it.turn_id))
      setConfirmResumeId(null)
      if (!res?.already) {
        pendingRef.current = { sessionId: it.session_id, baseline, startedAt, tries: 0 }
        setPending({ sessionId: it.session_id, label: it.session_title || it.session_id })
      }
      onResumed?.(it.session_id)
      void load()
    } catch (e) {
      setActionError(humanError(e))
    } finally {
      setBusyKey(null)
    }
  }

  const handleDismiss = async (it: InterruptedTurn) => {
    if (busyKey) return
    setBusyKey(`dismiss:${it.turn_id}`)
    setActionError(null)
    setActionNotice(null)
    try {
      await sessionApi.dismissInterrupted(it.session_id, it.turn_id)
      setItems((prev) => prev.filter((x) => x.turn_id !== it.turn_id))
      setConfirmDismissId(null)
      void load()
    } catch (e) {
      setActionError(humanError(e))
    } finally {
      setBusyKey(null)
    }
  }

  if (disabled) return null
  if (!items.length && !loadError && !actionError && !pending && !actionNotice) return null

  const shown = items.slice(0, MAX_SHOWN)
  const busy = busyKey !== null

  return (
    <Card
      data-testid="interrupted-turns-card"
      className="mx-4 mt-2 border-warning/40 bg-warning/5 p-3"
    >
      <div className="flex flex-wrap items-center gap-2">
        <AlertTriangle size={14} className="shrink-0 text-warning" aria-hidden />
        <h3 className="text-ui font-medium text-warning">上次中断的会话（待决定）</h3>
        {items.length > 0 && <Badge tone="warning" size="sm">{items.length}</Badge>}
        <span className="text-micro text-slate-500">
          恢复 = 按当前权限/主线重跑最近一条用户提问（不会自动续跑）；丢弃 = 不再提示该回合
        </span>
        <Button
          type="button"
          variant="ghost"
          size="xs"
          className="ml-auto"
          onClick={() => void load()}
          hint="重新读取中断候选列表"
        >
          刷新
        </Button>
      </div>

      {loadError && (
        <Notice tone="warning" size="sm" className="mt-2">
          中断候选读取失败：{loadError}
        </Notice>
      )}
      {actionError && (
        <Notice tone="danger" size="sm" className="mt-2">
          {actionError}
        </Notice>
      )}
      {actionNotice && (
        <Notice tone="info" size="sm" className="mt-2">
          {actionNotice}
        </Notice>
      )}
      {pending && (
        <Notice tone="info" size="sm" className="mt-2" title="正在恢复">
          <span className="flex items-center gap-1.5">
            <Loader2 size={12} className="animate-spin" aria-hidden />
            正在恢复「{pending.label}」：回复完成后会自动刷新会话消息…
          </span>
        </Notice>
      )}

      <div className="mt-2 space-y-1.5">
        {shown.map((it) => {
          const gone = it.session_exists === false
          const confirmResume = confirmResumeId === it.turn_id
          const confirmDismiss = confirmDismissId === it.turn_id
          return (
            <div
              key={it.turn_id}
              className="rounded-md border border-warning/20 bg-slate-950/30 px-2 py-1.5"
            >
              <div className="flex flex-wrap items-center gap-2">
                <span
                  className="min-w-0 max-w-[320px] truncate text-body text-slate-200"
                  title={it.session_title || it.session_id}
                >
                  {it.session_title || it.session_id}
                </span>
                {activeSessionId === it.session_id && (
                  <Badge tone="primary" size="sm">当前会话</Badge>
                )}
                {it.crash_loop && (
                  <Badge tone="danger" size="sm">
                    连续中断 {it.consecutive_interrupted ?? 2} 次
                  </Badge>
                )}
                {gone && <Badge tone="neutral" size="sm">会话已删除</Badge>}
                <span className="text-micro text-slate-500">{fmtTime(it.started_at)}</span>
                <span className="ml-auto flex shrink-0 items-center gap-1.5">
                  {confirmResume ? (
                    <>
                      <span className="text-micro text-warning">
                        连续中断需确认：再次恢复会重新跑模型
                      </span>
                      <Button
                        type="button"
                        size="xs"
                        variant="danger"
                        data-testid={`interrupted-confirm-resume-${it.turn_id}`}
                        disabled={busy}
                        onClick={() => void handleResume(it, true)}
                        hint="确认再次恢复：按当前权限/主线重新跑最近一条用户提问"
                      >
                        确认恢复
                      </Button>
                      <Button
                        type="button"
                        size="xs"
                        variant="ghost"
                        disabled={busy}
                        onClick={() => setConfirmResumeId(null)}
                        hint="取消恢复"
                      >
                        取消
                      </Button>
                    </>
                  ) : confirmDismiss ? (
                    <>
                      <span className="text-micro text-slate-400">
                        丢弃后不再提示该中断回合
                      </span>
                      <Button
                        type="button"
                        size="xs"
                        variant="danger"
                        data-testid={`interrupted-confirm-dismiss-${it.turn_id}`}
                        disabled={busy}
                        onClick={() => void handleDismiss(it)}
                        hint="确认丢弃该中断回合"
                      >
                        确认丢弃
                      </Button>
                      <Button
                        type="button"
                        size="xs"
                        variant="ghost"
                        disabled={busy}
                        onClick={() => setConfirmDismissId(null)}
                        hint="取消丢弃"
                      >
                        取消
                      </Button>
                    </>
                  ) : (
                    <>
                      <Button
                        type="button"
                        size="xs"
                        variant="primary"
                        data-testid={`interrupted-resume-${it.turn_id}`}
                        disabled={busy || gone}
                        title={gone ? '会话已删除，不能恢复（只能丢弃）' : undefined}
                        onClick={() => void handleResume(it, false)}
                        hint="恢复：按当前权限/主线重新跑最近一条用户提问（后台执行）"
                      >
                        <RotateCcw size={11} /> 恢复
                      </Button>
                      <Button
                        type="button"
                        size="xs"
                        variant="ghost"
                        data-testid={`interrupted-dismiss-${it.turn_id}`}
                        disabled={busy}
                        onClick={() => {
                          setConfirmDismissId(it.turn_id)
                          setConfirmResumeId(null)
                        }}
                        hint="丢弃：标记为已丢弃，不再提示该中断回合"
                      >
                        <Trash2 size={11} /> 丢弃
                      </Button>
                    </>
                  )}
                </span>
              </div>
              {it.prompt_preview && (
                <div className="mt-1 line-clamp-2 text-caption text-slate-400" title={it.prompt_preview}>
                  {it.prompt_preview}
                </div>
              )}
            </div>
          )
        })}
      </div>

      {items.length > shown.length && (
        <div className="mt-1 text-micro text-slate-500">
          还有 {items.length - shown.length} 个中断会话……
        </div>
      )}
    </Card>
  )
}

export default InterruptedTurnsCard
