/**
 * 上下文管理器 —— 工作台版（从 legacy ContextMonitor 移植，适配深色科技风）
 * ------------------------------------------------
 * 功能：只读展示上下文 token 水位/压缩次数；滑块调节
 *       token_limit / send / recv（松手防抖保存）；「压缩」卡片（手动压缩 + 复用前缀 +
 *       最近压缩，2026-12-10 合并）；机制说明。
 * 注：输入框"滑杆遮挡"问题为 textarea 滚动条所致，已通过按钮外置+增高上限修复，
 *     与本组件无关（滑块保留）。
 * 数据源：/api/context/status、/api/context/config、/api/context/compress，
 *         以及 /api/llm-monitor/stats（会话级读数：轮数 / 调用频数 / tok·s⁻¹ / 总 tokens / 缓存命中）
 * 注：config/compress 写操作受 FLASK_API_TOKEN 保护；401 先由全局 ApiTokenGate 弹层拦截并重试，取消后这里提示缺少或无效令牌。
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import { BookOpen, ChevronDown, Gauge, History, Info, RefreshCw, Minimize2, X } from 'lucide-react'
import { hubGet, Loading } from '../../../pages/hub/components/ui'
// 【P1-front 第七批】GET /api/context/status 已带 X-Envelope: v2，改用显式信封解析。
// 【P1-front 第九批】同页两个 POST（config/compress）也已迁移，一并改用 postEnvelope。
import { getEnvelope, postEnvelope } from '@/api/envelope'

import {
  AGENT_LINES,
  CONTEXT_COMPRESS,
  CONTEXT_CONFIG,
  CONTEXT_STATUS,
  CONTEXT_SUMMARY_VERSIONS,
  CONTEXT_SUMMARY_VERSIONS_RESTORE,
  LLM_MONITOR_STATS,
} from '@/api/endpoints';

import { hubHref } from '../../../workbench/hubNav';
import { useLayoutStore } from '../../../stores/useLayoutStore';
import { useDockStore } from '../../../stores/useDockStore';
import { PANEL } from '../../../lib/mosaic';
import { CompressPrefixSwitch } from './CompressPrefixSwitch';
import { CONTEXT_DESIGN_DOCS } from './contextDesignDocs';
import { Button, ModalBase, Notice, RowButton, Select, Slider } from '@/components/ui';

/** 在右坞「文档」查看器打开一篇仓库文档（DSH 方式） */
function openDocInDock(path: string) {
  // 右坞默认打开；若用户收起了它，先插回布局树（幂等）
  useLayoutStore.getState().showPanel(PANEL.CODE)
  useDockStore.getState().openDoc(path)
}

interface CtxStatus {
  /** 【2026-11-29】后端回显"这份读数属于哪个会话"（未传 ?session_id= 时是后端 current） */
  session_id?: string
  /** 分子 = 本会话最近 percentage_window_messages 条正文（与压缩触发同源） */
  current_tokens: number
  /** 会话「收+发」累计（仅供参考；与压缩触发不是同一个数） */
  session_total_tokens?: number
  percentage_semantics?: string
  percentage_note?: string
  percentage_window_messages?: number
  /** 未分会话历史池（冻结口径） */
  legacy_pool?: {
    available?: boolean
    policy?: string
    legacy_messages?: number
    messages_total?: number
    note?: string
  }
  /** 分母 = **编排窗口**（真正生效的那个）；后端取不到时是 null，界面必须如实显示 — */
  token_limit: number | null
  token_limit_source?: string
  configured_token_limit?: number
  configured_token_limit_note?: string
  percentage: number | null
  per_message_send_limit: number
  per_message_recv_limit: number
  /** 发送侧语义：warn_only = 超限**只告警不截断** */
  send_limit_semantics?: string
  compress_threshold: number
  compress_rounds: number
  compress_degraded?: boolean
  status_level: string
  status_reasons?: string[]
  send_tokens: number
  recv_tokens: number
  messages_count: number
  /** 轮数 = 用户发言条数（一次发言 = 一轮） */
  turns?: number
  /** 【2026-10-14 对齐 DSH】当前窗口（本会话基线之上）的压缩次数 */
  compress_rounds_window?: number
  /** 【2026-10-14】会话统计：模型用时 / 工具调用用时 / 首 token 平均（毫秒） */
  session_stats?: {
    turns?: number
    model_ms?: number
    tool_ms?: number
    ttft_ms?: number | null
    ttft_samples?: number
  }
  /** 【2026-10-14】最近一轮的上下文装配明细（系统提示词 / 工具定义 / 对话消息） */
  context_breakdown?: {
    window_tokens?: number | null
    system_tokens?: number
    tools_tokens?: number | null
    history_tokens?: number | null
    /** 【2026-11-29】本轮**真的下发**的工具条数（Schema 裁剪后；装配点实测） */
    tool_count?: number
    /** 【2026-11-29】历史预算丢掉的条数（_select_within_budget 的 dropped，真实截断） */
    dropped_messages?: number
    /** 【2026-11-29】技能装配层模式：full | l1（l1 时 canary 为灰名单条数） */
    skill_layer_mode?: string
    skill_layer_canary?: number
  }
  /** 【2026-11-29】本会话累计步骤数（assistant 消息 steps 之和）：卡片头「X 轮 X 步」用 */
  steps_total?: number
  /** 【2026-11-29】最近几次压缩的**结果**（进程内事件环，重启即清空；空表 = 无记录） */
  compactions_recent?: Array<{
    ts?: number
    ok?: boolean
    reason?: string
    version_before?: number | null
    version_after?: number | null
    messages?: number
    scope?: string
    used_prefix?: boolean | null
    trigger?: string
  }>
  /** 【2026-11-26 · E0-2④】实测口径：最近一轮**真实装配量**（系统提示+工具+历史）。
   *  无样本时是 null —— 面板显示 —，不折算成 0（本仓纪律）。 */
  metered?: {
    prompt_tokens?: number
    window_tokens?: number | null
    limit_tokens?: number | null
    percentage?: number | null
    source?: string
    sampled_at?: string
    overhead_tokens?: number | null
    history_tokens?: number | null
    samples?: number
    watermark_tokens?: number
    compactions?: number
  } | null
  metered_percentage?: number | null
  metered_note?: string
  /** 【2026-11-26】最近一次压缩是**按哪个口径**触发的（memory_window / tool_results / token_meter） */
  compression_trigger?: {
    source?: string
    prompt_tokens?: number
    limit_tokens?: number
    percentage?: number | null
    watermark_tokens?: number
    counted_tokens?: number
    tool_tokens?: number
    sampled_at?: string
  } | null
  /** 【2026-12-15 会话任务管理重构】窗口策略（减法阈值 + 多信号；mode=off/shadow/on） */
  context_policy?: {
    valid?: boolean
    window?: number
    mode?: string
    output_reserve?: number
    compress_budget?: number
    safety?: number
    l1?: number
    l2?: number
    l3?: number
    hard?: number
    turn_trigger?: number
    toolcall_trigger?: number
    task_boundary_min_ratio?: number
    task_boundary_min_tokens?: number
  } | null
  /** 【2026-12-22】L3 自动换会话开关（CP_CONTEXT_ROLLOVER，on/off）；缺省为 undefined（如实显示 —） */
  rollover_mode?: string
  /** 【2026-12-15】shadow 判定落盘汇总（全局；仅 shadow 模式有数据） */
  context_policy_shadow?: {
    total?: number
    would_trigger?: number
    sessions?: number
    by_action?: Record<string, number>
    by_reason?: Record<string, number>
    by_day?: Record<string, number>
    first_at?: string | null
    last_at?: string | null
    source?: string
  } | null
  /** 【2026-12-15】压缩事件落盘汇总（JSONL 持久；按所选会话筛选） */
  compaction_metrics?: {
    total?: number
    ok?: number
    failed?: number
    failed_by_reason?: Record<string, number>
    by_trigger?: Record<string, number>
    token_savings?: {
      samples?: number
      avg_saved_ratio?: number | null
      before_tokens_sum?: number
      summary_tokens_sum?: number
      saved_tokens_sum?: number
    }
    last_at?: string | null
  } | null
}

/** 会话级 LLM 读数（/api/llm-monitor/stats 的消费子集） */
interface LlmStats {
  /** 调用频数（LLM 调用次数，含工具循环/摘要） */
  total?: number
  total_tokens?: number
  total_response_tokens?: number
  /** 生成吞吐（输出 token / 总耗时） */
  tok_per_s?: number
  cache_hit_tokens?: number
  cache_miss_tokens?: number
  /** 前缀缓存命中率；API 未上报缓存字段时为 null */
  cache_hit_ratio?: number | null
  cache_reported_calls?: number
  /** 本会话累计费用（主币种）—— 仅作悬浮说明里的对照，不直接上状态条 */
  cost_cents?: number
  cost_currency?: string
  cost_basis?: string
  /**
   * 本窗口费用（2026-12-13）：窗口 = 自上次成功压缩以来；没有压缩记录时退回本会话。
   * 后端在 /api/llm-monitor/stats 里一并算好（同一套价目与算法，前端不重算）。
   */
  window?: {
    since_ts?: number
    since_at?: string
    /** 'compaction' = 自上次压缩；'session' = 进程内没有压缩记录，退回本会话 */
    reason?: string
    calls?: number
    cost_cents?: number
    cost_currency?: string
    cost_basis?: string
    cost_by_currency?: Record<string, { cost_cents?: number; calls?: number }>
  }
}

/** POST /api/context/compress 的响应体（【2026-10-14】不再有 freed_tokens：压缩不删消息，
 *  释放量不可核实 ⇒ 后端改报摘要版本与并入消息数） */
interface CompressResp {
  ok?: boolean
  summary_version?: number
  version_before?: number
  messages_compressed?: number
  /** 【2026-11-09】这次压缩用的路径：true = 复用了本轮对话前缀（命中价）；false = 独立前缀（全价） */
  used_prefix?: boolean
  prefix_messages?: number
  error?: string
}

/** GET /api/context/summary-versions 的消费子集（2026-11-29 摘要版本历史） */
interface SummaryVersionRow {
  version: number
  /** 落盘时间（epoch 秒，与「最近压缩」同一套相对时间显示） */
  ts?: number
  chars?: number
  /** 与上一版相比的字数增量；最早一版为 null */
  delta_chars?: number | null
  messages?: number | null
  /** compression = 压缩写入；manual_edit = 手工编辑 */
  trigger?: string
  source?: string
  used_prefix?: boolean | null
  preview?: string
}

interface SummaryVersionDetail {
  version: number
  ts?: number
  chars?: number
  messages?: number | null
  trigger?: string
  source?: string
  used_prefix?: boolean | null
  text?: string
  truncated?: boolean
}

/** 两个留存版本的行级差异（2026-11-30 完整版·diff；后端纯本地计算，不调 LLM） */
interface SummaryDiffLine {
  kind: 'ctx' | 'add' | 'del' | 'gap'
  text: string
  a?: number | null
  b?: number | null
}

interface SummaryDiff {
  available: boolean
  added?: number
  removed?: number
  truncated?: boolean
  lines?: SummaryDiffLine[]
  from?: { version?: number; chars?: number; ts?: number } | null
  to?: { version?: number; chars?: number; ts?: number } | null
  missing?: Array<{ side: string; version: number }>
}

interface SummaryVersions {
  session_id?: string
  /** session = 按会话分家；global = 全仓一份摘要 */
  summary_scope?: string
  summary_token?: string
  current_version?: number
  stored?: number
  max_versions?: number
  versions?: SummaryVersionRow[]
  version_detail?: SummaryVersionDetail | null
  diff?: SummaryDiff | null
  note?: string
}

/** 摘要字数趋势（旧→新）的归一化坐标；只有一个版本时给水平中点 */
function sparkPoints(rows: SummaryVersionRow[]): Array<{ x: number; y: number; version: number }> {
  const asc = [...rows].sort((a, b) => a.version - b.version)
  if (asc.length === 0) return []
  const values = asc.map((r) => Math.max(1, r.chars ?? 0))
  const max = Math.max(...values)
  const min = Math.min(...values)
  const span = Math.max(1, max - min)
  return asc.map((r, i) => ({
    x: asc.length === 1 ? 50 : (i / (asc.length - 1)) * 100,
    y: 26 - ((Math.max(1, r.chars ?? 0) - min) / span) * 22,
    version: r.version,
  }))
}

/** /api/agent-lines 的消费子集（各分身的默认窗口） */
interface LineListPayload {
  active?: string | null
  lines?: Array<{ id?: string; name?: string; context_window_tokens?: number }>
}

const STORAGE_KEY = 'yunshu_ctx_monitor'

/** 压缩失败原因的中文（键与后端 agent/context/compaction_log.REASONS 对齐；未知回落原文） */
const COMPACT_REASON: Record<string, string> = {
  no_messages: '没有可压缩的消息',
  empty_summary: '摘要为空，已拒绝落盘',
  merge_empty: '与旧摘要合并为空，已保留旧摘要',
  error: '执行异常',
}

