/**
 * LlmMonitorPanel —— 「LLM 通信监控」（提示词实验室主内容区 Tab 之一）
 * ------------------------------------------------------------------
 * 参照 legacy（http://localhost:5678/legacy → 📡 LLM 通信监控）实现：
 *   GET  /api/llm-monitor/stats             调用统计（总量/发送与接收 tokens/平均耗时/估算费用）
 *   GET  /api/llm-monitor/records           最近收发记录（支持 source 过滤 + 分页）
 *   POST /api/llm-monitor/clear             清空记录（含已落盘的会话快照）
 *   POST /api/llm-monitor/toggle            启用/暂停监控
 *
 * 三条硬要求（对应需求）：
 *   1. **折叠面板**：每次通信一行，点击展开查看完整收发内容
 *      （请求 = system prompt + messages + tools 定义；响应 = reasoning + 文本 + tool_calls + error）。
 *   2. **时间 + Token**：记录行显示时间戳（悬浮给完整日期时间），同时显示本次通信的
 *      Token 数量（▲发送 ▾接收）。【2026-10-13 需求更新】此前只显示 Token、刻意隐藏时间。
 *   3. **会话持久化**：服务关闭时后端把最后一条通信落盘（atexit），重开后本面板
 *      回填该条并标注「上次会话」——见 agent/llm_monitor.py::persist_session_last。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ChevronDown, ChevronRight, Copy, Loader2, Radio, RefreshCw, Search, Trash2 } from 'lucide-react'
import { Button, Input, SectionTitle, Select, Switch } from '@/components/ui'
import { hubGet, hubPost } from '../hub/components/ui'

import {
  LLM_MONITOR_CLEAR,
  LLM_MONITOR_STATS,
  LLM_MONITOR_TOGGLE,
} from '@/api/endpoints';

const AUTO_REFRESH_MS = 10_000
const PAGE_SIZE = 30
/** 深链定位后的高亮持续时长（够看清是哪一条，又不长期污染列表语义） */
const FOCUS_HIGHLIGHT_MS = 6_000

interface LlmStats {
  enabled?: boolean
  total?: number
  avg_duration_ms?: number
  total_request_tokens?: number
  total_response_tokens?: number
  total_tokens?: number
  estimated_cost_usd?: number
  /** 【2026-12-12】真实账单：DeepSeek 走官方人民币价目 ⇒ cost_currency=CNY、estimated_cost 为元 */
  estimated_cost?: number
  cost_cents?: number
  cost_currency?: string
  cost_by_currency?: Record<string, { cost_cents?: number; calls?: number }>
  buffer_usage?: string
  max_records?: number
  persisted?: { file?: string; persisted_at?: string; timestamp_full?: string; count?: number }
}

interface LlmMessage {
  role?: string
  content?: unknown
  tool_calls?: { function?: { name?: string; arguments?: string } }[]
}

interface LlmRecord {
  id: string
  /** 本次调用所属会话（QuickNote 126：每条记录要能看到 Session ID） */
  session_id?: string
  /** 本次调用的用户提问（后端请求入口记录；旧记录可能没有 ⇒ 前端退回最后一条 user 消息） */
  question?: string
  timestamp?: number
  timestamp_str?: string
  timestamp_full?: string
  provider?: string
  model?: string
  source?: string
  duration_ms?: number
  request_tokens?: number
  response_tokens?: number
  /** 模型 API 上报的 usage 真值（有则优先显示，与统计卡/费用同源；QuickNote 127） */
  usage_available?: boolean
  usage_prompt_tokens?: number
  usage_completion_tokens?: number
  reasoning_tokens?: number
  total_tokens?: number
  system_prompt?: string
  messages?: LlmMessage[]
  tools?: { function?: { name?: string }; name?: string }[]
  response_text?: string
  tool_calls?: { function?: { name?: string; arguments?: string } }[]
  reasoning?: string
  error?: string
  restored?: boolean
  [k: string]: unknown
}

const unwrap = <T,>(r: unknown, fallback: T): T => {
  const rr = r as { data?: T }
  return rr?.data ?? (r as unknown as T) ?? fallback
}

