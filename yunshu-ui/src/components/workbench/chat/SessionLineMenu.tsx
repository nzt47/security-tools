/**
 * SessionLineMenu —— 会话「主线」选择器（2026-12-12）
 * ------------------------------------------------------------------
 * 与 SessionAgentMenu 的分工：那个选「谁来说话」（母体 / 分身，会话级 agent）；
 * 本组件选「按哪条主线装配」（会话级 line）——主线只影响装配：
 *   prompt 片段 / 工具排序与上限（max_tools）/ 记忆 topics / 上下文窗口默认。
 *   **它不是"换身份"**，所以文案里不出现「切换智能体」。
 *
 * 数据源：GET /api/agent-lines → {ok, active, lines:[...]}
 * 写入：  PUT /api/sessions/<id>/line {line: string|null}（null = 跟随全局）
 *
 * 【为什么要限制空会话】主线变了会让「它突然不记得」（topics 过滤变化）与
 * 「缓存前缀失效一次」（system prompt 片段变化）。后端只在会话还没有消息时放行
 * （已开始 → 409 session_started）；本组件把不可用的原因写在下拉里，不静默禁用。
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import { Check, ChevronDown, Layers, Loader2, RefreshCw, X } from 'lucide-react'
import { Button, RowButton } from '@/components/ui'
// 【2026-12-12 修正】这个端点返回**裸 JSON**（没有 X-Envelope 头），必须走 lib/agentLinesApi
// 的 fetchLines()（内部就是 apiClient.request）。原先用 getEnvelope（v2 信封解析）——
// 它对没有信封头的响应按契约**抛错** ⇒ 接口 200、下拉却显示「主线列表不可用」。
// 两条链路别混用：只有后端真发了 X-Envelope: v2 的端点才用 getEnvelope（见 api/envelope.ts 纪律）。
import { fetchLines } from '../../../lib/agentLinesApi'
import { sessionApi } from '../../../lib/sessionApi'

interface LineRow {
  id: string
  name?: string
  description?: string
  max_tools?: number
  context_window_tokens?: number
  topics?: string[]
}

export interface SessionLineMenuProps {
  /** 当前会话 id（空 = 不可切换） */
  sessionId?: string | null
  /** 会话绑定的主线；空 = 跟随全局 */
  line?: string | null
  /** 会话消息数（>0 ⇒ 后端会拒绝改线，这里先如实禁用） */
  messageCount?: number
  /** 切换成功回调（父层用它同步会话列表本地状态） */
  onChanged?: (line: string | null) => void
}

export function SessionLineMenu({ sessionId, line, messageCount = 0, onChanged }: SessionLineMenuProps) {
  const [open, setOpen] = useState(false)
  const [rows, setRows] = useState<LineRow[]>([])
  const [active, setActive] = useState('')
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const boxRef = useRef<HTMLDivElement>(null)

  const current = (line ?? '').trim()
  const locked = Number(messageCount) > 0
  const label = current || '跟随全局'

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const d = await fetchLines()
      if (d?.ok === false) {
        setError('主线列表查询失败')
        setRows([])
      } else {
        setRows(Array.isArray(d?.lines) ? d.lines : [])
        setActive(String(d?.active ?? ''))
      }
    } catch (e) {
      setError(`主线列表不可用：${e instanceof Error ? e.message : String(e)}`)
      setRows([])
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    if (open) void load()
  }, [open, load])

  useEffect(() => {
    if (!open) return
    const onDown = (e: MouseEvent) => {
      if (!boxRef.current?.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', onDown)
    return () => document.removeEventListener('mousedown', onDown)
  }, [open])

  const choose = async (next: string | null) => {
    if (!sessionId || saving || locked) return
    setSaving(true)
    setError('')
    try {
      await sessionApi.setLine(sessionId, next)
      onChanged?.(next)
      setOpen(false)
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e)
      setError(/409|已开始|session_started/.test(msg)
        ? '会话已开始，不能改主线；请新建会话后选择'
        : `切换失败：${msg}`)
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="relative" ref={boxRef}>
      <Button
        type="button"
        variant="default"
        size="toolbar"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        aria-label={`主线：${label}`}
        hint="本会话按哪条主线装配：prompt 片段 / 工具排序与上限 / 记忆主题 / 窗口默认；不是换身份"
      >
        <Layers size={12} />
        <span className="text-slate-400">主线：</span>
        <span className={current ? 'text-slate-200' : 'text-slate-500'}>{label}</span>
        <ChevronDown size={12} />
      </Button>
      {open && (
        <div className="absolute right-0 z-30 mt-1 w-80 rounded-lg border border-slate-700 bg-slate-900 p-2 shadow-xl">
          <div className="mb-1 flex items-center justify-between px-1">
            <span className="text-micro text-slate-400">
              全局激活主线 <span className="font-mono text-slate-300">{active || '—'}</span>
            </span>
            <Button type="button" size="xs" variant="ghost" onClick={() => void load()} hint="重新读取主线列表">
              {loading ? <Loader2 size={11} className="spin" /> : <RefreshCw size={11} />}
            </Button>
          </div>
          {locked && (
            <div className="mb-1 rounded border border-amber-700/50 bg-amber-900/20 px-2 py-1 text-micro text-amber-300">
              会话已开始，主线只读；要换线请新建会话
            </div>
          )}
          {error && (
            <div className="mb-1 flex items-start gap-1 rounded border border-red-800/60 bg-red-900/20 px-2 py-1 text-micro text-red-300">
              <X size={11} className="mt-0.5 shrink-0" />
              <span>{error}</span>
            </div>
          )}
          <div className="max-h-64 overflow-auto">
            <RowButton
              size="sm"
              selected={!current}
              disabled={locked || saving}
              onClick={() => void choose(null)}
              leading={!current ? <Check size={12} className="text-emerald-400" /> : <span className="w-3" />}
            >
              跟随全局
              <span className="ml-1 text-micro text-slate-500">（{active || '未激活'}）</span>
            </RowButton>
            {rows.map((row) => (
              <RowButton
                key={row.id}
                size="sm"
                selected={current === row.id}
                disabled={locked || saving}
                onClick={() => void choose(row.id)}
                leading={current === row.id ? <Check size={12} className="text-emerald-400" /> : <span className="w-3" />}
              >
                <span className="font-mono text-slate-200">{row.id}</span>
                <span className="ml-1 text-slate-400">{row.name || ''}</span>
                <span className="mt-0.5 block text-micro text-slate-500">
                  工具上限 {row.max_tools ?? '—'}
                  {row.context_window_tokens ? ` · 窗口 ${Math.round(row.context_window_tokens / 1024)}K` : ''}
                  {row.topics?.length ? ` · 记忆 ${row.topics.join('/')}` : ''}
                </span>
              </RowButton>
            ))}
            {!loading && !error && rows.length === 0 && (
              <div className="px-2 py-1 text-micro text-slate-500">没有可用的主线模板</div>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