/** 【2026-12-15 会话任务管理重构】窗口策略模式的中文说明（页面上不直接甩英文键） */
const POLICY_MODE_LABEL: Record<string, string> = {
  off: 'off（旧行为：80% 阈值）',
  shadow: 'shadow（只记录判定，不改行为）',
  on: 'on（按减法阈值触发压缩）',
}

/** shadow 判定动作 label（与后端 window_policy.decide 的 action 对齐） */
const SHADOW_ACTION_LABEL: Record<string, string> = {
  none: 'none',
  l1_light: 'L1 轻压缩',
  l2_heavy: 'L2 重压缩',
  l3_rollover: 'L3 换会话',
  hard_backstop: 'hard 兜底',
  defer: 'defer 推迟',
}

/** 金额（2026-12-13）：后端给"分"与币种，这里只做展示换算，不做第二套价格。
 *  小钱要看得见（¥0.0004），所以 < 1 元保留 4 位，否则 2 位。 */
const MONEY_SYMBOL: Record<string, string> = { CNY: '¥', USD: '$' }

function fmtMoney(cents?: number | null, currency?: string): string {
  if (cents == null || !Number.isFinite(Number(cents))) return '—'
  const value = Number(cents) / 100
  const cur = String(currency || '')
  const symbol = MONEY_SYMBOL[cur] ?? (cur ? cur + ' ' : '')
  return symbol + value.toFixed(value < 1 ? 4 : 2)
}

/** 千位缩写（DSH 的 number.thousand 风格）：131072 → 131.1k；<1000 原样 */
function fmtK(n?: number | null): string {
  if (n == null) return '—'
  if (n < 1000) return String(n)
  return `${(n / 1000).toFixed(1).replace(/\.0$/, '')}k`
}

/** token 数量缩写：≥1M 用 M（Owner 的「X M tok」写法），否则复用 fmtK（131072 → 131.1k） */
function fmtTok(n?: number | null): string {
  if (n == null) return '—'
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1).replace(/\.0$/, '')}M`
  return fmtK(n)
}

/** 相对时间（秒级时间戳 → "刚刚 / N 分钟前 / N 小时前 / 日期"） */
function relTime(ts?: number): string {
  if (!ts) return '—'
  const diff = Date.now() / 1000 - ts
  if (diff < 60) return '刚刚'
  if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`
  if (diff < 86400) return `${Math.floor(diff / 3600)} 小时前`
  return new Date(ts * 1000).toLocaleDateString()
}

/** 摘要版本历史 URL（session_id / version 都经端点常量；前端不写 /api 字面量） */
function summaryVersionsUrl(sid: string | null, extra?: string): string {
  const base = sid
    ? `${CONTEXT_SUMMARY_VERSIONS}?session_id=${encodeURIComponent(sid)}`
    : CONTEXT_SUMMARY_VERSIONS
  if (!extra) return base
  return `${base}${base.includes('?') ? '&' : '?'}${extra}`
}