/** 数字千分位缩写（1.2k / 3.4M） */
function formatNum(n: unknown): string {
  const v = Number(n) || 0
  if (v >= 1_000_000) return `${(v / 1_000_000).toFixed(1)}M`
  if (v >= 1_000) return `${(v / 1_000).toFixed(1)}k`
  return String(v)
}

/** 中段截断：保留首尾（长文本可读且不撑爆页面） */
function truncateMid(text: string, maxLen: number): string {
  const t = text ?? ''
  if (t.length <= maxLen) return t
  const half = Math.floor(maxLen / 2)
  return `${t.slice(0, half)}\n\n... [中间省略 ${t.length - maxLen} 字符] ...\n\n${t.slice(-half)}`
}

/** 可展开/收起的长文本块（QuickNote #146：messages / reasoning / response / tool 参数也要能展开全文，
 *  不能只有 system 有「展开全文」其它字段仍留着「中间省略」）。省略只是显示截断，不改变原始内容。 */
function ExpandablePre({
  text,
  maxLen,
  roleLabel,
  preClassName = 'lm-content',
}: {
  text: string
  maxLen: number
  roleLabel: string
  preClassName?: string
}) {
  const [open, setOpen] = useState(false)
  const full = text ?? ''
  const long = full.length > maxLen
  return (
    <>
      {long && (
        <div className="mb-1">
          <Button
            type="button"
            variant="default" size="sm"
            onClick={() => setOpen((v) => !v)}
            hint={open ? `收起 ${roleLabel} 全文；只读` : `展开查看 ${roleLabel} 全文；只读`}
          >
            {open ? `收起 ${roleLabel}` : `展开全文（共 ${full.length} 字符）`}
          </Button>
        </div>
      )}
      <pre className={preClassName}>{open ? full : truncateMid(full, maxLen)}</pre>
    </>
  )
}

function contentToText(content: unknown): string {
  if (typeof content === 'string') return content
  if (content == null) return ''
  try {
    return JSON.stringify(content)
  } catch {
    return String(content)
  }
}

/** Token 读数：模型上报了 usage 就用真值（与统计卡/费用同源），否则退回本地估算 */
function tokenView(r: LlmRecord): { sent: number; recv: number; truth: boolean } {
  const truth = Boolean(r.usage_available)
  const sent = Number((truth ? r.usage_prompt_tokens : r.request_tokens) ?? 0) || 0
  const recv = Number((truth ? r.usage_completion_tokens : r.response_tokens) ?? 0) || 0
  return { sent, recv, truth }
}

/** 每条记录的提问：优先用后端记录的 question；旧记录退回最后一条 user 消息的末段。
 *  【为什么取末段】工作台会把易变上下文（检索/技能/协作块）拼在最后一条用户消息前面
 *  （plugins/chat.py：_volatile_ctx + "\n\n" + 提问）⇒ 整段取会显示成那堆块。 */
function firstQuestion(r: LlmRecord): string {
  const q = String(r.question ?? '').trim()
  if (q) return q
  const msgs = r.messages ?? []
  for (let i = msgs.length - 1; i >= 0; i -= 1) {
    if (String(msgs[i]?.role ?? '') !== 'user') continue
    const text = contentToText(msgs[i]?.content).trim()
    if (!text) continue
    const parts = text.split(/\n{2,}/)
    return (parts[parts.length - 1] || text).trim()
  }
  return ''
}

/** 复制纯文本到剪贴板（含非 https 环境的降级路径） */
function copyText(text: string, done: (msg: string) => void) {
  const fallback = () => {
    try {
      const ta = document.createElement('textarea')
      ta.value = text
      document.body.appendChild(ta)
      ta.select()
      document.execCommand('copy')
      document.body.removeChild(ta)
      done('已复制到剪贴板')
    } catch {
      done('复制失败：浏览器未授权剪贴板')
    }
  }
  if (navigator.clipboard?.writeText) {
    navigator.clipboard.writeText(text).then(() => done('已复制到剪贴板')).catch(fallback)
  } else {
    fallback()
  }
}

const SOURCE_ICON: Record<string, string> = { summarize: '📝', tool_calling: '🔧', chat: '💬' }

export interface LlmMonitorPanelProps {
  /** 深链定位：来自「本轮装配 · 查看完整请求」的会话 id（空 = 不按会话过滤） */
  focusSession?: string
}