export function ContextManagerBar() {
  const [status, setStatus] = useState<CtxStatus | null>(null)
  const [llm, setLlm] = useState<LlmStats | null>(null)
  const [expanded, setExpanded] = useState(false)
  const [error, setError] = useState('')
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState(false)
  // 说明面板（Owner 2026-11-15：原来常驻的机制说明太占版面 ⇒ 收进「手动压缩」同一行的两个按钮）
  const [infoTab, setInfoTab] = useState<'mechanism' | 'window' | null>(null)
  // 设计文档卡（2026-12-15 Owner：可折叠、放最下面；默认收起）
  const [docsOpen, setDocsOpen] = useState(false)
  // 滑块本地值（拖动时不覆盖服务端值）
  const [localLimit, setLocalLimit] = useState<number | null>(null)
  const [localSend, setLocalSend] = useState<number | null>(null)
  const [localRecv, setLocalRecv] = useState<number | null>(null)
  // 【2026-11-15】各分身（主线）的窗口一览：直接读 /api/agent-lines（同一份档案事实，不前端另造）
  const [lines, setLines] = useState<Array<{ id: string; name: string; window: number }>>([])
  // 【2026-11-29 摘要版本历史】列表与正文**分开取**：打开弹窗才拉列表，点某一版才拉正文
  // （列表只给 preview，避免一次回几十 KB；没打开过的会话不产生任何额外读盘）。
  const [versionsOpen, setVersionsOpen] = useState(false)
  const [versions, setVersions] = useState<SummaryVersions | null>(null)
  const [versionsErr, setVersionsErr] = useState('')
  const [versionDetail, setVersionDetail] = useState<SummaryVersionDetail | null>(null)
  const [versionAsked, setVersionAsked] = useState<number | null>(null)
  const [versionLoading, setVersionLoading] = useState(false)
  // 【2026-11-30 完整版】版本对比（diff）与恢复到某一版（回滚）
  const [diffAsked, setDiffAsked] = useState<{ from: number; to: number } | null>(null)
  const [diffPayload, setDiffPayload] = useState<SummaryDiff | null>(null)
  const [diffLoading, setDiffLoading] = useState(false)
  const [diffFrom, setDiffFrom] = useState('')
  const [diffTo, setDiffTo] = useState('')
  const [restoreArmed, setRestoreArmed] = useState<number | null>(null)
  const [restoreBusy, setRestoreBusy] = useState(false)
  const saveTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const msgTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  // 2026-12-15 Owner：展开面板浮层放到最高，但不遮住上方 ChatPanel 顶部工具条（含「思考」按钮）。
  const rootRef = useRef<HTMLDivElement | null>(null)
  const [overlayMaxH, setOverlayMaxH] = useState<number | null>(null)

  const activeSessionId = useLayoutStore((s) => s.activeSessionId)
  // 会话切换后"上一个会话的回包"可能后到 ⇒ 用 ref 只接受当前会话的响应，
  // 否则面板会短暂（甚至永久，若轮询被打断）显示别人会话的 token / 轮数 / 压缩次数。
  const sessionRef = useRef<string | null>(activeSessionId)
  sessionRef.current = activeSessionId

  const load = useCallback(() => {
    const sid = activeSessionId
    // 【2026-11-29 修】必须按**当前选中会话**取数：后端 /api/context/status 默认读"全局当前会话"，
    //   而工作台切换会话只发生在前端导航层 ⇒ 不传 id 就是张冠李戴（Owner 报的就是这个）。
    const url = sid ? `${CONTEXT_STATUS}?session_id=${encodeURIComponent(sid)}` : CONTEXT_STATUS
    // 显式信封解析：data 就是状态对象本身（原来靠 pickObj 猜形状）
    getEnvelope<CtxStatus>(url).then((d) => {
      if (sessionRef.current !== sid) return          // 已切走：丢弃过期回包
      if (sid && d.session_id && d.session_id !== sid) {
        // 后端回落到了别的会话（还不存在/已删除）⇒ 宁可显示提示，也不显示别人的读数
        setStatus(null)
        setError('该会话在后端还不存在（还没有消息），读数等第一条消息发出后再显示')
        return
      }
      setStatus(d)
      setError('')
    }).catch((e) => { if (sessionRef.current === sid) setError(String(e)) })
    // 会话级 LLM 读数（tok/s、缓存命中、调用频数、总 tokens）：与上下文状态同轮询。
    // 该端点走裸 JSON（非信封）⇒ 用 hubGet 并兼容 data 包裹形态。
    // 会话级：不传就是全局统计，切会话后数字不动（会被误读成本会话的）
    const llmUrl = sid
      ? `${LLM_MONITOR_STATS}?session_id=${encodeURIComponent(sid)}`
      : LLM_MONITOR_STATS
    hubGet<LlmStats | { data?: LlmStats }>(llmUrl).then((r) => {
      setLlm((r as { data?: LlmStats })?.data ?? (r as LlmStats) ?? null)
    }).catch(() => { /* 读数失败不打断上下文水位展示 */ })

  }, [activeSessionId])

  useEffect(() => {
    load()
    // 5s 轮询（与旧版对齐）
    const t = setInterval(load, 5000)
    return () => clearInterval(t)
  }, [load])

  // 面板 bottom 锚在收起条顶部；按 ChatPanel 顶部工具条底边计算可用高度，留 8px 间隙。
  // 找不到工具条（如单测/独立挂载）或没有布局（jsdom rect=0）时回退 65vh 兜底。
  useEffect(() => {
    if (!expanded) { setOverlayMaxH(null); return }
    const compute = () => {
      const root = rootRef.current
      const think = document.querySelector('[data-testid="display-toggle"]')
      const toolbar = think ? think.parentElement : null
      if (!root || !toolbar) { setOverlayMaxH(null); return }
      const rootTop = root.getBoundingClientRect().top
      const toolbarBottom = toolbar.getBoundingClientRect().bottom
      if (!Number.isFinite(rootTop) || !Number.isFinite(toolbarBottom) || rootTop <= 0 || toolbarBottom <= 0) {
        setOverlayMaxH(null); return
      }
      setOverlayMaxH(Math.max(200, Math.floor(rootTop - toolbarBottom - 8)))
    }
    compute()
    window.addEventListener('resize', compute)
    return () => window.removeEventListener('resize', compute)
  }, [expanded])

  /* 【2026-11-17 Owner】说明浮层必须**关得掉**（Esc / 点暗底 / 右上角关闭）。
     2026-11-18：这三条路现在由 ui/ModalBase 统一提供（Esc 挂捕获阶段、遮罩点击、closeButton），
     本组件不再自己挂 window 监听 —— 否则两处监听会对同一次 Esc 各关一次。 */

  // 各分身的默认窗口（档案事实；取不到就空表，界面如实说"取不到"，不编数）。
  // 与 5s 水位轮询分开：主线档案不会每 5 秒变一次，60s 足够。
  const pullLines = useCallback(() => {
    hubGet<LineListPayload | { data?: LineListPayload }>(AGENT_LINES).then((r) => {
      const payload = (r as { data?: LineListPayload })?.data ?? (r as LineListPayload)
      setLines((payload?.lines ?? []).map((l) => ({
        id: String(l.id ?? ''),
        name: String(l.name || l.id || ''),
        window: Number(l.context_window_tokens ?? 0),
      })))
    }).catch(() => { /* 读不到就保持空表（界面会如实显示"读不到"，不编数） */ })
  }, [])

  useEffect(() => {
    pullLines()
    const t = setInterval(pullLines, 60000)
    return () => clearInterval(t)
  }, [pullLines])

  // 【2026-11-15】打开「窗口取值参考」时**立刻重取一次**：组件可能在本页加载早期就挂载了
  // （那时令牌还没进 localStorage ⇒ 401 ⇒ 表为空），只靠 60s 轮询会让人以为"没有这个功能"。
  useEffect(() => {
    if (infoTab === 'window') pullLines()
  }, [infoTab, pullLines])

  useEffect(() => {
    try {
      const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || '{}')
      if (saved.expanded != null) setExpanded(saved.expanded)
    } catch { /* ignore */ }
  }, [])

  const persistExpanded = (v: boolean) => {
    setExpanded(v)
    try {
      const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || '{}')
      saved.expanded = v
      localStorage.setItem(STORAGE_KEY, JSON.stringify(saved))
    } catch { /* ignore */ }
  }

  const flashMsg = (m: string, ms = 3000) => {
    if (msgTimer.current) clearTimeout(msgTimer.current)
    setMsg(m)
    msgTimer.current = setTimeout(() => setMsg(''), ms)
  }

  // 保存配置（滑块松手防抖 300ms 后写 /api/context/config）
  const scheduleSave = (patch: Record<string, number>) => {
    if (saveTimer.current) clearTimeout(saveTimer.current)
    saveTimer.current = setTimeout(() => {
      postEnvelope(CONTEXT_CONFIG, patch).then(() => {
        flashMsg('上下文配置已保存')
      }).catch((e) => {
        const m = e instanceof Error ? e.message : String(e)
        flashMsg(m.includes('401') ? '保存失败：缺少或无效的 API 令牌（401）' : `保存失败：${m}`, 3500)
      })
    }, 300)
  }

  const manualCompress = async () => {
    if (busy) return
    setBusy(true)
    setMsg('')
    try {
      // 【2026-10-14】后端不再回报 freed_tokens（压缩不删消息，释放量不可核实）；
      // 改报「摘要版本 + 并入消息数」—— 面板只展示能被核实的东西。
      // 【2026-11-29】带当前选中会话：面板看着会话 A 就必须压 A（不带则后端压"最近触发压缩的会话"）。
      // 保持 postEnvelope(CONTEXT_COMPRESS, …) 同一行：信封迁移守卫按「调用形态」正则断言。
      const compressBody = activeSessionId ? { session_id: activeSessionId } : undefined
      const d = await postEnvelope<CompressResp>(CONTEXT_COMPRESS, compressBody)
      if (d.ok) {
        // 路径可核实：开了复用就直接说，别让人去翻日志（前缀 = 命中价；独立 = 全价）
        const path = d.used_prefix
          ? `复用对话前缀（${d.prefix_messages ?? 0} 条同前缀消息，命中价）`
          : '独立前缀（全价；开关关 / 前缀过期 / 模型不一致 / 装不下窗口）'
        flashMsg(`已压缩：摘要版本 v${d.summary_version ?? '?'}（并入 ${d.messages_compressed ?? 0} 条消息；${path}）`, 6000)
        load()   // 刷新读数与「最近压缩」（事件环刚写了一条）
      }
      else if (d.error) flashMsg(`压缩失败：${d.error}`, 3500)
      else flashMsg('本轮没有可压缩的消息（摘要未变更）')
    } catch (e) {
      const m = e instanceof Error ? e.message : String(e)
      flashMsg(m.includes('401') ? '压缩失败：缺少或无效的 API 令牌（401）' : `压缩失败：${m}`, 3500)
    } finally {
      setBusy(false)
      load()
    }
  }

  /** 读某一版的完整摘要（点列表行时调用；没留存就保持 null，界面如实说"未留存"） */
  const loadVersion = (version: number) => {
    const sid = activeSessionId
    setVersionAsked(version)
    setVersionDetail(null)
    setVersionLoading(true)
    getEnvelope<SummaryVersions>(summaryVersionsUrl(sid, `version=${version}`)).then((d) => {
      if (sessionRef.current !== sid) return   // 已切走：丢弃过期回包
      setVersionDetail(d.version_detail ?? null)
    }).catch(() => {
      if (sessionRef.current === sid) setVersionDetail(null)
    }).finally(() => {
      if (sessionRef.current === sid) setVersionLoading(false)
    })
  }

  /** 对比两个留存版本（只读；后端纯本地计算，不调 LLM） */
  const loadDiff = (fromV: number, toV: number) => {
    const sid = activeSessionId
    setDiffAsked({ from: fromV, to: toV })
    setDiffPayload(null)
    setDiffLoading(true)
    getEnvelope<SummaryVersions>(summaryVersionsUrl(sid, `diff_from=${fromV}&diff_to=${toV}`))
      .then((d) => {
        if (sessionRef.current !== sid) return
        setDiffPayload(d.diff ?? null)
      })
      .catch(() => {
        if (sessionRef.current === sid) setDiffPayload(null)
      })
      .finally(() => {
        if (sessionRef.current === sid) setDiffLoading(false)
      })
  }

  /** 把某一版恢复成当前摘要（**写**：两步确认，成功后刷新列表 —— 会多出一版 source=restore） */
  const restoreVersion = async (version: number) => {
    const sid = activeSessionId
    setRestoreBusy(true)
    try {
      await postEnvelope(CONTEXT_SUMMARY_VERSIONS_RESTORE, {
        version,
        session_id: sid ?? undefined,
      })
      setRestoreArmed(null)
      flashMsg(`已恢复 v${version} 为当前摘要（记为最新一版）`, 3500)
      openVersions()
    } catch (e) {
      flashMsg(`恢复失败：${e instanceof Error ? e.message : String(e)}`, 4000)
    } finally {
      setRestoreBusy(false)
    }
  }

  /** 打开「摘要版本历史」：每次打开都重取（手动压缩后 version 会变，缓存列表会过期） */
  const openVersions = () => {
    const sid = activeSessionId
    setVersionsOpen(true)
    setVersions(null)
    setVersionsErr('')
    setVersionDetail(null)
    setVersionAsked(null)
    setDiffAsked(null)
    setDiffPayload(null)
    setDiffFrom('')
    setDiffTo('')
    getEnvelope<SummaryVersions>(summaryVersionsUrl(sid)).then((d) => {
      if (sessionRef.current !== sid) return
      setVersions(d)
      const first = (d.versions ?? [])[0]
      if (first) loadVersion(first.version)
    }).catch((e) => {
      if (sessionRef.current === sid) {
        setVersionsErr(e instanceof Error ? e.message : String(e))
      }
    })
  }

  // percentage 可能为 null（后端取不到真实窗口时**如实报 None**，不拿硬编码冒充分母）
  const pct = status?.percentage ?? 0
  const pctKnown = status?.percentage != null
  const barColor = pct >= 80 ? 'bg-red-500' : pct >= 60 ? 'bg-amber-400' : 'bg-cyan-500'
  const fmt = (n?: number | null) => (n != null ? n.toLocaleString() : '-')
  const reasons = status?.status_reasons ?? []
  // 【2026-10-14 对齐 DSH】三组读数的取数（取不到就显示 —，不拿占位数字冒充）
  const ss = status?.session_stats ?? {}
  const bk = status?.context_breakdown ?? {}
  // 【2026-12-12】装配读数进「上下文已用」卡（原「本轮装配」横条已并入，见交接 §11.145）：
  //   三行恒在（取不到就 —，不冒充 0），技能层只在装配点报了这一档时才出现。
  //   完整请求（system + messages + tools）在「提示词实验室 · LLM 通信监控」里逐条可查；
  //   「查看完整请求 →」在底部操作行（与「刷新」同一行），只做跳转、不做第二套读数。
  const droppedMessages = bk.dropped_messages ?? 0
  const contextRows: [string, string][] = [
    ['系统提示词', bk.system_tokens != null ? `${fmt(bk.system_tokens)} tok` : '—'],
    ['工具定义', bk.tool_count != null
      ? `${bk.tool_count} 个${bk.tools_tokens != null ? ` · ${fmt(bk.tools_tokens)} tok` : ''}`
      : (bk.tools_tokens != null ? `${fmt(bk.tools_tokens)} tok` : '—')],
    ['对话消息', bk.history_tokens != null
      ? `${fmt(bk.history_tokens)} tok${droppedMessages > 0 ? `（预算丢弃 ${droppedMessages} 条）` : ''}`
      : '—'],
  ]
  if (bk.skill_layer_mode) {
    const canary = bk.skill_layer_canary ?? 0
    contextRows.push(['技能层', bk.skill_layer_mode === 'l1'
      ? `l1${canary > 0 ? `（${canary}）` : ''}`
      : bk.skill_layer_mode])
  }
  const hasAssemblySample = bk.system_tokens != null || bk.tool_count != null || bk.history_tokens != null
  const windowCompress = status?.compress_rounds_window ?? status?.compress_rounds ?? 0
  // 后端两个字段都没有 ⇒ 次数未知，显示 —（不折算成 0）
  const compressKnown = status?.compress_rounds_window != null || status?.compress_rounds != null
  // 【2026-12-15 会话任务管理重构】窗口策略 / shadow 判定 / 压缩事件汇总（/api/context/status 的只读新字段）。
  // 口径：取不到一律 —，不折算成 0；shadow 判定是全局累计（只记录，不改行为）。
  const policy = status?.context_policy
  const policyMode = String(policy?.mode ?? '')
  const policyKnown = Boolean(policy && policy.valid !== false && policy.window != null)
  const policyModeText = !policyKnown
    ? '—'
    : (POLICY_MODE_LABEL[policyMode] ?? (policyMode || '—'))
  // 【2026-12-22】L3 自动换会话状态：与手动「交接文档」（LLM 摘要）分开披露；取不到显示 —
  const rolloverKnown = typeof status?.rollover_mode === 'string'
  const rolloverOn = rolloverKnown && status?.rollover_mode === 'on'
  const limitNum = status?.token_limit != null ? Number(status.token_limit) : null
  const l1Pct = policyKnown && limitNum && policy?.l1 != null
    ? Math.round((Number(policy.l1) / limitNum) * 100)
    : null
  const l3Pct = policyKnown && limitNum && policy?.l3 != null
    ? Math.round((Number(policy.l3) / limitNum) * 100)
    : null
  const policyReserveText = policyKnown
    ? `${fmtK(policy?.output_reserve)} / ${fmtK(policy?.compress_budget)} / ${fmtK(policy?.safety)}`
    : '—'
  const policySignalText = policyKnown
    ? `≥${policy?.turn_trigger ?? '—'} 轮 · ≥${policy?.toolcall_trigger ?? '—'} 次工具`
    : '—'
  const shadow = status?.context_policy_shadow
  const shadowTotal = shadow?.total
  const shadowText = shadowTotal == null
    ? '—'
    : shadowTotal === 0
      ? (policyKnown && policyMode === 'shadow' ? '暂无判定' : '—（仅 shadow 模式记录）')
      : `${fmt(shadowTotal)} 次 · 会触发 ${fmt(shadow?.would_trigger ?? 0)} 次`
  const shadowActionsText = shadow && shadowTotal != null && shadowTotal > 0
    ? Object.entries(shadow.by_action ?? {}).map(([k, v]) => `${SHADOW_ACTION_LABEL[k] ?? k}×${v}`).join(' · ')
    : '—'
  const cm = status?.compaction_metrics
  const cmTotal = cm?.total
  const cmText = cmTotal == null
    ? '—'
    : `${fmt(cmTotal)} 次 · 成功 ${fmt(cm?.ok ?? 0)} / 失败 ${fmt(cm?.failed ?? 0)}`
  const cmFailedReasons = cm && (cm.failed ?? 0) > 0
    ? Object.entries(cm.failed_by_reason ?? {}).map(([k, v]) => `${COMPACT_REASON[k] ?? k}×${v}`).join(' · ')
    : '—'
  const cmSavings = cm?.token_savings?.avg_saved_ratio
  const cmSavingsText = cmSavings == null
    ? '—'
    : `${(cmSavings * 100).toFixed(0)}%（${fmt(cm?.token_savings?.samples ?? 0)} 次样本）`
  const cmSavingsTone = cmSavings != null && cmSavings < 0 ? 'text-amber-300' : 'text-slate-300'
  const policyRows: Array<[string, string, string?]> = [
    ['减法阈值', policyKnown
      ? `L1 ${fmtK(policy?.l1)} · L2 ${fmtK(policy?.l2)} · L3 ${fmtK(policy?.l3)} · hard ${fmtK(policy?.hard)}`
      : '—'],
    ['L3 换会话（自动）', !rolloverKnown
      ? '—'
      : rolloverOn ? '开：命中 L3 自动换会话' : '关：只出判定'],
    ['预留 O / C / S', policyReserveText],
    ['轮次 / 工具信号', policySignalText],
    ['shadow 判定（全局）', shadowText],
    ['shadow 动作分布', shadowActionsText],
    ['压缩事件（当前会话）', cmText],
    ['失败原因', cmFailedReasons],
    ['平均节省率', cmSavingsText, cmSavingsTone],
  ]
  const policyNote = !policyKnown
    ? '窗口策略读数不可用（后端未返回 context_policy）—— 不伪造阈值。'
    : policyMode === 'shadow'
      ? 'shadow：按减法阈值记录判定、不改行为；只在旧 80% 阈值未触发的检查点记录（所以它是「会比旧阈值更早 / 额外触发多少」的分布）。'
      : policyMode === 'on'
        ? `on：命中 L1 / L2 时按策略触发压缩；L3 换会话${!rolloverKnown
            ? '在 CP_CONTEXT_ROLLOVER=on 时自动执行（结构化交接 → 新会话 → 自动切换），默认 off 只出判定'
            : rolloverOn
              ? '自动执行（CP_CONTEXT_ROLLOVER=on：结构化交接 → 新会话 → 自动切换）'
              : '只出判定（CP_CONTEXT_ROLLOVER=off：不会自动换会话，可在「更多 → 交接文档」手动交接）'}。`
        : 'off：逐字旧行为 —— 压缩仍按旧 80% 阈值触发；打开 shadow 可先观察新阈值判定（不改行为）。'

  // 【2026-12-12 Owner】装配明细并入「上下文已用」卡：同一份 context_breakdown 不再并排显示两次。
  // 压缩次数从这一行挪到「压缩」卡头与状态条（它属于压缩决策链，不是装配明细）。
  // 【2026-11-26 · E0-2④】实测装配量 = 压缩触发的第二个判据（与后端同一入口）。
  // 没样本时 — ；有样本但口径是记忆窗口触发时，这里照旧显示实测值。
  contextRows.push(['实测装配', status?.metered?.prompt_tokens != null
    ? `${fmt(status.metered.prompt_tokens)} tok${status.metered.percentage != null ? `（${status.metered.percentage}%）` : ''}`
    : '—'])
  // 【2026-11-29】最近压缩：后端事件环（唯一执行点写的），失败必须说清原因 ——
  //   否则面板上"压缩 2 次"不动，用户不知道是没触发还是压失败了。
  const recentCompactions = status?.compactions_recent ?? []
  // 【2026-11-29】LLM 读数按会话取之后，**没有该会话的调用记录**时 total=0：
  //   这时显示 — 而不是 0（0 会被读成"一次没调用"，与"没有记录"是两回事）。
  const llmHasData = (llm?.total ?? 0) > 0
  // 【2026-11-29】状态条与卡片头统一走**实测装配口径**（DSH 的 context.percent 就是真实用量）：
  //   有 metered 样本用 metered（分子=系统+工具+历史），没有才退回"最近 200 条正文"的触发口径。
  //   两个口径都在悬浮说明里披露，字段语义（percentage）本身没改（口径 §7）。
  const displayPct = status?.metered?.percentage ?? (pctKnown ? pct : null)
  const displayTokens = status?.metered?.prompt_tokens ?? status?.current_tokens
  // 【2026-11-29 Owner】状态条改成**三组读数**（不再是单一百分比）：
  //   会话 X 轮 X 步 · X tok/s ｜ Token X M tok · 缓存命中 X% ｜ 上下文 X k/X k · X%
  //   取数全部沿用现有读数：会话/步数来自 /api/context/status，TPS/Token/缓存来自
  //   /api/llm-monitor/stats（按选中会话），上下文走实测装配口径。取不到一律 —，不折算成 0。
  const tpsText = llmHasData && llm?.tok_per_s != null ? `${Number(llm.tok_per_s).toFixed(1)} tok/s` : '— tok/s'
  const tokenText = llmHasData ? fmtTok(llm?.total_tokens) : '—'
  const cacheText = !llmHasData
    ? '—'
    : llm?.cache_hit_ratio != null ? `${(llm.cache_hit_ratio * 100).toFixed(0)}%` : '未上报'
  // 本窗口费用（2026-12-13）：窗口 = 自上次成功压缩以来；没有压缩记录就是本会话。
  // 取不到（没数据/口径 unknown）一律 —，不折算成 0 —— 与「上下文」那一组的纪律一致。
  const costWindow = llm?.window
  const costKnown = Boolean(llmHasData && costWindow && costWindow.cost_basis && costWindow.cost_basis !== 'none')
  const costText = costKnown ? fmtMoney(costWindow?.cost_cents, costWindow?.cost_currency) : '—'
  const costBasisText = costWindow?.cost_basis === 'estimate'
    ? '估算（这些调用没有 usage 真值，按占位价折算）'
    : costWindow?.cost_basis === 'usage+estimate'
      ? '部分真值（有 usage 的按模型价目重算，其余估算）'
      : 'usage 真值 × 模型价目逐条重算'
  const costTooltip = [
    costWindow?.reason === 'compaction' && costWindow?.since_at
      ? `本窗口 = 自 ${String(costWindow.since_at).replace('T', ' ')} 那次压缩以来`
      : '本窗口 = 本会话开始（还没有压缩记录）',
    costWindow?.calls != null ? `窗口内 LLM 调用 ${costWindow.calls} 次` : '',
    costKnown ? `口径：${costBasisText}` : '口径：还没有可用的费用读数',
    llmHasData && llm?.cost_cents != null
      ? `本会话累计 ${fmtMoney(llm.cost_cents, llm.cost_currency)}（含压缩前的调用）`
      : '',
  ].filter(Boolean).join('\n')
  const turnsText = status?.turns != null ? fmt(status.turns) : '—'
  const stepsText = status?.steps_total != null ? fmt(status.steps_total) : '—'
  const pctText = displayPct != null ? `${displayPct.toFixed(0)}%` : '—%'
  const ctxTone = displayPct != null && displayPct >= 80
    ? 'text-red-400'
    : displayPct != null && displayPct >= 60 ? 'text-amber-400' : 'text-slate-300'
  // 状态条的悬浮说明（照 DSH：百分比 + 系统提示词 / 工具定义 / 对话消息 三段 + 实测装配）
  const assemblyTooltip = [
    `上下文已用 ${displayPct != null ? displayPct.toFixed(0) + "%" : "—"}${status?.token_limit ? `（${fmt(displayTokens)} / ${fmt(status.token_limit)} tok）` : ""}`,
    `压缩触发口径 ${pctKnown ? pct.toFixed(0) + "%" : "—"}（分子 = 最近 200 条正文，与压缩触发同源）`,
    `系统提示词 ${bk.system_tokens != null ? fmt(bk.system_tokens) + " tok" : "—"} · 工具定义 ${bk.tools_tokens != null ? fmt(bk.tools_tokens) + " tok" : "—"} · 对话消息 ${bk.history_tokens != null ? fmt(bk.history_tokens) + " tok" : "—"}`,
    status?.metered?.prompt_tokens != null
      ? `实测装配 ${fmt(status.metered.prompt_tokens)} tok${status.metered.percentage != null ? `（${status.metered.percentage}%）` : ""}`
      : "实测装配 —",
  ].join("\n")
  const msText = (ms?: number | null) =>
    ms == null ? '—'
      : ms >= 60000 ? `${(ms / 60000).toFixed(1)} min`
        : ms >= 1000 ? `${(ms / 1000).toFixed(1)} s`
          : `${Math.round(ms)} ms`

  return (
    <div ref={rootRef} className="relative z-30 shrink-0 border-t border-slate-800 bg-slate-900">
      {/* 折叠条（2026-11-29 Owner 定稿的三组读数，无滑块）：
          会话 X 轮 X 步 · X tok/s ｜ Token X M tok · 缓存命中 X% ｜ 上下文 X k/X k · X%
          明细（系统提示词 / 工具定义 / 对话消息）仍在「上下文」的悬浮说明里。 */}
      <Button
        onClick={() => persistExpanded(!expanded)}
        className="w-full justify-start gap-2"
        aria-label="点击展开/折叠上下文监视器"
        hint="点击展开/折叠上下文监视器"
        variant="default"
        size="xs"
      >
        <Gauge size={12} className="shrink-0 text-cyan-400" />
        <span className="flex min-w-0 flex-1 flex-wrap items-center gap-x-3 gap-y-0.5 text-micro">
          <span className="flex items-center gap-1" data-testid="strip-session">
            <span className="shrink-0 text-slate-500">会话</span>
            <span className="font-mono text-slate-300">{turnsText} 轮 {stepsText} 步</span>
            <span className="text-slate-700">·</span>
            <span className="font-mono text-slate-300">{tpsText}</span>
          </span>
          <span className="text-slate-700" aria-hidden="true">|</span>
          <span className="flex items-center gap-1" data-testid="strip-tokens">
            <span className="shrink-0 text-slate-500">Token</span>
            <span className="font-mono text-slate-300">{tokenText} tok</span>
            <span className="text-slate-700">·</span>
            <span className="text-slate-500">缓存命中 <span className="font-mono text-slate-300">{cacheText}</span></span>
          </span>
          <span className="text-slate-700" aria-hidden="true">|</span>
          <span
            className="flex items-center gap-1"
            data-testid="strip-cost"
            aria-label={`本窗口花费 ${costKnown ? costText : "未知"}`}
            title={costTooltip}
          >
            <span className="shrink-0 text-slate-500">本窗口</span>
            <span className="font-mono text-slate-300">{costText}</span>
          </span>
          <span className="text-slate-700" aria-hidden="true">|</span>
          <span
            className="flex items-center gap-1"
            data-testid="strip-context"
            aria-label={`上下文已用 ${displayPct != null ? displayPct.toFixed(0) + "%" : "未知"}`}
            title={assemblyTooltip}
          >
            <span className="shrink-0 text-slate-500">上下文</span>
            <span className="font-mono text-slate-300">{fmtK(displayTokens)}/{fmtK(status?.token_limit)}</span>
            <span className="text-slate-700">·</span>
            <span className={`font-mono ${ctxTone}`}>{pctText}</span>
            {/* 【2026-12-12 Owner】状态条上下文加进度条：一眼看水位，不用读两个数字再心算。
                与展开区「进度明细」同一套 pct / barColor（不是第二套口径）；水位未知时不画，不假装 0%。 */}
            {displayPct != null && (
              <span
                className="inline-flex h-1 w-12 shrink-0 overflow-hidden rounded-full bg-slate-800"
                data-testid="strip-context-bar"
                role="progressbar"
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={Math.round(displayPct)}
                title={`上下文已用 ${Math.round(displayPct)}%`}
              >
                <span
                  className={`h-full ${barColor}`}
                  style={{ width: `${Math.min(Math.max(displayPct, 0), 100)}%` }}
                />
              </span>
            )}
            {/* 【2026-12-12 Owner】压缩次数同时上状态条（与「压缩」卡头同一口径：本窗口） */}
            <span className="text-slate-700">·</span>
            <span className="text-slate-500">
              压缩 <span className="font-mono text-slate-300" data-testid="strip-compress">{compressKnown ? `${windowCompress} 次` : '— 次'}</span>
            </span>
          </span>
        </span>
        <ChevronDown size={11} className={`shrink-0 transition-transform ${expanded ? 'rotate-180' : ''}`} />
      </Button>

      {/* 展开面板 */}
      {/* 2026-12-15：新增 8 篇设计文档后展开区内容超过视口 ⇒ 独立滚动，
          避免外层 overflow-hidden 把底部控制行裁出屏幕。 */}
      {/* 2026-12-15 Owner：展开面板作为浮层直接叠盖在输入窗口之上（收起条仍在输入窗口下方）；
          绝对定位、不占布局，向上覆盖输入区与消息区。 */}
      {expanded && (
        <div data-testid="context-expanded-panel" className="absolute inset-x-0 bottom-full z-40 max-h-[65vh] space-y-3 overflow-y-auto border-t border-b border-slate-800 bg-slate-900 px-4 py-3 shadow-2xl"
          style={overlayMaxH != null ? { height: overlayMaxH, maxHeight: overlayMaxH } : undefined}>
              {/* 操作（2026-12-10：「手动压缩」与「复用前缀」已上移进上面那张「压缩」卡片 ——
                  它们属于压缩决策链；这里只留「看」类入口：机制说明 / 窗口取值 / 刷新） */}
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  {/* 【2026-11-15 Owner】原来常驻在面板底部的「上下文管理机制」太占版面 ⇒ 收成按钮，
                      与「手动压缩」同一行（和 §11.123 的开关同一处：按下去压什么、规则在哪，一屏可见）。
                      第二个按钮是「窗口取值参考」：按任务类型的建议值 + 我们这里的真实约束
                      （支持按主线分窗；运行时覆盖优先）。 */}
                  <Button
                    size="xs"
                    variant="default"
                    active={infoTab === 'mechanism'}
                    onClick={() => setInfoTab((v) => (v === 'mechanism' ? null : 'mechanism'))}
                    aria-expanded={infoTab === 'mechanism'}
                    hint="自动压缩 / 水位档位 / 摘要退化 / System Prompt 预算 / 主动丢弃 —— 这套机制怎么运作"
                  >
                    <Info size={11} /> 上下文管理说明
                  </Button>
                  <Button
                    size="xs"
                    variant="default"
                    active={infoTab === 'window'}
                    onClick={() => setInfoTab((v) => (v === 'window' ? null : 'window'))}
                    aria-expanded={infoTab === 'window'}
                    aria-label="窗口取值参考"
                    hint="窗口该开多大：按任务类型的建议值 + 本机的真实约束（支持按主线分窗；运行时覆盖优先）"
                  >
                    <Info size={11} /> 窗口取值参考
                  </Button>
                  <Button onClick={load} variant="default" size="xs">
                    <RefreshCw size={11} /> 刷新
                  </Button>
                </div>
                {/* 【2026-12-12 Owner】「查看完整请求 →」从装配摘要条移到这里：与「刷新」同一行（最下面一排）。
                    它只是一次跳转（完整请求在提示词实验室逐条可查），不是读数，不该占读数区。
                    【2026-12-02】带上当前会话 id：台账是全部会话的调用，带 session 过去才能定位最近一条。 */}
                <span className="flex items-center gap-2">
                  {/* 【2026-12-12 Owner】「本轮还没有实测样本」从卡片底部挪到跳转链接前面：
                      它解释的是「为什么这屏没有实测读数」，跟「去看完整请求」是同一个动作的两半。 */}
                  {!hasAssemblySample && (
                    <span className="whitespace-nowrap text-micro text-slate-500" data-testid="assembly-sample-empty"
                      title="演示模式 / 编排链路不写这份读数">
                      本轮还没有实测样本
                    </span>
                  )}
                <a
                  href={hubHref('prompt-lab', {
                    tab: 'llm-monitor',
                    ...(activeSessionId ? { session: activeSessionId } : {}),
                  })}
                  data-testid="full-request-link"
                  className="shrink-0 text-micro text-cyan-400 hover:text-cyan-300 hover:underline"
                  title="打开「提示词实验室 · LLM 通信监控」并定位到本会话最近一次调用：逐条查看完整请求（system prompt + messages + tools）与响应"
                >
                  查看完整请求 →
                </a>
                </span>
              </div>

          {error && <div className="text-caption text-red-400">状态加载失败：{error}</div>}
          {msg && <div className="rounded-md border border-slate-700 bg-slate-800 px-2.5 py-1.5 text-caption text-cyan-400">{msg}</div>}
          {!status ? <Loading text="加载上下文状态…" /> : (
            <>
              {/* 窗口来源与成因（读数必须可复核：分母从哪来、红色是因为什么） */}
              <div data-testid="window-source-row" className="flex flex-wrap items-center gap-x-3 gap-y-1 text-micro text-slate-500">
                <span>
                  窗口来源：<span className="font-mono text-slate-400">{status.token_limit_source ?? '-'}</span>
                </span>
                <span title={status.metered_note}>
                  最近触发：
                  <span className="font-mono text-slate-400">
                    {status.compression_trigger?.source === 'token_meter'
                      ? '实测（token-meter）'
                      : status.compression_trigger?.source === 'tool_results'
                        ? '工具结果'
                        : status.compression_trigger?.source === 'memory_window'
                          ? '记忆窗口'
                          : '—'}
                  </span>
                </span>
                {status.metered?.sampled_at && (
                  <span title="实测样本的采集时间">
                    采样：<span className="font-mono text-slate-400">{status.metered.sampled_at}</span>
                  </span>
                )}
                {status.configured_token_limit != null && status.configured_token_limit !== status.token_limit && (
                  <span title={status.configured_token_limit_note}>
                    已保存值 <span className="font-mono text-slate-400">{fmt(status.configured_token_limit)}</span>
                  </span>
                )}
                {reasons.length > 0 && (
                  <span className={reasons.some((r) => r === 'usage_critical' || r === 'usage_high') ? 'text-amber-400' : 'text-slate-500'}>
                    成因：{reasons.map((r) => (r === 'summary_degraded' ? '摘要退化（当前窗口压缩次数多，与占用无关）' : r === 'summary_warn' ? '摘要质量下降' : r === 'usage_critical' ? '占用 ≥95%' : r === 'usage_high' ? '占用 ≥80%' : r)).join(' · ')}
                  </span>
                )}
              </div>


              {/* 控制面板：滑块（松手 300ms 后自动保存） */}
              <div data-testid="window-sliders" className="grid gap-2 sm:grid-cols-3">
                {[
                  // 值域对齐真实模型能力（deepseek-flash 实测 context_window=1048576 /
                  // max_output_tokens=393216）；原先 20000 / 8192 的上限让"想调大也调不动"。
                  { l: '最大 Token', hint: '上下文窗口上限；超限丢弃最旧消息（改完当场生效，重启后回落代码默认值；config.yaml 不参与运行时合成）', val: localLimit ?? status.token_limit ?? 131072, min: 8192, max: 1048576, step: 8192, set: (v: number) => { setLocalLimit(v); scheduleSave({ token_limit: v }) } },
                  { l: '单次发送', hint: '单条消息最大 token —— 超限只告警，不截断原文', val: localSend ?? status.per_message_send_limit, min: 1024, max: 131072, step: 1024, set: (v: number) => { setLocalSend(v); scheduleSave({ per_message_send_limit: v }) } },
                  { l: '单次回复', hint: '单次回复的 max_tokens（真实生效，受模型能力约束）', val: localRecv ?? status.per_message_recv_limit, min: 1024, max: 131072, step: 1024, set: (v: number) => { setLocalRecv(v); scheduleSave({ per_message_recv_limit: v }) } },
                ].map((s) => (
                  <div key={s.l} className="rounded-lg border border-slate-800 bg-slate-900 px-2.5 py-2">
                    <div className="mb-1 flex items-center justify-between">
                      <span className="text-micro text-slate-500">{s.l}</span>
                      <span className="font-mono text-caption text-cyan-400">{fmt(s.val)}</span>
                    </div>
                    <Slider
                      min={s.min} max={s.max} step={s.step}
                      value={s.val}
                      onValueChange={s.set}
                      aria-label="预算比例"
                    />
                    <div className="mt-0.5 text-micro leading-tight text-slate-600">{s.hint}</div>
                  </div>
                ))}
              </div>


              {/* ── DeepSeek Harness 同构读数（2026-10-14）──────────────────────
                  三组：会话统计 / Token 用量 / 上下文已用。取数口径：
                    · 会话统计   ← status.session_stats（后端流式主循环每轮实测累计）
                    · Token 用量 ← /api/llm-monitor/stats（持久会话日志投影：前缀缓存命中/未命中/输出；重开/重启可重算）
                    · 上下文已用 ← status.context_breakdown（最近一轮装配明细）
                  任一项取不到就显示 —，**不拿占位数字冒充**（本仓纪律）。 */}

              {/* ── 压缩（一键入口 + 复用前缀开关 + 最近结果）────────────────────
                  三件事一张卡：手动压缩（按下去压什么）、压缩复用对话前缀（这次怎么算钱）、
                  最近压缩（上一次压成没成）。数据来自 /api/context/status.compactions_recent：
                  进程内事件环，MemoryManager._execute_compression（唯一真实执行点）写，
                  手动/自动同一口径。 */}
              <div
                className="rounded-lg border border-slate-800 bg-slate-900 px-2.5 py-2 text-caption"
                data-testid="compaction-recent"
              >
                {/* 【2026-12-10】压缩类三件事收进同一张卡片：按下去压什么（手动压缩）、
                    这次压缩怎么算钱（复用前缀开关）、上一次压成没成（最近压缩）。
                    为什么合并：原来「手动压缩」与「最近压缩」之间隔着一整块窗口滑块与三个按钮，
                    压完要往上翻才看得到结果；而「最近压缩」每一行里就写着「复用前缀」，
                    决定它的开关却在别处。三者是同一条决策链，拆在三处等于让用户自己拼。 */}
                <div className="mb-1.5 flex flex-wrap items-center gap-2">
                  <span className="text-micro font-medium text-cyan-300">压缩</span>
                  {/* 【2026-12-12 Owner】压缩次数上屏：当前窗口（本会话基线之上）的次数，不是全局累计 */}
                  <span
                    className="text-micro text-slate-400"
                    data-testid="compaction-window-count"
                    title="当前窗口（本会话基线之上）的压缩次数，不是全局累计；累计值见「上下文管理说明」②"
                  >
                    本窗口 <span className="font-mono text-slate-200">{compressKnown ? `${windowCompress} 次` : '— 次'}</span>
                  </span>
                  <Button variant="primary" size="sm" onClick={manualCompress} disabled={busy}>
                    <Minimize2 size={11} /> {busy ? '压缩中…' : '手动压缩'}
                  </Button>
                  {/* 【2026-11-09】压缩复用对话前缀：紧挨「手动压缩」—— 按下去压什么、
                      这一次压缩怎么算钱，两个问题在同一处可见（开关中心是同一份登记表）。 */}
                  <CompressPrefixSwitch />
                  {/* 【2026-12-12 Owner】空态移到首行最右：原本在卡片主体占一整行，把「最近压缩」的视线挤走；
                      它说的只是「没记录」，属于卡头状态，不该占正文。
                      实测坑（真机 556px 卡宽）：两段都用 ml-auto 时 hint 先吃掉自由空间、空态被挤到**第二行**左侧，
                      所以空态时改用空态自己占 ml-auto（hint 不显示），才能真的落在首行最右。 */}
                  {recentCompactions.length === 0 ? (
                    // flex-1（basis 0）而不是 ml-auto：flex-wrap 下 max-content 装不进剩余宽度时
                    // 整块会被换到**第二行**；basis 0 让它吃满剩余空间、文字内部换行，仍在首行右端。
                    <span className="min-w-0 flex-1 text-right text-micro leading-tight text-slate-500" data-testid="compaction-empty">
                      — 本会话还没有压缩记录（没触发过 / 后端刚重启）
                    </span>
                  ) : (
                    <span className="ml-auto text-micro text-slate-600">压缩为写操作</span>
                  )}
                </div>
                <div className="mb-1 flex flex-wrap items-center justify-between gap-2">
                  <span className="text-micro text-slate-500">最近压缩</span>
                  {/* 【2026-11-29】这是「这次压成没成」（进程内事件环），右边入口进「每版的摘要正文」
                      （落盘快照）。两件事分开：事件环重启即空，版本历史是持久的。 */}
                  <span className="flex items-center gap-2">
                    <span className="text-micro text-slate-600">进程内记录，后端重启即清空</span>
                    <Button
                      size="xs"
                      variant="ghost"
                      onClick={openVersions}
                      data-testid="summary-versions-open"
                      hint="摘要版本历史：每次摘要落盘留一份快照（最多 20 个），可回看每一版的全文"
                    >
                      <History size={11} /> 版本历史
                    </Button>
                  </span>
                </div>
                {recentCompactions.length === 0 ? null : (
                  <div className="space-y-0.5">
                    {recentCompactions.map((c, index) => {
                      const reason = COMPACT_REASON[String(c.reason ?? '')] ?? '执行失败'
                      const version = c.version_before != null
                        ? `${c.version_before}→${c.version_after ?? '—'}`
                        : (c.version_after != null ? `→${c.version_after}` : '版本 ?')
                      const meta = [
                        relTime(c.ts),
                        c.trigger === 'manual' ? '手动' : '自动',
                        version,
                        `${c.messages ?? 0} 条`,
                        c.used_prefix ? '复用前缀' : null,
                      ].filter(Boolean).join(' · ')
                      return (
                        <div key={`${c.ts ?? index}-${index}`} className="flex items-start justify-between gap-2">
                          <span className="font-mono text-micro text-slate-400">{meta}</span>
                          <span className={c.ok ? 'shrink-0 text-micro text-emerald-400' : 'shrink-0 text-micro text-amber-400'}>
                            {c.ok ? '成功' : reason}
                          </span>
                        </div>
                      )
                    })}
                  </div>
                )}
              </div>

              <div className="grid gap-2 sm:grid-cols-3">
                {([
                  {
                    title: '会话统计',
                    // 照 DSH 的卡片头：右侧摘要（轮次 / 步骤）
                    summary: status.turns != null || status.steps_total != null
                      ? `${fmt(status.turns)} 轮 · ${fmt(status.steps_total)} 步`
                      : undefined,
                    rows: [
                      ['模型用时', msText(ss.model_ms)],
                      ['工具调用用时', msText(ss.tool_ms)],
                      ['首 token 平均（TTFT）', ss.ttft_ms != null ? `${Math.round(ss.ttft_ms)} ms` : '—'],
                      ['输出速度（TPS）', llmHasData && llm?.tok_per_s != null ? `${Number(llm.tok_per_s).toFixed(1)} tok/s` : '—'],
                    ],
                  },
                  {
                    title: 'Token 用量',
                    summary: llmHasData ? `${fmt(llm?.total_tokens)} tok` : '—',
                    rows: [
                      ['缓存命中', llm?.cache_hit_ratio != null ? `${(llm.cache_hit_ratio * 100).toFixed(0)}%` : (llmHasData ? '未上报' : '—')],
                      ['未缓存输入', llmHasData ? fmt(llm?.cache_miss_tokens) : '—'],
                      ['缓存读取', llmHasData ? fmt(llm?.cache_hit_tokens) : '—'],
                      ['输出', llmHasData ? fmt(llm?.total_response_tokens) : '—'],
                    ],
                  },
                  {
                    title: '上下文已用',
                    // 照 DSH：百分比 + 约量 / 上限（~22.2k / 131.1k）
                    summary: `${displayPct != null ? `${displayPct.toFixed(0)}%` : '—'} · ~${fmtK(displayTokens)} / ${fmtK(status.token_limit)}`,
                    // 系统提示词 / 工具定义 / 对话消息 / 技能层 / 实测装配 = 同一份装配读数（原「本轮装配」行并进来）
                    rows: contextRows,
                  },
                ] as { title: string; summary?: string; rows: [string, string][]; footnote?: string }[]).map((g) => (
                  <div key={g.title} data-testid={`card-${g.title}`} className="rounded-lg border border-slate-800 bg-slate-900 px-2.5 py-2">
                    <div className="mb-1 flex items-baseline justify-between gap-2">
                      <span className="text-micro font-medium text-cyan-300">{g.title}</span>
                      {g.summary && <span className="shrink-0 text-micro text-slate-500" data-testid={`card-summary-${g.title}`}>{g.summary}</span>}
                    </div>
                    <div className="space-y-0.5">
                      {g.rows.map(([label, value]) => (
                        <div key={label} className="flex items-center justify-between gap-2 text-caption">
                          <span className="shrink-0 text-slate-500">{label}</span>
                          <span className="text-right font-mono text-slate-200">{value}</span>
                        </div>
                      ))}
                      {g.footnote && <div className="pt-0.5 text-micro text-slate-500">{g.footnote}</div>}
                    </div>
                  </div>
                ))}
              </div>

              {/* 【2026-12-15 会话任务管理重构】窗口策略与观察：减法阈值 / shadow 判定 / 落盘压缩汇总。
                  数据来自 /api/context/status 的 context_policy / context_policy_shadow / compaction_metrics；
                  取不到一律 —（不伪造 0 / 不伪造阈值）。 */}
              <div
                className="rounded-lg border border-slate-800 bg-slate-900 px-2.5 py-2 text-caption"
                data-testid="context-policy"
              >
                <div className="mb-1 flex flex-wrap items-center gap-2">
                  <span className="text-micro font-medium text-cyan-300">窗口策略</span>
                  <span
                    className={`text-micro ${policyKnown && policyMode === 'on' ? 'text-emerald-300' : policyKnown && policyMode === 'shadow' ? 'text-amber-300' : 'text-slate-400'}`}
                    data-testid="policy-mode"
                  >
                    {policyModeText}
                  </span>
                  <span
                    className="ml-auto text-micro text-slate-600"
                    title={`阈值不用拍百分比：由窗口 W 减去输出预留 O、压缩预算 C、安全垫 S 推导 L1/L2/L3/hard；L3 换会话${rolloverKnown
                      ? (rolloverOn ? '自动换会话已开（命中 L3 自动执行）' : '只出判定（CP_CONTEXT_ROLLOVER=off）')
                      : '在 CP_CONTEXT_ROLLOVER=on 时自动执行（默认 off 只出判定）'}`}
                  >
                    阈值 = W − O − C − S
                  </span>
                </div>
                <div className="grid gap-x-4 gap-y-0.5 sm:grid-cols-2">
                  {policyRows.map(([label, value, tone]) => (
                    <div key={label} className="flex items-baseline justify-between gap-2">
                      <span className="shrink-0 text-micro text-slate-500">{label}</span>
                      <span className={`text-right font-mono text-micro ${tone ?? 'text-slate-300'}`}>{value}</span>
                    </div>
                  ))}
                </div>
                <div className="mt-1 text-micro leading-relaxed text-slate-500" data-testid="policy-note">
                  {policyNote}
                </div>
              </div>

              {/* 【2026-11-29】原「窗口已用 / 窗口 Token / 轮数 / 当前窗口压缩」四张卡片已上移到折叠条，
                  这里删除以免同一读数重复出现（Owner 要求）。 */}

              {/* 进度明细（只读） */}
              <div>
                <div className="mb-1 flex justify-between text-micro text-slate-500">
                  <span>收 {fmt(status.recv_tokens)} tok · 发 {fmt(status.send_tokens)} tok</span>
                  <span>阈值 {Math.round(status.compress_threshold * 100)}%</span>
                </div>
                <div className="h-2 overflow-hidden rounded-full bg-slate-800">
                  <div className={`h-full ${barColor}`} style={{ width: `${Math.min(pct, 100)}%` }} />
                </div>
                {/* 【2026-11-09】口径同源：占用率 = 最近 N 条正文 token ÷ 窗口（与压缩触发同一口径，
                    工具结果不计入）；会话累计单列，避免把「累计」误读成「这一窗用了多少」。 */}
                <div className="mt-1 text-micro leading-relaxed text-slate-500">
                  {status.percentage_note
                    ? status.percentage_note
                    : `口径：本会话最近 ${status.percentage_window_messages ?? 200} 条正文 token（与压缩触发同源；工具结果不计入）`}
                  {status.session_total_tokens != null && (
                    <> · 会话累计 <span className="font-mono">{fmt(status.session_total_tokens)}</span> tok</>
                  )}
                </div>
                {/* 【2026-11-10】未分会话历史池：会话分家前的无主消息按「冻结」披露（L5：如实标无数据/冻结，
                    不折算成 0，也不藏起来让人以为压缩漏了它们）。 */}
                {(status.legacy_pool?.legacy_messages ?? 0) > 0 && (
                  <div className="mt-1 text-micro leading-relaxed text-slate-500"
                    title={status.legacy_pool?.note}>
                    未分会话历史池 <span className="font-mono">{fmt(status.legacy_pool?.legacy_messages ?? 0)}</span> 条 · 已冻结（不参与压缩/摘要/最近消息）
                  </div>
                )}
              </div>

              {/* 【2026-11-05】65% 换会话提示：原来只按「到 80% 才自动压缩」提醒一次（不阻断）。
                  2026-12-22：改按窗口策略与自动换会话开关分两条路径说清（自动 L3 结构化交接 vs 手动 LLM 摘要）。 */}
              {/* 【2026-12-22 Owner 问：能自动换会话后「交接文档」按钮还有什么用】
                  两条路径各自说清：自动换会话（L3，结构化交接，要 CP_CONTEXT_ROLLOVER=on）vs
                  手动交接（LLM 摘要，可写交接意图/导出/提前换会话）。入口已收进「更多 → 交接文档」，
                  旧的「会话头『交接文档』」说法是 2026-11-30 收进更多之前的，别再说错。 */}
              {pct >= 65 && pct < 80 && (
                <Notice tone="warning" size="sm" className="leading-relaxed">
                  {policyKnown && policyMode === 'on' ? (
                    <>
                      上下文已到 <b>{Math.round(pct)}%</b>：按窗口策略，L1（约 {l1Pct ?? '—'}%）起自动压缩；
                      {rolloverOn
                        ? <>到 L3（约 {l3Pct ?? '—'}%）会<b>自动换会话</b>（结构化交接 → 新会话 → 自动切换）。</>
                        : <>到 L3（约 {l3Pct ?? '—'}%）只出判定、<b>不自动换会话</b>（CP_CONTEXT_ROLLOVER 未开）。</>}
                      想现在换：<b>更多 → 交接文档</b> 生成 LLM 摘要并手动开新会话。
                    </>
                  ) : (
                    <>
                      上下文已到 <b>{Math.round(pct)}%</b>：到 {Math.round(status.compress_threshold * 100)}% 会自动压缩，压缩后早期细节只剩摘要；
                      想现在换：<b>更多 → 交接文档</b> 生成 LLM 摘要并开新会话（自动换会话未启用）。
                    </>
                  )}
                </Notice>
              )}
              {pct >= 80 && (
                <Notice tone="danger" size="sm" className="leading-relaxed">
                  {policyKnown && policyMode === 'on' && rolloverOn ? (
                    <>
                      上下文已到 <b>{Math.round(pct)}%</b>（超过 L3 阈值约 {l3Pct ?? '—'}%）：本轮结束后会<b>自动换会话</b>（结构化交接）；
                      想立即换可在「<b>更多 → 交接文档</b>」手动生成 LLM 摘要并开新会话。
                    </>
                  ) : (
                    <>
                      上下文已到 <b>{Math.round(pct)}%</b>（超过压缩阈值）：在「<b>更多 → 交接文档</b>」生成交接摘要并开新会话，比等到压缩后更划算。
                    </>
                  )}
                </Notice>
              )}

              {/* 说明面板（Owner 2026-11-15）：原来常驻的机制正文收进「手动压缩」同一行的按钮。
                  两个入口各自只讲一件事：① 这套自动策略怎么运作 ② 窗口该开多大 + 我们这里的真实约束。 */}
              {/* 【2026-11-17 Owner 第三次反馈「窗口取值参考」还是看不全】根因不是高度不够，而是**定位错了**：
                  面板在 mosaic 面板内部，祖先有 overflow 裁切；而 max-h-[70vh] 是相对**视口**算的
                  （630px @900 高），永远大于祖先给它的可用高度（实测 573px）⇒ 这个上限从未生效，
                  盒子被祖先裁短、内容既看不全也不会出现滚动条（scrollH == clientH 的假绿就是这么来的）。
                  ⇒ 两个说明面板改成 **fixed 浮层**（inset-4 起算、自己的滚动条），祖先裁不到它。
                  判据见 .local/verify_window_ref.py：浮层矩形完全在视口内 + 滚到底能看见最后一行。 */}
              {/* 【2026-11-17 实测】浮层必须 **portal 到 body**：留在 mosaic 子树里时，
                  它虽然 z-50，但外层 .workbench-root（z-auto）下的 header.wb-topbar（z-10）
                  是另一个层叠上下文、按顺序画在它上面 ⇒ 顶部那条点不到暗底（elementFromPoint
                  命中 header，点暗底自然关不掉）。portal 出去后层叠次序与祖先无关。 */}
              {/* 【2026-11-18 封装收口】说明浮层的外壳交给 ui/ModalBase（portal + 遮罩 + Esc 捕获 +
                  滚动锁定 + × 关闭），这里只留内容。 */}
              {infoTab === 'mechanism' && (
                <ModalBase
                  open
                  onClose={() => setInfoTab(null)}
                  title="上下文管理说明"
                  header={<span className="flex items-center gap-1.5"><Info size={11} className="text-primary" /> 上下文管理机制（多层次自动策略，无需手动干预）</span>}
                  width="max-w-3xl"
                  scrollable
                  closeButton
                  bodyClassName="space-y-2"
                >
                <div className="text-caption leading-relaxed text-slate-300">
                  <div className="rounded-md border border-slate-800/80 bg-slate-950 px-2.5 py-1.5">
                    <span className="text-cyan-400">① 异步后台压缩</span>：每次对话后检查 token 总量；
                    触发阈值旧口径 <b className="text-slate-100">{Math.round(status.compress_threshold * 100)}%</b>
                    （当前窗口策略 <b className="text-slate-100">{policyModeText}</b>；只有 on 会改用 L1/L2 减法阈值）。
                    触发后在后台自动把<b className="text-slate-100">旧对话压缩为摘要</b>，保留关键决策与结论。
                    当前窗口已压缩 <b className="text-slate-100">{status.compress_rounds_window ?? status.compress_rounds} 次</b>
                    （累计摘要版本 <b className="text-slate-100">{status.compress_rounds}</b>）。
                    压缩<b className="text-slate-100">不会降低水位</b>（消息不删，只并进摘要），
                    所以两次压缩之间正文需再长 10% 才会触发第二次 —— 否则过了阈值会每条消息压一次。
                  </div>
                  <div className="rounded-md border border-slate-800/80 bg-slate-950 px-2.5 py-1.5">
                    <span className="text-cyan-400">② 水位与告警档位</span>：
                    🟢 &lt;60% 正常（ok）· 🟡 60%~80% 提示（info）· 🔴 ≥80% 预警（warning）· ≥95% critical（即将耗尽）。
                  </div>
                  <div className="rounded-md border border-slate-800/80 bg-slate-950 px-2.5 py-1.5">
                    <span className="text-cyan-400">③ 摘要退化检测</span>：每次压缩都会损失细节，
                    <b className="text-slate-100">当前窗口压缩 ≥3 次</b>质量开始下降、<b className="text-slate-100">≥5 次</b>退化明显；
                    判据用的是<b className="text-slate-100">当前窗口的压缩次数</b>（按会话/窗口统计，换会话不沿用旧累计；与当前占用无关），
                    故可能「占用很低但成因显示摘要退化」。
                  </div>
                  <div className="rounded-md border border-slate-800/80 bg-slate-950 px-2.5 py-1.5">
                    <span className="text-cyan-400">④ System Prompt 预算保护</span>（编排器链路）：System prompt 有
                    <b className="text-slate-100"> 10000 tokens</b> 的预算上限；超限时截断工具状态列表（并清空可裁剪的技能指令、丢弃易变任务素材），保证核心指令完整。
                  </div>
                  <div className="rounded-md border border-slate-800/80 bg-slate-950 px-2.5 py-1.5">
                    <span className="text-cyan-400">⑤ 主动丢弃</span>：即使压缩后仍超限，系统会从
                    <b className="text-slate-100">最旧的非摘要消息</b>开始丢弃，直到满足 token_limit。
                  </div>
                  <div className="rounded-md border border-slate-800/80 bg-slate-950 px-2.5 py-1.5">
                    <span className="text-cyan-400">⑥ 窗口策略（2026-12 重构）</span>：阈值不拍百分比 —— 由窗口 W 减去输出预留 O、压缩预算 C、安全垫 S 推导
                    <b className="text-slate-100"> L1/L2/L3/hard </b>
                    （见「窗口策略」卡）。当前模式 <b className="text-slate-100">{policyModeText}</b>：
                    <b className="text-slate-100">off</b> = 逐字旧行为（80% 阈值）；
                    <b className="text-slate-100">shadow</b> = 只记录判定、不改行为（只在旧阈值未触发的检查点记录）；
                    <b className="text-slate-100">on</b> = 按多信号判定命中 L1/L2 时触发压缩（轮次/工具/污染/任务边界/defer/摘要密度见 ⑧）；
                    <b className="text-slate-100">L3 换会话</b>：CP_CONTEXT_ROLLOVER=on 时自动（结构化交接 → 新会话 → 首条消息注入 → 自动切换），默认 off 只出判定。
                    压缩结果会落盘（成功/失败/节省率，重启不丢）；<b className="text-slate-100">L0 工具预算</b>默认关（开启后工具 schema 按窗口 18% 裁剪，受保护工具不裁）；
                    <b className="text-slate-100">轮内工具结果累计预算</b>默认关（开启后超 L1 折叠较早工具结果、保留最近 4 条，不持久化历史）。
                  </div>
                  <div className="rounded-md border border-slate-800/80 bg-slate-950 px-2.5 py-1.5">
                    <span className="text-cyan-400">⑦ 摘要保留（v2）</span>：摘要要求六项硬清单（目标/验收/禁止、已确认事实与来源、进度/已改/测试、未完成与真正阻塞、
                    必须精确的 ID/接口/路径/参数、下一步）+ <b className="text-slate-100">任务状态卡</b>；
                    代码还会确定性追加 <b className="text-slate-100">ctx-keep 保留块</b>（用户明确要求记住的内容 + 实体），不依赖模型记性。
                  </div>
                  <div className="rounded-md border border-slate-800/80 bg-slate-950 px-2.5 py-1.5">
                    <span className="text-cyan-400">⑧ 压缩 vs 换新会话（2026-12-26 多信号判定，已落地）</span>：
                    <b className="text-slate-100">压缩看容量，新会话看连续性质量</b> —— 判断依据不是「剩余 token 够不够」，
                    而是「下一个决策还需要多少当前上下文、且是否仍然可信」。现在的判定输入（同一决策树，or 关系）：
                    <b className="text-slate-100"> token</b>（当前 L1 <b>{fmtK(policy?.l1)}</b> / L2 <b>{fmtK(policy?.l2)}</b> / L3 <b>{fmtK(policy?.l3)}</b> / hard <b>{fmtK(policy?.hard)}</b>，减法阈值见「窗口策略」卡；L3 先于水位 1.10× 早退与旧 0.8× 阈值判定）、
                    <b className="text-slate-100">轮次</b> ≥ <b>{policy?.turn_trigger ?? '—'}</b> 或 <b className="text-slate-100">工具调用</b> ≥ <b>{policy?.toolcall_trigger ?? '—'}</b>（自上次压缩/处置）⇒ 至少 L1 压缩；
                    <b className="text-slate-100">污染度</b>（连续工具失败≥3 或同一工具失败≥3）⇒ L3 换会话；<b className="text-slate-100">任务边界</b>（goal 完成/切换、plan 批准）需窗口占用 ≥ <b>{Math.round((policy?.task_boundary_min_ratio ?? 0.3) * 100)}%</b>（默认，CP_CONTEXT_TASK_BOUNDARY_MIN_RATIO）才单独 ⇒ L3，低于门槛则让位给压缩；
                    <b className="text-slate-100">defer（推迟压缩）</b>：刚检索命中后 2 轮、同一错误≥3 的调试 2 轮，遇 L1/L2 先不压（不豁免 L3/hard）；
                    <b className="text-slate-100">摘要密度</b>：摘要超过原文比例上限（<code>CP_SUMMARY_MAX_RATIO</code>）⇒ 压缩收益为负，下轮直接换会话（summary_density），不再反复重试压缩。
                    命中 L1/L2 才进后台压缩（失败至少等一个间隔、连续 3 次失败熔断 pending；memory_summary 停用时清 pending）；
                    命中 L3 且 <b>{rolloverKnown ? (rolloverOn ? 'CP_CONTEXT_ROLLOVER=on' : 'CP_CONTEXT_ROLLOVER=off') : 'CP_CONTEXT_ROLLOVER=on'}</b> 时执行 <b className="text-slate-100">Rollover Handoff</b>
                    （目标 / 验收 / 进度 / 决策 / 约束 / 实体 / 下一步 / 坑 / 证据 → 新会话首条注入；旧会话只标记、不删历史）；off 时只出判定。
                    次序：<b>工具结果截断/spill → 选择性压缩 → Rollover Handoff</b>；换会话的前提是能说清「下一个会话要继承什么」。
                    <div className="mt-1 text-micro leading-relaxed text-slate-500">
                      边界（如实）：轮次/工具/污染/检索信号来自工作台回合 steps，非工作台 /api/chat 路径目前只有 token+轮次；信号计数为进程内状态（压缩成功后清零/重启清零）；前缀缓存命中 defer、被推翻方案污染、团队任务板子任务完成边界尚未接线（见 handoff_next context-multisignal-residuals）。设计文档见下方「08 · 压缩 vs 换新会话：决策逻辑与云枢落地」。
                    </div>
                  </div>
                  <div className="text-micro text-slate-500">
                    提示：水位长期 ≥80% 或摘要严重退化时，建议新建会话继续（CP_CONTEXT_ROLLOVER=on 时 L3 会自动换会话）。
                  </div>
                </div>
                </ModalBase>
              )}

              {/* 【2026-11-18 封装收口】同上：外壳交给 ui/ModalBase。原来的注释保留在这里：
                  说明面板曾"无界高度"被祖先 overflow 裁掉；max-h-[70vh] 治不好（vh 相对视口）；
                  现在由 ModalBase 的 scrollable（max-h 85vh + 正文自滚）承担。 */}
              {infoTab === 'window' && (
                <ModalBase
                  open
                  onClose={() => setInfoTab(null)}
                  title="窗口取值参考"
                  header={<span className="flex items-center gap-1.5"><Info size={11} className="text-primary" /> 窗口该开多大（建议值 + 我们这里的真实约束）</span>}
                  width="max-w-3xl"
                  scrollable
                  closeButton
                  bodyClassName="space-y-2"
                >

                  {/* ① 本机的真实数值（全部来自后端读数，不写死） */}
                  <div className="rounded-md border border-slate-800/80 bg-slate-950 px-2.5 py-1.5 text-caption leading-relaxed text-slate-300">
                    <span className="text-cyan-400">① 现在生效的窗口</span>：
                    <b className="text-slate-100"> {fmt(status.token_limit)}</b> tok
                    （来源 <span className="font-mono text-slate-400">{status.token_limit_source ?? '-'}</span>
                    {String(status.token_limit_source ?? '').startsWith('line:')
                      ? ' —— 这是当前主线档案里的默认值'
                      : String(status.token_limit_source ?? '').startsWith('runtime_override')
                        ? ' —— 你在面板上调过，进程内生效'
                        : ' —— 没有任何覆盖，用内置默认'}
                    ；面板滑块 = <strong>运行时覆盖</strong>，可调 8K–1M，重启回落）· 到
                    <b className="text-slate-100"> {Math.round(status.compress_threshold * 100)}% </b>
                    自动压缩 · 单次发送上限 <b className="text-slate-100">{fmt(status.per_message_send_limit)}</b>（超限只告警不截断）·
                    单次回复 <b className="text-slate-100">{fmt(status.per_message_recv_limit)}</b> tok。
                    {policyKnown && (
                      <>
                        {' '}窗口策略阈值（W−O−C−S）：L1 <b className="text-slate-100">{fmtK(policy?.l1)}</b> ·
                        L2 <b className="text-slate-100">{fmtK(policy?.l2)}</b> ·
                        L3 <b className="text-slate-100">{fmtK(policy?.l3)}</b> ·
                        hard <b className="text-slate-100">{fmtK(policy?.hard)}</b> tok（当前模式 {policyModeText}）。
                      </>
                    )}
                  </div>

                  {/* ② 按任务的建议起点（通用经验值，**不是本机配置**） */}
                  <div className="rounded-md border border-slate-800/80 bg-slate-950 px-2.5 py-1.5 text-caption leading-relaxed text-slate-300">
                    <div className="text-cyan-400">② 按任务类型的建议起点（通用经验，不是本机配置）</div>
                    <div className="mt-1 space-y-0.5">
                      {[
                        ['日常对话', '8K–16K', '历史太多会稀释注意力'],
                        ['写作 / 单篇总结', '16K–32K', '覆盖整篇，又避开中段衰减'],
                        ['代码 Agent / 跨文件理解', '32K–64K', '需要上下文，但推理比检索更怕噪声'],
                        ['RAG 检索问答', '64K–128K', '关键仍是检索质量，不是无限塞上下文'],
                        ['合同 / 论文 / 整书分析', '128K+', '仍需分章处理，别一次性塞满'],
                      ].map(([task, win, why]) => (
                        <div key={task} className="flex flex-wrap items-baseline gap-x-2">
                          <span className="text-slate-200">{task}</span>
                          <span className="font-mono text-cyan-300">{win}</span>
                          <span className="text-slate-500">{why}</span>
                        </div>
                      ))}
                    </div>
                    <div className="mt-1 text-micro text-slate-500">
                      用法：先按任务选一个起点，再按下面的真实约束往下压 —— 表格是起点，不是配额。
                    </div>
                  </div>

                  {/* ③ 工程要点（都对着本机的实测数字写） */}
                  <div className="rounded-md border border-slate-800/80 bg-slate-950 px-2.5 py-1.5 text-caption leading-relaxed text-slate-300">
                    <div className="text-cyan-400">③ 工程要点（对我们意味着什么）</div>
                    <ul className="mt-1 list-disc space-y-0.5 pl-4 text-slate-400">
                      <li>
                        <b className="text-slate-200">标称长度 ≠ 有效长度</b>：deepseek-flash 标称 1,048,576，
                        实际能稳定利用的更低 —— 要用 RULER / NoLiMa / 大海捞针这类基准测，别拿标称当预算。
                      </li>
                      <li>
                        <b className="text-slate-200">越大 ≠ 越准</b>：信息越多注意力越稀释，关键内容放在中段最容易丢。
                        「装什么」优先于「装多少」：检索 / 摘要 / 滑动窗口 / 任务分步能解决的，不必上超大窗口。
                      </li>
                      <li>
                        <b className="text-slate-200">算力随长度近似 O(n²)</b>：长上下文显著抬高首 token 延迟与成本。
                        本机最近一次装配：{bk.tools_tokens != null ? <>工具段 <b className="text-slate-100">{fmt(bk.tools_tokens)} tok</b></> : '工具段读数不可用（本轮无装配样本）'}
                        {llmHasData && llm?.cache_hit_ratio != null ? <>，LLM 监控最近缓存命中 <b className="text-slate-100">{(llm.cache_hit_ratio * 100).toFixed(0)}%</b></> : ''}
                        ⇒ 砍 tools 省的是<strong>上下文窗口</strong>，几乎不省钱（命中后按缓存价，首次/失效才付全价）。
                      </li>
                      <li>
                        <b className="text-slate-200">Agent 要做 token 预算</b>：系统指令 / 工具输出 / 检索片段 / 历史
                        分别设上限，超了就压缩或丢弃 —— 本面板 ①②⑤ 就是这套（压缩 → 水位预警 → 主动丢弃）。
                      </li>
                    </ul>
                  </div>

                  {/* ④ 分身：已经做了（2026-11-15）—— 给出**各分身窗口一览**（读 /api/agent-lines，不手抄） */}
                  <div className="rounded-md border border-slate-800/80 bg-slate-950 px-2.5 py-1.5 text-caption leading-relaxed text-slate-300">
                    <span className="text-cyan-400">④ 按主线（智能体装配档）分窗（已支持）</span>：每条主线档案带
                    <b className="text-slate-100"> context_window_tokens</b>，切激活主线即换默认。各主线当前声明值：
                    {lines.length === 0 ? (
                      <span className="text-slate-500">（读不到 /api/agent-lines，未列出 —— 不编数）</span>
                    ) : (
                      <div className="mt-1 grid grid-cols-1 gap-x-4 gap-y-0.5 sm:grid-cols-2">
                        {lines.map((l) => {
                          const isLine = String(status.token_limit_source ?? "") === `line:${l.id}(${l.window})`
                          return (
                            <div key={l.id} className="flex flex-wrap items-baseline gap-x-2">
                              <span className={isLine ? "text-cyan-300" : "text-slate-300"}>{l.name}</span>
                              <span className="font-mono text-slate-400">{l.id}</span>
                              <span className="font-mono text-cyan-300">
                                {l.window > 0 ? Math.round(l.window / 1024) + "K" : "未声明"}
                              </span>
                              {isLine && <span className="text-micro text-emerald-400">← 当前生效</span>}
                            </div>
                          )
                        })}
                      </div>
                    )}
                    <div className="mt-1 text-slate-400">
                      优先级：<b className="text-slate-100">面板/接口的运行时覆盖</b>（你在滑块上调的值，进程内生效）
                      &gt; <b className="text-slate-100">本会话主线的默认值</b>（line:…，重启后回到它） &gt;
                      内置默认 131,072。切换主线时不会覆盖你手调过的值。
                    </div>
                    <div className="mt-1 text-micro text-slate-500">
                      改主线默认：分身与带走 → 组装台 → 主线模板（列表里有「窗口 …」徽章、编辑区有 context_window_tokens 字段）；改本机当前值：用上面的滑块。
                    </div>
                  </div>
                </ModalBase>
              )}

              {/* 【2026-11-29 摘要版本历史】左边版本列表（新→旧）、右边选中版本的全文。
                  数据来自 GET /api/context/summary-versions：列表只给 preview，正文按 ?version=N 取；
                  没留存就如实写"未留存"，不拿当前摘要冒充历史。 */}
              {versionsOpen && (
                <ModalBase
                  open
                  onClose={() => setVersionsOpen(false)}
                  title="摘要版本历史"
                  header={<span className="flex items-center gap-1.5"><History size={11} className="text-primary" /> 摘要版本历史（每次落盘一份快照）</span>}
                  width="max-w-4xl"
                  scrollable
                  closeButton
                  bodyClassName="space-y-2"
                >
                  {versionsErr ? (
                    <div className="text-caption text-red-400">读取失败：{versionsErr}</div>
                  ) : !versions ? (
                    <Loading text="加载摘要版本…" />
                  ) : (
                    <>
                      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-micro text-slate-500">
                        <span>当前摘要 <span className="font-mono text-slate-300">v{versions.current_version ?? 0}</span></span>
                        <span>留存 <span className="font-mono text-slate-300">{versions.stored ?? 0}</span> / {versions.max_versions ?? 20} 个版本</span>
                        <span>{versions.summary_scope === 'global' ? '全局摘要（未按会话分家）' : `会话 ${versions.session_id ?? ''}`}</span>
                        {(versions.versions ?? []).length >= 2 && (
                          <span className="flex items-center gap-1" data-testid="summary-chars-trend">
                            <svg viewBox="0 0 100 28" className="h-4 w-24" role="img" aria-label="各版本摘要字数趋势">
                              <polyline
                                fill="none"
                                strokeWidth="1.5"
                                className="stroke-cyan-400"
                                points={sparkPoints(versions.versions ?? []).map((pt) => pt.x + ',' + pt.y).join(' ')}
                              />
                              {sparkPoints(versions.versions ?? []).map((pt) => (
                                <circle key={pt.version} cx={pt.x} cy={pt.y} r="1.6" className="fill-cyan-300" />
                              ))}
                            </svg>
                            <span>字数趋势（旧→新）</span>
                          </span>
                        )}
                        <span className="flex items-center gap-1" data-testid="summary-diff-controls">
                          对比
                          <Select
                            size="xs"
                            className="w-16"
                            aria-label="对比基准版本"
                            placeholder="从"
                            value={diffFrom}
                            onChange={setDiffFrom}
                            options={(versions.versions ?? []).map((v) => ({ value: String(v.version), label: 'v' + v.version }))}
                          />
                          <span>→</span>
                          <Select
                            size="xs"
                            className="w-16"
                            aria-label="对比目标版本"
                            placeholder="到"
                            value={diffTo}
                            onChange={setDiffTo}
                            options={(versions.versions ?? []).map((v) => ({ value: String(v.version), label: 'v' + v.version }))}
                          />
                          <Button
                            size="xs"
                            variant="ghost"
                            disabled={!diffFrom || !diffTo || diffFrom === diffTo}
                            onClick={() => loadDiff(Number(diffFrom), Number(diffTo))}
                            data-testid="summary-diff-run"
                          >
                            对比
                          </Button>
                        </span>
                      </div>
                      {(versions.versions ?? []).length === 0 ? (
                        <div className="text-caption text-slate-500" data-testid="summary-versions-empty">
                          — 还没有留存版本：本功能上线后第一次压缩才会开始记录（更早的版本没有快照，不补造）。
                        </div>
                      ) : (
                        <div className="grid gap-2 sm:grid-cols-[250px_1fr]">
                          <div className="max-h-[55vh] space-y-0.5 overflow-y-auto pr-1" aria-label="版本列表">
                            {(versions.versions ?? []).map((v) => {
                              const selected = versionAsked === v.version
                              return (
                                <Button
                                  key={v.version}
                                  variant="ghost"
                                  size="xs"
                                  className={`w-full justify-start ${selected ? 'bg-slate-800' : ''}`}
                                  onClick={() => loadVersion(v.version)}
                                  aria-pressed={selected}
                                  title={v.preview || `v${v.version}`}
                                  data-testid={`summary-version-${v.version}`}
                                >
                                  <span className="flex w-full items-baseline justify-between gap-2">
                                    <span className="font-mono text-slate-200">v{v.version}</span>
                                    <span className="text-micro text-slate-500">{relTime(v.ts)}</span>
                                    <span className="font-mono text-micro text-slate-400">
                                      {fmt(v.chars)} 字
                                      {v.delta_chars != null && v.delta_chars !== 0
                                        ? ` (${v.delta_chars > 0 ? '+' : ''}${v.delta_chars})`
                                        : ''}
                                    </span>
                                  </span>
                                </Button>
                              )
                            })}
                          </div>
                          <div className="rounded-lg border border-slate-800 bg-slate-900 px-2.5 py-2 text-caption" data-testid="summary-version-detail">
                            {versionDetail ? (
                              <>
                                <div className="mb-1 flex flex-wrap items-center justify-between gap-2 text-micro text-slate-500">
                                  <span>
                                    v{versionDetail.version} · {relTime(versionDetail.ts)} · {fmt(versionDetail.chars)} 字
                                    {versionDetail.messages != null ? ` · ${versionDetail.messages} 条` : ''}
                                    {' · '}
                                    {versionDetail.source === 'manual_edit'
                                      ? '手工编辑'
                                      : versionDetail.trigger === 'manual' ? '手动压缩' : '自动压缩'}
                                  </span>
                                  {versionDetail.truncated && <span className="text-amber-400">已截断显示</span>}
                                  {versionDetail.version !== (versions.current_version ?? 0) && (
                                    restoreArmed === versionDetail.version ? (
                                      <span className="flex items-center gap-1">
                                        <Button
                                          size="xs"
                                          variant="ghost"
                                          className="text-amber-400"
                                          loading={restoreBusy}
                                          onClick={() => { void restoreVersion(versionDetail.version) }}
                                          data-testid="summary-restore-confirm"
                                          hint="确认把该历史摘要恢复为当前生效摘要；会替换当前摘要，完成后可在版本列表查看"
                                        >
                                          确认恢复 v{versionDetail.version}
                                        </Button>
                                        <Button size="xs" variant="ghost" onClick={() => setRestoreArmed(null)}>
                                          取消
                                        </Button>
                                      </span>
                                    ) : (
                                      <Button
                                        size="xs"
                                        variant="ghost"
                                        onClick={() => setRestoreArmed(versionDetail.version)}
                                        data-testid="summary-restore-arm"
                                      >
                                        恢复为当前摘要
                                      </Button>
                                    )
                                  )}
                                </div>
                                <div className="max-h-[45vh] overflow-y-auto whitespace-pre-wrap leading-relaxed text-slate-300">
                                  {versionDetail.text || '（该版本正文为空）'}
                                </div>
                              </>
                            ) : versionLoading ? (
                              <div className="text-slate-500">读取中…</div>
                            ) : versionAsked != null ? (
                              <div className="text-slate-500" data-testid="summary-version-missing">
                                v{versionAsked} 没有留存正文 —— 历史只从本功能上线后的写入开始，更早的版本没有快照。
                              </div>
                            ) : (
                              <div className="text-slate-500">选左边一个版本看当次摘要全文。</div>
                            )}
                          </div>
                        </div>
                      )}
                      {diffAsked && (
                        <div className="rounded-lg border border-slate-800 bg-slate-900 px-2.5 py-2 text-caption" data-testid="summary-diff">
                          <div className="mb-1 flex flex-wrap items-center justify-between gap-2 text-micro text-slate-500">
                            <span>
                              对比 v{diffAsked.from} → v{diffAsked.to}
                              {diffPayload?.available
                                ? ' · +' + (diffPayload.added ?? 0) + ' / −' + (diffPayload.removed ?? 0)
                                : ''}
                              {diffPayload?.truncated ? ' · 差异过多，已截断' : ''}
                            </span>
                            <Button
                              size="xs"
                              variant="ghost"
                              onClick={() => { setDiffAsked(null); setDiffPayload(null) }}
                            >
                              关闭对比
                            </Button>
                          </div>
                          {diffLoading ? (
                            <div className="text-slate-500">对比中…</div>
                          ) : !diffPayload || !diffPayload.available ? (
                            <div className="text-slate-500" data-testid="summary-diff-missing">
                              {diffPayload?.missing?.length
                                ? 'v' + diffPayload.missing[0].version + ' 没有留存正文，无法对比（历史只从快照功能上线后开始）。'
                                : '对比读不到版本正文。'}
                            </div>
                          ) : (diffPayload.lines ?? []).length === 0 ? (
                            <div className="text-slate-500" data-testid="summary-diff-same">两版相同。</div>
                          ) : (
                            <div className="max-h-[40vh] overflow-y-auto font-mono text-micro leading-relaxed">
                              {(diffPayload.lines ?? []).map((line, idx) => (
                                <div
                                  key={idx + '-' + line.kind}
                                  className={
                                    line.kind === 'add' ? 'text-emerald-300'
                                      : line.kind === 'del' ? 'text-red-300'
                                        : line.kind === 'gap' ? 'italic text-slate-600'
                                          : 'text-slate-500'
                                  }
                                >
                                  {line.kind === 'gap'
                                    ? line.text
                                    : (line.kind === 'add' ? '+ ' : line.kind === 'del' ? '- ' : '  ') + line.text}
                                </div>
                              ))}
                            </div>
                          )}
                        </div>
                      )}
                      <div className="text-micro leading-relaxed text-slate-600">
                        {versions.note}
                        {versions.summary_scope === 'global'
                          ? ' 摘要未按会话分家（CP_SESSION_SUMMARY_SCOPED 关）⇒ 这份历史是全局摘要的，不是本会话专用。'
                          : ''}
                      </div>
                    </>
                  )}
                </ModalBase>
              )}

              {/* 【2026-12-15 Owner】上下文组装 / 管理 / 控制设计文档（多放几篇 + 详细说明）。
                  可折叠、放最下面（默认收起）；链接不在浏览器新标签跳走，而是「在右坞打开」——
                  右坞切到文档 Tab 并用 Markdown 渲染（与 DSH 的文档打开方式一致）。 */}
              <div
                className="rounded-lg border border-slate-800 bg-slate-900 px-2.5 py-2 text-caption"
                data-testid="context-design-docs"
              >
                <RowButton
                  bare
                  data-testid="context-design-docs-toggle"
                  aria-expanded={docsOpen}
                  aria-label={docsOpen ? '收起设计文档' : '展开设计文档'}
                  onClick={() => setDocsOpen((v) => !v)}
                  className="w-full justify-between rounded-control border border-slate-800 bg-slate-900 px-2 py-1 text-micro"
                  trailing={(
                    <span className="flex items-center gap-1.5 text-micro text-slate-500">
                      {CONTEXT_DESIGN_DOCS.length} 篇 · {docsOpen ? '收起' : '展开'}
                      <ChevronDown size={11} className={`transition-transform ${docsOpen ? 'rotate-180' : ''}`} />
                    </span>
                  )}
                >
                  <span className="flex items-center gap-1.5 text-micro font-medium text-cyan-300">
                    <BookOpen size={11} /> 设计文档 · 上下文的组装 / 管理 / 控制
                  </span>
                </RowButton>
                {docsOpen && (
                  <>
                    <div className="mt-1.5 grid gap-2 sm:grid-cols-2">
                      {CONTEXT_DESIGN_DOCS.map((doc) => (
                        <div
                          key={doc.path}
                          className="flex flex-col rounded-md border border-slate-800 bg-slate-950 px-2.5 py-2"
                          data-testid={`context-doc-${doc.path}`}
                        >
                          <div className="mb-0.5 flex items-start gap-1.5">
                            <span className="text-caption font-medium text-slate-200">{doc.title}</span>
                            <span className="ml-auto shrink-0 rounded-sm border border-slate-700 px-1 text-micro text-slate-500">
                              {doc.tag}
                            </span>
                          </div>
                          <p className="mb-1 text-micro leading-relaxed text-slate-400">{doc.summary}</p>
                          <ul className="mb-1.5 list-disc space-y-0.5 pl-4 text-micro leading-relaxed text-slate-500">
                            {doc.points.map((point) => (
                              <li key={point}>{point}</li>
                            ))}
                          </ul>
                          <div className="mt-auto">
                            <Button
                              type="button"
                              size="xs"
                              variant="default"
                              onClick={() => openDocInDock(doc.path)}
                              aria-label={`在右坞打开文档：${doc.title}`}
                              hint={`在右坞打开《${doc.title}》（${doc.path}）`}
                            >
                              <BookOpen size={11} /> 在右坞打开
                            </Button>
                          </div>
                        </div>
                      ))}
                    </div>
                    <div className="mt-1.5 text-micro leading-relaxed text-slate-500">
                      这些文档是上下文重构的「事实 → 差距 → 设计 → 实施 → 验证」全链路记录；
                      右坞文档查看器按文件路径只读打开，不修改原文（同 DSH 的右侧文档预览）。
                    </div>
                  </>
                )}
              </div>

            </>
          )}
        </div>
      )}
    </div>
  )
}