export default function LlmMonitorPanel({ focusSession = '' }: LlmMonitorPanelProps) {
  const [stats, setStats] = useState<LlmStats | null>(null)
  const [records, setRecords] = useState<LlmRecord[]>([])
  const [total, setTotal] = useState(0)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [msg, setMsg] = useState('')
  const [source, setSource] = useState('')
  const [search, setSearch] = useState('')
  const [expanded, setExpanded] = useState<Record<string, boolean>>({})
  /** 展开完整 system prompt（默认中段截断显示；QuickNote：省略只是显示，不改变发送内容） */
  const [fullSystem, setFullSystem] = useState<Record<string, boolean>>({})
  const searchTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  // 【2026-12-02 深链】按会话过滤 + 定位（展开并短暂高亮）该会话最近一次调用。
  // 只影响本面板的读面：不过滤时行为与之前完全一致（全部会话）。
  const [sessionFilter, setSessionFilter] = useState(focusSession)
  const [highlightId, setHighlightId] = useState('')
  const highlightTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  /** 已经定位过的 `会话:记录` —— 10s 自动刷新时不重复滚动/闪烁 */
  const focusedKeyRef = useRef('')

  const load = useCallback(async (opts?: { append?: boolean; source?: string }) => {
    const src = opts?.source ?? source
    setError('')
    try {
      const offset = opts?.append ? records.length : 0
      const sid = sessionFilter.trim()
      const sidQuery = sid ? `&session_id=${encodeURIComponent(sid)}` : ''
      const [s, rec] = await Promise.allSettled([
        hubGet<LlmStats | { data?: LlmStats }>(
          sid ? `${LLM_MONITOR_STATS}?session_id=${encodeURIComponent(sid)}` : LLM_MONITOR_STATS,
        ),
        hubGet<{ records?: LlmRecord[]; total?: number; data?: LlmRecord[] }>(
          `/api/llm-monitor/records?limit=${PAGE_SIZE}&offset=${offset}${src ? `&source=${encodeURIComponent(src)}` : ''}${sidQuery}`,
        ),
      ])
      if (s.status === 'fulfilled') setStats(unwrap<LlmStats>(s.value, {} as LlmStats))
      if (rec.status === 'fulfilled') {
        const d = rec.value as { records?: LlmRecord[]; total?: number; data?: LlmRecord[] }
        const list = Array.isArray(d.records) ? d.records : Array.isArray(d.data) ? d.data : []
        setRecords((prev) => (opts?.append ? [...prev, ...list] : list))
        setTotal(Number(d.total ?? list.length))
      }
      const fail = s.status === 'rejected' ? s.reason : rec.status === 'rejected' ? rec.reason : null
      if (fail) setError('LLM 通信数据加载失败：' + String(fail))
    } catch (e) {
      setError(`LLM 通信数据加载失败：${e instanceof Error ? e.message : String(e)}`)
    } finally {
      setLoading(false)
    }
  }, [records.length, source, sessionFilter])

  useEffect(() => {
    void load()
    const timer = setInterval(() => void load(), AUTO_REFRESH_MS)
    return () => clearInterval(timer)
    // 仅依赖 source / sessionFilter / 首次：load 内部读取 records.length（分页偏移），
    // 放进依赖会导致每页都重建定时器（自动刷新失效）。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [source, sessionFilter])

  // 深链会话变化（同一页面再点一次链接）：换过滤条件并清掉上一轮的定位记忆
  useEffect(() => {
    setSessionFilter(focusSession)
    setHighlightId('')
    setExpanded({})
    focusedKeyRef.current = ''
  }, [focusSession])

  /** 定位：该会话最近一次调用（列表倒序 ⇒ 第一条命中即最近），展开 + 高亮 + 滚到可见 */
  useEffect(() => {
    const sid = sessionFilter.trim()
    if (!sid || loading) return
    const hit = records.find((r) => String(r.session_id ?? '') === sid)
    const key = sid + ':' + (hit?.id ?? '')
    if (focusedKeyRef.current === key) return   // 10s 自动刷新：同一条不重复滚动/闪烁
    focusedKeyRef.current = key
    if (!hit) {
      setHighlightId('')
      return
    }
    setExpanded((prev) => ({ ...prev, [hit.id]: true }))
    setHighlightId(hit.id)
    if (highlightTimer.current) clearTimeout(highlightTimer.current)
    highlightTimer.current = setTimeout(() => setHighlightId(''), FOCUS_HIGHLIGHT_MS)
    // 等一帧让列表先渲染（jsdom 没有 scrollIntoView ⇒ 静默跳过，不影响用例）
    const raf = typeof requestAnimationFrame === 'function' ? requestAnimationFrame : (fn: () => void) => setTimeout(fn, 0)
    raf(() => {
      const el = document.querySelector(`[data-lm-record="${hit.id}"]`) as HTMLElement | null
      if (el && typeof el.scrollIntoView === 'function') {
        el.scrollIntoView({ block: 'center', behavior: 'smooth' })
      }
    })
  }, [sessionFilter, records, loading])

  const clearSessionFilter = () => {
    setSessionFilter('')
    setHighlightId('')
    setExpanded({})
    focusedKeyRef.current = ''
  }

  useEffect(() => () => {
    if (searchTimer.current) clearTimeout(searchTimer.current)
    if (highlightTimer.current) clearTimeout(highlightTimer.current)
  }, [])

  const clear = async () => {
    setBusy(true)
    try {
      await hubPost(LLM_MONITOR_CLEAR)
      setMsg('LLM 通信记录已清空（含已落盘的会话快照）')
      setExpanded({})
      await load()
    } catch (e) {
      setError(`清空失败：${e instanceof Error ? e.message : String(e)}`)
    } finally {
      setBusy(false)
    }
  }

  const toggleEnabled = async (enabled: boolean) => {
    try {
      await hubPost(LLM_MONITOR_TOGGLE, { enabled })
      setStats((prev) => ({ ...(prev ?? {}), enabled }))
      setMsg(enabled ? '监控已启用' : '监控已暂停')
    } catch (e) {
      setError(`切换监控状态失败：${e instanceof Error ? e.message : String(e)}`)
    }
  }

  const onSearch = (v: string) => {
    setSearch(v)
    if (searchTimer.current) clearTimeout(searchTimer.current)
    searchTimer.current = setTimeout(() => setSearch(v), 250)
  }

  /** 命中搜索词：请求/响应正文或模型/来源任一匹配即保留 */
  const visible = useMemo(() => {
    const q = search.trim().toLowerCase()
    if (!q) return records
    const hit = (r: LlmRecord) => {
      const parts = [
        r.model, r.provider, r.source, r.question, r.session_id, r.response_text, r.reasoning, r.error, r.system_prompt,
        ...(r.messages ?? []).map((m) => contentToText(m.content)),
        ...(r.messages ?? []).flatMap((m) => (m.tool_calls ?? []).map((t) => t.function?.name)),
        ...(r.tools ?? []).map((t) => t.function?.name ?? t.name),
      ]
      return parts.some((p) => String(p ?? '').toLowerCase().includes(q))
    }
    return records.filter(hit)
  }, [records, search])

  const restoredCount = records.filter((r) => r.restored).length

  return (
    <section className="pl-category pl-llm-monitor">
      <div className="pl-monitor-head">
        <SectionTitle
          level={2}
          className="flex-1"
          actions={
            <span className="pl-category-count">
              {loading ? '加载中…' : `${total} 条记录 · ${formatNum(stats?.total_tokens ?? 0)} tokens`}
            </span>
          }
        >
          LLM 通信监控
        </SectionTitle>
        {/* 【2026-11-16】监控开关统一成 ui/Switch：开=亮、关=灰，开关本身就是状态
            （原来旁边还有「● 监控中 / ○ 已暂停」文字 = 另一列状态）。 */}
        <Switch
          checked={stats?.enabled !== false}
          onCheckedChange={(next) => void toggleEnabled(next)}
          size="sm"
          label="LLM 通信监控：记录每次调用的收发内容"
        />
      </div>
      <p className="pl-category-desc">
        查看每次 LLM 调用的完整收发内容：请求 = 发给 LLM 的全部消息 + 工具定义，响应 = LLM 返回文本 + 工具调用。
        记录行显示<b>时间</b>与<b>本次通信的 Token 数量</b>（▲发送 ▾接收，时间悬浮可见完整日期），点击行即可<b>展开</b>当次详细通信信息。
        <br />
        记录里的 <b>system</b> 是后端<b>实际发送的完整 system prompt</b> = 身份提示词各节 + 主线片段 + 已启用技能的提示词片段（如情感表达、语音交互等）；
        比「身份提示词」Tab 的配置节多出的是技能/主线注入内容，不是配置不一致（展开任一条记录，system 上方也有同样注明）。
        每条记录还显示 <b>Session ID</b> 与<b>提问</b>，行头时间含日期；Token 数优先取模型 API 上报的 <b>usage 真值</b>（未上报时退回本地估算，悬浮可见口径）。
        流式响应的正文 / 推理 / 工具调用自 2026-12-24 起按增量累计进记录；更早的流式记录只有 usage、正文显示「无响应内容」，属历史记录限制。
        <br />
        这里只记录<b>云枢工作台</b>发起的 LLM 调用（chat / tool_calling / summarize）；DSH 会话与零 token 定时作业不经过这里，不会出现在此。
        不按会话过滤时，统计与列表合并<b>最近 20 个会话</b>的落盘记录（data/sessions/*/llm_monitor.jsonl 与 llm_usage.jsonl），重启或换会话后仍能看到最近的调用。
        {stats?.persisted?.persisted_at && (
          <> 服务关闭时会自动保存<b>会话最后一条通信</b>（快照 {stats.persisted.persisted_at}）。</>
        )}
      </p>

      {error && <p className="pl-error">{error}</p>}
      {msg && <p className="pl-id-msg">{msg}</p>}
      {sessionFilter && (
        <p className="pl-id-hint lm-focus-hint" data-testid="lm-session-filter">
          已按会话 <b>{sessionFilter}</b> 过滤：{loading ? '加载中…' : `${total} 条`}
          {highlightId ? ' · 已定位到最近一次调用（已展开并高亮）' : ''}
          {' '}
          <Button type="button" variant="default" size="sm" onClick={clearSessionFilter}>
            查看全部会话
          </Button>
        </p>
      )}

      {/* 统计条（对齐 legacy：总调用 / 发送 tokens / 接收 tokens / 平均耗时 / 估算费用） */}
      <div className="pl-monitor-stats">
        <div className="lm-stat-box"><b>{stats?.total ?? 0}</b><span>总调用</span></div>
        <div className="lm-stat-box"><b className="ok">{formatNum(stats?.total_request_tokens ?? 0)}</b><span>发送 Tokens</span></div>
        <div className="lm-stat-box"><b className="warn">{formatNum(stats?.total_response_tokens ?? 0)}</b><span>接收 Tokens</span></div>
        <div className="lm-stat-box"><b>{stats?.avg_duration_ms ?? 0}</b><span>平均耗时(ms)</span></div>
        <div className="lm-stat-box">
          <b>{(stats?.cost_currency === 'CNY' ? '¥' : '$') + (stats?.estimated_cost ?? stats?.estimated_cost_usd ?? 0).toFixed(6)}</b>
          <span>估算费用（{stats?.cost_currency || 'USD'}）</span>
        </div>
      </div>

      <div className="pl-monitor-toolbar">
        <Button type="button" variant="default" size="sm" onClick={() => load()} hint="立即刷新">
          <RefreshCw size={12} /> 刷新
        </Button>
        <Button type="button" variant="default" size="sm" onClick={() => clear()} disabled={busy} title="清空全部记录（含已落盘的会话快照）">
          {busy ? <Loader2 size={12} className="spin" /> : <Trash2 size={12} />} 清空
        </Button>
        <Select value={source} onChange={(v) => { setSource(v); setExpanded({}) }} title="按来源筛选" size="sm" placeholder="全部来源" placeholderOptionDisabled={false} options={[{ label: 'chat（对话）', value: 'chat' }, { label: 'summarize（摘要）', value: 'summarize' }, { label: 'tool_calling（工具调用）', value: 'tool_calling' }]} />
        <Input
          size="xs"
          className="w-[190px]"
          placeholder="搜索消息内容…"
          aria-label="搜索消息内容"
          value={search}
          onChange={(e) => onSearch(e.target.value)}
          leading={<Search size={12} />}
        />
        {restoredCount > 0 && (
          <span className="pl-id-hint" title="由上一会话关闭时的快照回填">
            含 {restoredCount} 条上次会话遗留记录
          </span>
        )}
        <span className="pl-id-hint" style={{ marginLeft: 'auto' }}>
          内存最多 {stats?.max_records ?? 200} 条（{stats?.buffer_usage ?? '-'}）· 每页 {PAGE_SIZE} 条 ·
          无过滤时合并最近 20 个会话落盘 · 重启回填最近 {stats?.persisted?.count ?? '-'} 条 · 每 10s 自动刷新
        </span>
      </div>

      {/* 记录列表：折叠面板 */}
      {visible.length === 0 ? (
        <div className="pl-monitor-empty">
          {loading ? '加载中…' : records.length === 0
            ? (sessionFilter
              // 【2026-12-27 Owner #151】说明保留口径：每会话最近 20 条完整内容会落盘回查，
              // 更早的调用仅保留用量统计（上下文监视器仍能看到）
              ? `该会话（${sessionFilter}）还没有 LLM 调用记录（每会话最近 20 条完整请求会保存，更早的调用仅保留用量统计）`
              : '暂无 LLM 通信记录（发起一次对话后出现）')
            : '没有匹配的记录'}
        </div>
      ) : (
        <div className="lm-records">
          {visible.map((r) => {
            const open = Boolean(expanded[r.id])
            const isError = Boolean(r.error)
            const tcCount = r.tool_calls?.length ?? 0
            const hasReasoning = Boolean(r.reasoning)
            const t = tokenView(r)
            const q = firstQuestion(r)
            const sp = String(r.system_prompt ?? '')
            const spOpen = Boolean(fullSystem[r.id])
            const spShown = spOpen ? sp : truncateMid(sp, 1200)
            return (
              <div
                key={r.id}
                data-lm-record={r.id}
                className={`lm-record ${isError ? 'error' : ''}${highlightId === r.id ? ' focus' : ''}`}
              >
                {/* QuickNote 126：每条记录都要能认出是哪个会话、问了什么 */}
                <div className="lm-record-meta">
                  <span className="lm-session" title={String(r.session_id ?? '') || '未记录会话 ID'}>
                    Session ID：{String(r.session_id ?? '') || '（无）'}
                  </span>
                  <span className="lm-question" title={q || '（没有用户消息）'}>
                    {q ? `提问：${q}` : '提问：（无用户消息）'}
                  </span>
                </div>
                <Button variant="plain" size="bare"
                  type="button"
                  className="lm-record-head"
                  aria-expanded={open}
                  onClick={() => setExpanded((prev) => ({ ...prev, [r.id]: !open }))}
                  hint={open ? '收起这条 LLM 调用记录' : '展开查看这条 LLM 调用记录；只读'}
                >
                  {open ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
                  <span className="lm-ico">{SOURCE_ICON[String(r.source ?? 'chat')] ?? '💬'}</span>
                  <span className="lm-model">{r.model || r.provider || '?'}</span>
                  <span className={`lm-badge ${String(r.source ?? 'chat')}`}>{r.source || 'chat'}</span>
                  {/* 需求（2026-10-13）：每条记录标上时间；2026-12-24 QuickNote 126：行头直接显示日期 */}
                  <span
                    className="lm-time"
                    title={r.timestamp_full || r.timestamp_str || ''}
                    data-testid={`lm-time-${r.id}`}
                  >
                    {r.timestamp_full || r.timestamp_str || '—'}
                  </span>
                  <span
                    className="lm-tokens"
                    title={`本次通信 Token：发送 ${t.sent} / 接收 ${t.recv}${t.truth ? '（模型 API usage 真值）' : ''}`}
                  >
                    ▲{formatNum(t.sent)} ▾{formatNum(t.recv)}
                    <em>tok</em>
                  </span>
                  {tcCount > 0 && <span className="lm-flag" title={`${tcCount} 个工具调用`}>🛠{tcCount}</span>}
                  {hasReasoning && <span className="lm-flag" title="含推理过程（reasoning）">💭</span>}
                  {isError && <span className="lm-flag err" title={String(r.error)}>❌</span>}
                  {r.restored && <span className="lm-flag restored" title="由上一会话关闭时的快照回填">上次会话</span>}
                  <span className="lm-duration">{r.duration_ms != null ? `${Number(r.duration_ms).toFixed(0)}ms` : ''}</span>
                </Button>

                {open && (
                  <div className="lm-record-detail">
                    {/* 请求看板 */}
                    <div className="lm-panel">
                      <div className="lm-panel-head">
                        <span>📤 发送到 LLM（{formatNum(t.sent)} tokens{t.truth ? ' · API usage' : ''}）</span>
                        <Button
                          type="button"
                          variant="default" size="sm"
                          onClick={() => copyText(buildRequestText(r), setMsg)}
                        >
                          <Copy size={11} /> 复制
                        </Button>
                      </div>
                      <div className="lm-panel-body">
                        {r.system_prompt && (
                          <div className="lm-msg system">
                            <span className="lm-role">system</span>
                            {/* 2026-12-24 Owner QuickNote 90ac96ff：监控里是后端实际发送的完整 system prompt
                                （身份提示词各节 + 主线 prompt_note + 已启用技能的提示词片段，如情感表达/语音交互等），
                                比「身份提示词」Tab 的配置节多；这里就地说明来源，避免被当成配置漏配/不一致。 */}
                            <div className="mb-1 text-micro text-slate-500">
                              实际发送的完整 system prompt = 身份提示词各节 + 主线片段 + 已启用技能的提示词片段（如情感表达、语音交互等）；比「身份提示词」Tab 多出的是技能/主线注入内容。
                              {spOpen ? (
                                <>已展开完整原文（共 {sp.length} 字符）；点下面「收起 system」可折回首尾各 600 字。</>
                              ) : sp.length > 1200 ? (
                                <>下方默认只显示首尾各 600 字（共 {sp.length} 字符，当前省略 {sp.length - 1200} 字符）；<b>省略仅为显示截断，不改变实际发送内容</b>，点下面「展开全文」看完整原文。</>
                              ) : (
                                <>下方显示完整原文（共 {sp.length} 字符，未省略）；无需展开。</>
                              )}
                            </div>
                            {/* 【2026-12-24 Owner 追问「展开全文在哪」】按钮原先在 1200 字预览**下面**：
                                预览本身约 60 行，按钮被挤到折叠面板视口外 ⇒ 看不到。挪到说明文字与预览**之间**，
                                展开记录后一眼可见；不再在底部放重复按钮。 */}
                            {sp.length > 1200 && (
                              <div className="mb-1">
                                <Button
                                  type="button"
                                  variant="default" size="sm"
                                  onClick={() => setFullSystem((prev) => ({ ...prev, [r.id]: !spOpen }))}
                                  hint={spOpen ? '收起 system 全文' : '展开查看 system 全文；只读'}
                                >
                                  {spOpen ? '收起 system' : `展开全文（共 ${sp.length} 字符）`}
                                </Button>
                              </div>
                            )}
                            <pre className="lm-content">{spShown}</pre>
                          </div>
                        )}
                        {(r.messages ?? []).map((m, i) => (
                          <div key={`${r.id}-m-${i}`} className={`lm-msg ${String(m.role ?? 'unknown')}`}>
                            <span className="lm-role">{String(m.role ?? 'unknown')}</span>
                            <ExpandablePre
                              text={contentToText(m.content)}
                              maxLen={1000}
                              roleLabel={String(m.role ?? 'unknown')}
                            />
                            {(m.tool_calls ?? []).map((tc, j) => (
                              <div key={`${r.id}-m-${i}-tc-${j}`} className="lm-toolcall">
                                <div>🛠 {tc.function?.name || '?'}</div>
                                <ExpandablePre
                                  text={String(tc.function?.arguments ?? '')}
                                  maxLen={300}
                                  roleLabel={`${tc.function?.name || 'tool_call'} 参数`}
                                  preClassName="lm-content mono"
                                />
                              </div>
                            ))}
                          </div>
                        ))}
                        {(r.tools ?? []).length > 0 && (
                          <div className="lm-msg system">
                            <span className="lm-role">tools(定义)</span>
                            <pre className="lm-content tools">
                              {(r.tools ?? []).length} 个工具定义：{(r.tools ?? [])
                                .map((t) => t.function?.name ?? t.name ?? '?')
                                .join(', ')}
                            </pre>
                          </div>
                        )}
                        {!r.system_prompt && (r.messages ?? []).length === 0 && (r.tools ?? []).length === 0 && (
                          <div className="lm-empty">（无请求内容）</div>
                        )}
                      </div>
                    </div>

                    {/* 响应看板 */}
                    <div className="lm-panel">
                      <div className="lm-panel-head">
                        <span>📥 LLM 返回（{formatNum(t.recv)} tokens{t.truth ? ' · API usage' : ''}）</span>
                        <Button
                          type="button"
                          variant="default" size="sm"
                          onClick={() => copyText(buildResponseText(r), setMsg)}
                        >
                          <Copy size={11} /> 复制
                        </Button>
                      </div>
                      <div className="lm-panel-body">
                        {r.reasoning && (
                          <div className="lm-msg reasoning">
                            <span className="lm-role">💭 reasoning</span>
                            <ExpandablePre text={String(r.reasoning)} maxLen={4000} roleLabel="reasoning" />
                          </div>
                        )}
                        {r.response_text && (
                          <div className="lm-msg assistant">
                            <span className="lm-role">assistant</span>
                            <ExpandablePre text={String(r.response_text)} maxLen={6000} roleLabel="assistant" />
                          </div>
                        )}
                        {(r.tool_calls ?? []).map((tc, i) => (
                          <div key={`${r.id}-tc-${i}`} className="lm-msg toolcall">
                            <span className="lm-role">🛠 {tc.function?.name || 'tool_call'}</span>
                            <ExpandablePre
                              text={String(tc.function?.arguments ?? '{}')}
                              maxLen={2000}
                              roleLabel={`${tc.function?.name || 'tool_call'} 参数`}
                              preClassName="lm-content mono"
                            />
                          </div>
                        ))}
                        {r.error && (
                          <div className="lm-msg error">
                            <span className="lm-role">❌ error</span>
                            <pre className="lm-content">{String(r.error)}</pre>
                          </div>
                        )}
                        {!r.reasoning && !r.response_text && (r.tool_calls ?? []).length === 0 && !r.error && (
                          <div className="lm-empty">
                            {t.truth && t.recv > 0
                              ? '（无响应内容：该记录产生于 2026-12-24 流式正文采集修复之前，只有 usage 真值；新记录会带正文/推理/工具调用）'
                              : '（无响应内容）'}
                          </div>
                        )}
                      </div>
                    </div>
                  </div>
                )}
              </div>
            )
          })}
        </div>
      )}

      {records.length < total && (
        <div className="pl-monitor-more">
          <Button type="button" variant="default" size="sm" onClick={() => load({ append: true })} disabled={loading} hint="加载更早的 LLM 调用记录；不会删除已有记录">
            <Radio size={12} /> 加载更多（已显示 {records.length}/{total}）
          </Button>
        </div>
      )}
    </section>
  )
}

/** 请求看板的纯文本导出（供「复制」按钮使用） */
function buildRequestText(r: LlmRecord): string {
  const parts: string[] = []
  if (r.system_prompt) parts.push(`[system]\n${r.system_prompt}`)
  for (const m of r.messages ?? []) {
    parts.push(`[${m.role ?? 'unknown'}]\n${contentToText(m.content)}`)
    for (const tc of m.tool_calls ?? []) {
      parts.push(`[tool_call] ${tc.function?.name ?? '?'}(${tc.function?.arguments ?? ''})`)
    }
  }
  if ((r.tools ?? []).length) {
    parts.push(`[tools] ${(r.tools ?? []).map((t) => t.function?.name ?? t.name ?? '?').join(', ')}`)
  }
  return parts.join('\n\n')
}

/** 响应看板的纯文本导出（供「复制」按钮使用） */
function buildResponseText(r: LlmRecord): string {
  const parts: string[] = []
  if (r.reasoning) parts.push(`[reasoning]\n${r.reasoning}`)
  if (r.response_text) parts.push(`[assistant]\n${r.response_text}`)
  for (const tc of r.tool_calls ?? []) {
    parts.push(`[tool_call] ${tc.function?.name ?? '?'}(${tc.function?.arguments ?? ''})`)
  }
  if (r.error) parts.push(`[error]\n${r.error}`)
  return parts.join('\n\n')
}
