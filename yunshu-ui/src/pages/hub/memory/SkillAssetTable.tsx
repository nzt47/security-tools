/**
 * SkillAssessManager —— 技能资产「评审-评估」全生命周期管理（skills-mgmt）
 * ------------------------------------------------------------------
 * 满足：安装 / 创建 / 修改 / 删除 全生命周期 + 自动验证评估流程：
 *   - 新建 / 外来安装 / 修改后，后端自动执行扩展评估（权限/攻击面/数据合规 +
 *     兼容性：原生冲突/操作重叠/资源竞争/交互冲突/重复建议）；本组件直接呈现
 *     评估结论（review verdict + 安全/质量/兼容分数 + findings）。
 *   - 动作：外来安装(source)、评审-评估(assess)、批量审核、全量自动评审-评估(run-all)、
 *     启停、发布（发布门禁=PASSED）、删除。新建统一走「能力获取 → 粘贴文本」。
 * 说明：与上方「运行时注入启停」表互补——这里是资产库（skills-mgmt 数据），
 * 通过（发布+启用）的资产会进入运行时能力集（上下文注入层消费）。
 */
import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  ChevronDown, ChevronRight, Copy, Download, FilePlus, Filter, Folder, Lightbulb, Loader2, Layers,
  RefreshCw, Rocket, ScrollText, ShieldCheck, Trash2, Wrench, X, Zap,
} from 'lucide-react'
import { Button, CallabilityBadge, Checkbox, hubGet, hubPost, Input, ModalBase, Notice, RowButton, Select, Switch, Textarea } from '../components/ui'
import { authHeader, getApiToken } from '../../../lib/apiToken'
import ClassIcon from './class-icon'
import SkillDetailDrawer from './skill-detail-drawer'
import MergeDuplicatesModal from './merge-duplicates-modal'
import InstalledExtensions from '../extensions/installed-extensions'
import { fetchCapabilityManifest, indexCallability, type CallabilityInfo } from '@/lib/callability'
import { getEnvelope } from '@/api/envelope'
import DescriptionCell from '@/components/DescriptionCell'
// 列宽拖动的**唯一实现**（2026-11-08：工具集/工作流也用它，三张表同口径）
import ColResizer from '@/components/ColResizer'
import { useResizableColumns } from '@/lib/tableCols'
import { TABLE_BTN, TABLE_BTN_INFO, TABLE_BTN_DANGER } from '@/lib/tableActions'

import {
  SKILLS,
  SKILLS_CLASSIFY_RUN_AUTO,
  SKILLS_MGMT,
  SKILLS_MGMT_BACKFILL,
  SKILLS_TOGGLE,
  SKILLS_MGMT_ASSESS_EVENTS,
  SKILLS_MGMT_ASSESS_FEED,
  SKILLS_MGMT_ASSESS_RUN_ALL,
  SKILLS_MGMT_CONFLICTS_APPLY,
  SKILLS_MGMT_CONFLICTS_DECISIONS,
  SKILLS_MGMT_CONFLICTS_PLAN,
  SKILLS_MGMT_CONFLICTS_UNDO,
  SKILLS_MGMT_ASSESS_STREAM,
  SKILLS_MGMT_CLASSES,
  SKILLS_MGMT_CLASSES_DELETE,
  SKILLS_MGMT_CLASSES_MOVE,
  SKILLS_MGMT_CLASSES_RENAME,
  SKILLS_MGMT_CLASSES_RUN_AUTO,
  SKILLS_MGMT_REVIEW_AUDIT,
  SKILLS_MGMT_REVIEW_BATCH,
  SKILLS_MGMT_USAGE_STATS,
  skillAssess,
  skillById,
  skillFixAuto,
  skillOptimize,
  skillPublish,
  skillMaterialize,
  skillRedraft,
  skillRedraftApply,
  skillSlash,
  skillSuggestFix,
  skillToggle,
  skillVersions,
  skillVersionsBump,
  skillVersionsRollback,
} from '@/api/endpoints';

// 【2026-11-08】按钮形状与颜色改为三张表共用常量（工具集/工作流同步换成这一份）：
// 形状只有一处定义，颜色表达语义（中性/主动作/信息/破坏性）。别名仅为减少本文件改动面。
const BTN = TABLE_BTN

// ── 列宽（可拖动）+ 说明全文弹窗 ──────────────────────────────────────
// 中文说明长短差异极大（有的 20 字、有的 400 字），固定列宽要么截断要么把表撑爆；
// 这里给「技能 / 说明 / 徽章 / 操作」四个内容列加拖动手柄，宽度存 localStorage。
type ColKey = 'name' | 'desc' | 'badges' | 'status' | 'review' | 'score' | 'usage' | 'ops'
const DEFAULT_COLS: Record<ColKey, number> = {
  name: 260, desc: 340, badges: 220, status: 88, review: 88, score: 92, usage: 112, ops: 320,
}
const COL_STORE = 'yunshu.skills.table.cols.v1'

interface Finding { severity: string; category: string; code: string; message: string; location?: string }
interface ReviewLike {
  status?: string; score?: number; security_score?: number; quality_score?: number
  compatibility_score?: number; duplicate_score?: number; review_verdict?: string
  auto_assessed?: boolean; summary?: string; findings?: Finding[]
}
interface SkillItem {
  id: string; name: string; description?: string; description_zh?: string; status?: string; enabled?: boolean
  content_type?: string; category?: string; version?: string; review?: ReviewLike
  tags?: string[]; is_sensitive?: boolean; isolation_strategy?: string; source?: string
  class_name?: string; class_auto?: boolean; runtime_only?: boolean; callability?: CallabilityInfo
  /** 已有文件轨（data/skills_repo/<id>/skill.md）：为 true 时「生成文件轨」应置灰 */
  has_file_track?: boolean
  /** 有可执行脚本（data/skills_repo/<id>/scripts/*.py）：为 false 时「执行」是**不适用**，不是 0 */
  has_scripts?: boolean
}

/** 文件轨补登记：dry-run 返回候选，确认后返回 created/skipped */
interface BackfillCandidate {
  id: string; name?: string; description?: string; source?: string; category?: string; has_scripts?: boolean
}
interface BackfillResult {
  dry_run?: boolean
  candidates?: BackfillCandidate[]
  created?: { id: string; name?: string; status?: string; scripts?: number }[]
  skipped?: { id: string; error?: string }[]
}

interface RuntimeSkill {
  id: string; name: string; enabled?: boolean; description?: string; description_zh?: string
  class_name?: string; class_auto?: boolean
}

/** 近 7 日使用台账（/api/skills-mgmt/usage/stats） */
interface UsageRow {
  hits?: number; loads?: number; execs?: number; exec_ok?: number; exec_fail?: number
  /** 注入类加载（命中后真正进上下文的次数）；`loads` 含「人点开详情读一眼」 */
  loads_inject?: number
  /** 身份技能常驻注入次数（情感表达/语音交互等按启用随每次 LLM 调用进系统提示词；计入 loads_inject） */
  loads_identity?: number
  last_used_at?: string
}
interface UsageStatsResp { ok?: boolean; error?: string; days?: number; skills?: Record<string, UsageRow>; totals?: Record<string, number> }

/** 「仅运行时·无资产记录」的成因说明（悬停可见，避免用户以为是坏数据） */
const RUNTIME_ONLY_TIP = '该技能只存在于运行时注册表 / 文件轨（data/skills_repo/<id>/skill.md），未登记进技能资产库（skills_mgmt）：'
  + '所以没有评审、版本、发布记录，也不会被资产库的发布门禁约束；启停走 /api/skills/toggle。'

const SEV: Record<string, string> = {
  critical: 'bg-red-500/15 text-red-400 border-red-800',
  error: 'bg-orange-500/15 text-orange-400 border-orange-800',
  warn: 'bg-amber-500/15 text-amber-400 border-amber-800',
  info: 'bg-slate-500/15 text-slate-400 border-slate-700',
}
const chip = (txt: string, cls: string, title?: string) => (
  <span title={title} className={`inline-flex items-center whitespace-nowrap rounded-full border px-1.5 py-0.5 text-micro ${cls}`}>{txt}</span>
)
/** 状态 → 中文（此前直接把英文枚举名当徽章文案，用户看不出「发布」到底有没有发生） */
const STATUS_ZH: Record<string, string> = {
  published: '已发布', approved: '已通过（未发布）', pending_review: '待评审',
  rejected: '已驳回', draft: '草稿', archived: '已归档', runtime_only: '仅运行时',
}
const statusChip = (s?: string) => chip(
  s ? (STATUS_ZH[s] ?? s) : '-',
  s === 'published' ? 'bg-emerald-500/15 text-emerald-400 border-emerald-800'
    : s === 'approved' ? 'bg-cyan-500/15 text-cyan-400 border-cyan-800'
      : s === 'pending_review' ? 'bg-amber-500/15 text-amber-400 border-amber-800'
        : s === 'rejected' ? 'bg-red-500/15 text-red-400 border-red-800'
          : 'bg-slate-500/15 text-slate-400 border-slate-700',
  s === 'published' ? '已发布：过了评审闸门、进入放行队列终态'
    : s === 'approved' ? '已通过评审但未发布（仍会被注入，区别只在治理状态）'
      : undefined,
)

export default function SkillAssessManager() {
  const [items, setItems] = useState<SkillItem[]>([])
  /** 两个数据源的条数（统一表 = 运行时 ∪ 资产，仅运行时 = 差集），显示在表头便于对账 */
  const [counts, setCounts] = useState<{ runtime: number; assets: number }>({ runtime: 0, assets: 0 })
  // 近 7 日使用台账（命中/加载/执行），由 loader/executor 写入
  const [usage, setUsage] = useState<UsageStatsResp | null>(null)
  const [callability, setCallability] = useState<Record<string, CallabilityInfo>>({})
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState('')
  const [expanded, setExpanded] = useState<Record<string, boolean>>({})
  const [publishTarget, setPublishTarget] = useState<SkillItem | null>(null)
  const [adviceTarget, setAdviceTarget] = useState<SkillItem | null>(null)
  const [versionsTarget, setVersionsTarget] = useState<SkillItem | null>(null)
  const [redraftTarget, setRedraftTarget] = useState<SkillItem | null>(null)
  const [feedOpen, setFeedOpen] = useState(false)
  const [conflictOpen, setConflictOpen] = useState(false)
  const [mergeTarget, setMergeTarget] = useState<SkillItem | null>(null)
  const [cmdTarget, setCmdTarget] = useState<SkillItem | null>(null)
  /** 详情抽屉的目标（运行 / 脚本 / 参数统计 / 反馈 / 重复 五件事都在抽屉里做） */
  const [detailTarget, setDetailTarget] = useState<SkillItem | null>(null)
  /** 文件轨补登记弹窗：null=关闭；loading 时按钮转圈；data 为 dry-run 候选 */
  const [backfill, setBackfill] = useState<{ loading: boolean; error: string; data: BackfillResult | null } | null>(null)
  interface AssessmentEv { ts?: string; kind?: string; skill_id?: string; verdict?: string; summary?: string }
  const [events, setEvents] = useState<AssessmentEv[]>([])
  const loadEvents = useCallback(async () => {
    try {
      const r = await hubGet<{ records?: AssessmentEv[] }>(`${SKILLS_MGMT_ASSESS_EVENTS}?limit=10`)
      const recs = Array.isArray(r.records) ? r.records : []
      setEvents(recs)
      const mx = recs.reduce<string>((a, e) => (e.ts && e.ts > a ? e.ts : a), '')
      if (mx) sinceRef.current = mx
    } catch { /* 事件源不可用时不打扰 */ }
  }, [])
  useEffect(() => { void loadEvents() }, [loadEvents])

  // ── 评估动态：未读角标 + 轮询 + 原生通知 ──
  const [lastSeen, setLastSeen] = useState<string>(() => {
    // 兼容旧键（≤1 minor）：yunshu:digest:last-seen 为更名前键名（评审语义）
    try { return localStorage.getItem('yunshu:assess:last-seen') ?? localStorage.getItem('yunshu:digest:last-seen') ?? '' } catch { return '' }
  })
  const lastSeenRef = useRef(lastSeen)
  useEffect(() => { lastSeenRef.current = lastSeen }, [lastSeen])
  const sinceRef = useRef('')
  const unread = events.filter((e) => e.ts && (!lastSeen || e.ts > lastSeen)).length

  // 实时推送：assess/stream 长轮询（服务端 hold 至多 20s，有新事件立即返回）
  useEffect(() => {
    let alive = true
    const poll = async () => {
      let delay = 3000
      try {
        const q = sinceRef.current ? `?since=${encodeURIComponent(sinceRef.current)}&timeout_sec=20` : ''
        const ctrl = new AbortController()
        const tmr = setTimeout(() => ctrl.abort(), 30000)
        // 【2026-10-12 修】本端点带 @require_token（routes_skills_mgmt.py:665），
        // 裸 fetch 不带 Authorization ⇒ 本部署 enforce_all 下被拒 187 次（工作台日志）。
        // 同文件 281 行的 DELETE 早已带 authHeader，这里此前漏了。
        const res = await fetch(`${SKILLS_MGMT_ASSESS_STREAM}${q}`, {
          signal: ctrl.signal,
          headers: authHeader(),
        })
        clearTimeout(tmr)
        if (res.ok) {
          const d = (await res.json()) as { records?: AssessmentEv[] }
          const recs = Array.isArray(d.records) ? d.records : []
          if (recs.length > 0) {
            setEvents((prev) => {
              const seen = new Set(prev.map((x) => `${x.ts ?? ''}|${x.skill_id ?? ''}`))
              const add = recs.filter((x) => !seen.has(`${x.ts ?? ''}|${x.skill_id ?? ''}`))
              return [...prev, ...add].slice(-40)
            })
            sinceRef.current = recs[recs.length - 1].ts ?? sinceRef.current
            delay = 400
          } else {
            delay = 300 // 超时空返回 → 立即续连
          }
        } else {
          throw new Error(`HTTP ${res.status}`)
        }
      } catch { delay = 3000 } finally { if (alive) setTimeout(() => void poll(), delay) }
    }
    void poll()
    return () => { alive = false }
  }, [])

  useEffect(() => {
    try {
      if (typeof Notification === 'undefined') return
      const unseen = events.filter((e) => e.ts && e.ts > lastSeenRef.current)
      if (unseen.length === 0) return
      const target = unseen[unseen.length - 1]
      if (Notification.permission === 'granted') {
        new Notification('云枢 · 技能评审-评估', {
          body: `${target.skill_id ?? ''}：${target.verdict === 'block' ? '存在阻断项，需人工复核' : target.verdict === 'ok' ? '评估通过' : '评估完成'}${target.summary ? ` · ${target.summary.slice(0, 60)}` : ''}`,
        })
      }
    } catch { /* 无通知能力/被拒时静默 */ }
  }, [events])

  const markEventsSeen = () => {
    const mx = events.reduce<string>((a, e) => (e.ts && e.ts > a ? e.ts : a), '')
    setLastSeen(mx)
    try { localStorage.setItem('yunshu:assess:last-seen', mx) } catch { /* ignore */ }
  }

  /** 导出总览 CSV：审计（人工复核）+ 评估动态（评估事件）合并 */
  const exportOverview = async () => {
    try {
      const [a, e] = await Promise.all([
        hubGet<{ records?: { ts?: string; event?: string; skill_id?: string; actor?: string; reason?: string }[]; total?: number }>(`${SKILLS_MGMT_REVIEW_AUDIT}?limit=500`),
        hubGet<{ records?: AssessmentEv[] }>(`${SKILLS_MGMT_ASSESS_EVENTS}?limit=200`),
      ])
      const esc = (s?: string) => `"${String(s ?? '').replace(/"/g, '""')}"`
      const rows: string[] = []
      rows.push(['type', 'ts', 'skill_id', 'actor/verdict', 'detail'].join(','))
      for (const r of a.records ?? []) rows.push(['audit', r.ts, r.skill_id, r.actor, r.reason].map(esc).join(','))
      for (const r of e.records ?? []) rows.push(['assess', r.ts, r.skill_id, r.verdict, r.summary].map(esc).join(','))
      const blob = new Blob([`\uFEFF${rows.join('\n')}`], { type: 'text/csv;charset=utf-8' })
      const el = document.createElement('a')
      el.href = URL.createObjectURL(blob)
      el.download = `skills-assess-overview-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-')}.csv`
      el.click()
      URL.revokeObjectURL(el.href)
      // 审计上限 500：被截断时如实说（真 total 由后端给，不再拿本页条数冒充）
      const auditTotal = typeof a.total === 'number' ? a.total : (a.records?.length ?? 0)
      if (auditTotal > (a.records?.length ?? 0)) {
        setMsg(`已导出：审计仅含最近 ${a.records?.length ?? 0} 条（共 ${auditTotal} 条，单次上限 500）`)
      }
    } catch (err) {
      setMsg(`导出总览失败：${err instanceof Error ? err.message : String(err)}`)
    }
  }

  // 【2026-10-19 · 队列去重；2026-10-22 维护 Tab 退役】「外部导入 · 待放行」不在本页重复实现：
  // 队列 + 审核 + 批量放行 + 驳回 统一在「吞噬 · 转化评审」（同一份 GET /api/skills-mgmt/queue）。
  // 本页只保留统一表（运行时 + 资产）与单技能生命周期（评估/评审/发布/删除）。
  const load = useCallback(async () => {
    setError('')
    try {
      const [assetR, runtimeR, manifestR, usageR] = await Promise.allSettled([
        hubGet<{ items?: SkillItem[] }>(SKILLS_MGMT),
        getEnvelope<{ installed?: RuntimeSkill[]; available?: RuntimeSkill[] }>(SKILLS),
        fetchCapabilityManifest(),
        hubGet<UsageStatsResp>(`${SKILLS_MGMT_USAGE_STATS}?days=7`),
      ])
      const assets = assetR.status === 'fulfilled' && Array.isArray(assetR.value?.items)
        ? assetR.value.items : []
      const runtime = runtimeR.status === 'fulfilled'
        ? (runtimeR.value?.installed?.length ? runtimeR.value.installed : (runtimeR.value?.available ?? []))
        : []
      const rmap = new Map(runtime.map((r) => [r.id, r]))
      const assetIds = new Set(assets.map((a) => a.id))
      const merged: SkillItem[] = assets.map((a) => {
        const r = rmap.get(a.id)
        return {
          ...a,
          description_zh: a.description_zh ?? r?.description_zh,
          class_name: r?.class_name,
          class_auto: r?.class_auto,
          enabled: r?.enabled ?? a.enabled,
        }
      })
      for (const r of runtime) {
        if (assetIds.has(r.id)) continue
        merged.push({
          id: r.id, name: r.name, description: r.description, description_zh: r.description_zh,
          enabled: r.enabled, status: 'runtime_only', runtime_only: true,
          class_name: r.class_name, class_auto: r.class_auto,
        })
      }
      setItems(merged)
      setCounts({ runtime: runtime.length, assets: assets.length })
      if (manifestR.status === 'fulfilled') {
        setCallability(indexCallability(manifestR.value?.runtime_skills, manifestR.value?.manifest?.skills))
      }
      if (usageR.status === 'fulfilled') setUsage(usageR.value ?? null)
    } catch (e) {
      setError(`技能资产加载失败：${e instanceof Error ? e.message : String(e)}`)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { void load() }, [load])

  const act = async (label: string, fn: () => Promise<unknown>) => {
    setBusy(label); setError(''); setMsg('')
    try {
      const r = (await fn()) as { ok?: boolean; error?: string } | undefined
      if (r && r.ok === false && r.error) setMsg(`操作未完成：${r.error}`)
      else setMsg(`${label} 完成`)
      await load()
    } catch (e) {
      const m = e instanceof Error ? e.message : String(e)
      setMsg(`${label} 失败：${m}`)
    } finally { setBusy(''); void loadEvents() }
  }

  const assessOne = (id: string) => act('评审-评估', () => hubPost(skillAssess(id)))
  /**
   * 全量自动评审-评估：只评估**尚无记录**的技能（已有记录不重跑，避免覆盖人工结论）。
   * 旧实现只说「完成」，而实际常常是 0 个 —— 用户看到的就是「按钮没反应」。
   */
  const runAll = async () => {
    setBusy('全量自动评审-评估'); setError(''); setMsg('')
    try {
      const r = await hubPost<{ ok?: boolean; total?: number; assessed?: number; blocked?: number; skipped?: number; error?: string }>(SKILLS_MGMT_ASSESS_RUN_ALL)
      if (r?.ok === false) setMsg(`全量自动评审-评估未完成：${r.error || '接口返回失败'}`)
      else if ((r?.assessed ?? 0) === 0)
        setMsg(`全量自动评审-评估完成：${r?.total ?? 0} 个技能都已有评估记录，本次 0 个需要评估（已有记录不重跑，避免覆盖人工结论）`)
      else
        setMsg(`全量自动评审-评估完成：本次评估 ${r?.assessed ?? 0} 个，已有记录跳过 ${r?.skipped ?? 0} 个，共 ${r?.total ?? 0} 个${(r?.blocked ?? 0) > 0 ? `（其中 ${r.blocked} 个存在阻断项）` : ''}`)
      await load()
    } catch (e) {
      const m = e instanceof Error ? e.message : String(e)
      setMsg(`全量自动评审-评估失败：${m}`)
    } finally { setBusy(''); void loadEvents() }
  }
  const batchReview = () => act('批量审核', () => hubPost(SKILLS_MGMT_REVIEW_BATCH))
  /** 发布（先经「人工复核」弹窗确认；未通过评审时须填原因强制发布并写入审计） */
  const confirmPublish = (it: SkillItem, reason?: string) => {
    setPublishTarget(null)
    const needsReason = it.review?.status !== 'passed' || it.review?.review_verdict === 'block'
    void act('发布', () =>
      needsReason
        ? hubPost(`${skillPublish(it.id)}?force=1&reason=${encodeURIComponent(reason || 'manual_review_passed')}`)
        : hubPost(skillPublish(it.id)))
  }
  const toggle = (it: SkillItem) => act('启停', () => hubPost(skillToggle(it.id), { enabled: !it.enabled }))
  /** 仅运行时技能没有资产记录，启停走 /api/skills/toggle（不是资产库 toggle） */
  const toggleRuntime = (it: SkillItem) => act('启停', () =>
    hubPost(SKILLS_TOGGLE, { id: it.id, enabled: !it.enabled }, getApiToken()))

  /**
   * 为「只在主轨」的技能新建文件轨（skill.md）。先 dry-run 看路径，确认后才落盘。
   * 为什么要有：再定义要写 description_zh/name 到 skill.md，没有文件轨就只能 409；
   * 此前 409 让人去找「登记仅运行时技能」，而那个按钮是反方向（文件轨→主轨）。
   */
  const materializeFileTrack = async (it: SkillItem) => {
    setBusy('生成文件轨'); setError(''); setMsg('')
    try {
      const pre = await hubPost<{ ok?: boolean; path?: string; body_chars?: number; error?: string }>(
        skillMaterialize(it.id), { dry_run: true })
      if (!pre?.ok) { setMsg(`无法生成：${pre?.error || '预览失败'}`); return }
      const yes = window.confirm(
        `将为技能「${it.name || it.id}」新建文件轨：\n${pre.path}\n正文 ${pre.body_chars ?? 0} 字\n\n` +
        '只新建缺失的 skill.md，不覆盖、不改主轨。继续？')
      if (!yes) { setMsg('已取消（未写入）'); return }
      const r = await hubPost<{ ok?: boolean; path?: string; bytes?: number; error?: string }>(
        skillMaterialize(it.id), { dry_run: false })
      if (!r?.ok) { setMsg(`生成失败：${r?.error || '写入失败'}`); return }
      setMsg(`已生成文件轨：${r.path}（${r.bytes ?? 0} 字节）`)
      await load()
    } catch (e) {
      const m = e instanceof Error ? e.message : String(e)
      setMsg(`生成文件轨失败：${m}`)
    } finally { setBusy('') }
  }

  const remove = async (it: SkillItem) => {
    if (!window.confirm(`确定从资产库删除技能「${it.name || it.id}」？`)) return
    setBusy('删除'); setError(''); setMsg('')
    try {
      const r = await fetch(skillById(it.id), { method: 'DELETE', headers: authHeader() })
      const body = await r.json().catch(() => null)
      if (!r.ok) setMsg(`删除失败：${body?.error ?? `HTTP ${r.status}`}`)
      else setMsg(`已删除「${it.name || it.id}」`)
      await load()
    } catch (e) {
      setMsg(`删除失败：${e instanceof Error ? e.message : String(e)}`)
    } finally { setBusy('') }
  }

  // ── 技能自动分类（同类折叠浏览：新技能自动归类/自动新建类）──
  interface ClassGroup { name: string; count?: number; auto?: boolean; manual?: boolean; skills?: { id?: string }[] }
  /** 「移动到其它分类」下拉里的哨兵值：选它 → prompt 新类名 → classes/move 带 create:true。 */
  const NEW_CLASS_OPTION = '__new_class__'
  const [grouped, setGrouped] = useState(false)
  const [collapsedCls, setCollapsedCls] = useState<Record<string, boolean>>({})
  const [classView, setClassView] = useState<ClassGroup[] | null>(null)
  const [manualClasses, setManualClasses] = useState<string[]>([])
  const [manualMgrOpen, setManualMgrOpen] = useState(false)
  const loadClasses = useCallback(async () => {
    try {
      const r = await hubGet<{ groups?: ClassGroup[]; manual_classes?: string[] }>(SKILLS_MGMT_CLASSES)
      setClassView(Array.isArray(r.groups) ? r.groups : [])
      setManualClasses(Array.isArray(r.manual_classes) ? r.manual_classes : [])
      setError('')
    } catch (e) {
      setMsg(`分类视图加载失败：${e instanceof Error ? e.message : String(e)}`)
    }
  }, [])
  // 2026-12-20：手动分类要随时可用（原先只有点「按分类折叠」才加载 classView → 行内分类下拉看不见）。
  useEffect(() => { void loadClasses() }, [loadClasses])
  const toggleGrouped = () => {
    const next = !grouped
    setGrouped(next)
    if (next) void loadClasses()
  }
  /**
   * 一键自动归类：同时驱动**运行时**（/api/skills/classify/run-auto，覆盖 仅运行时 行）
   * 与**资产**（/api/skills-mgmt/classes/run-auto）两个命名空间 —— 统一表把两者并在一张表里，
   * 只跑一侧会留下"点了没反应"的未分类行。两侧都失败才算失败，单侧失败如实报。
   */
  const rerunAutoClassify = async () => {
    setBusy('自动分类'); setMsg(''); setError('')
    type ClassifyResult = { classified?: number; created_classes?: number }
    const [assetR, rtR] = await Promise.allSettled([
      hubPost<ClassifyResult>(SKILLS_MGMT_CLASSES_RUN_AUTO),
      hubPost<ClassifyResult>(SKILLS_CLASSIFY_RUN_AUTO),
    ])
    const part = (label: string, r: PromiseSettledResult<ClassifyResult>) =>
      r.status === 'fulfilled'
        ? `${label} ${r.value?.classified ?? 0} 项`
        : `${label} 失败（${r.reason instanceof Error ? r.reason.message : String(r.reason)}）`
    if (assetR.status === 'rejected' && rtR.status === 'rejected') {
      setMsg(`自动归类失败：${part('资产', assetR)}；${part('运行时', rtR)}`)
    } else {
      const created = (assetR.status === 'fulfilled' ? assetR.value?.created_classes ?? 0 : 0)
        + (rtR.status === 'fulfilled' ? rtR.value?.created_classes ?? 0 : 0)
      setMsg(`自动归类完成：${part('资产', assetR)} / ${part('运行时', rtR)}，自动新建类 ${created} 个。`)
    }
    await Promise.all([load(), loadClasses()])
    setBusy('')
  }

  /** 打开「登记仅运行时技能」弹窗：先 dry-run 拿候选（不写库） */
  const openBackfill = async () => {
    setBackfill({ loading: true, error: '', data: null })
    try {
      const r = await hubPost<BackfillResult & { ok?: boolean; error?: string }>(SKILLS_MGMT_BACKFILL, { dry_run: true })
      if (r?.ok === false) { setBackfill({ loading: false, error: r.error ?? '读取候选失败', data: null }); return }
      setBackfill({ loading: false, error: '', data: r })
    } catch (e) {
      setBackfill({ loading: false, error: `读取候选失败：${e instanceof Error ? e.message : String(e)}`, data: null })
    }
  }
  /** 确认登记：文件轨技能 → 资产主轨（不写 skills_repo、不改 front matter、不发布） */
  const applyBackfill = async () => {
    setBackfill((p) => (p ? { ...p, loading: true, error: '' } : p))
    try {
      const r = await hubPost<BackfillResult & { ok?: boolean; error?: string }>(SKILLS_MGMT_BACKFILL, { dry_run: false })
      if (r?.ok === false) {
        setBackfill((p) => (p ? { ...p, loading: false, error: r.error ?? '登记失败' } : p))
        return
      }
      setMsg(`已登记 ${r?.created?.length ?? 0} 条仅运行时技能为资产`
        + (r?.skipped?.length ? `，跳过 ${r.skipped.length} 条（原因见服务日志）` : '')
        + '；已自动做咨询性评估，正式评审仍需单独执行')
      setBackfill(null)
      await Promise.all([load(), loadClasses()])
    } catch (e) {
      setBackfill((p) => (p ? { ...p, loading: false, error: `登记失败：${e instanceof Error ? e.message : String(e)}` } : p))
    }
  }
  /** 行内移动技能到其它分类（人工选择；后续自动重判不再覆盖）。
   *  选「＋ 新建自定义分类…」→ prompt 输入新类名 → 调 classes/move 带 create:true。*/
  const moveClass = async (it: SkillItem, cls: string) => {
    let target = cls
    let create = false
    if (cls === NEW_CLASS_OPTION) {
      const name = (window.prompt('新建自定义分类名称（创建后会把该技能移入这个新分类）') || '').trim()
      if (!name) return
      target = name
      create = true
    }
    try {
      const r = await hubPost<{ ok?: boolean; error?: string; created_new?: boolean }>(
        SKILLS_MGMT_CLASSES_MOVE,
        create ? { skill_id: it.id, class_name: target, create: true } : { skill_id: it.id, class_name: target })
      if (r && r.ok === false) setMsg(`移动失败：${r.error}`)
      else {
        setMsg(create
          ? `已新建分类「${target}」并把「${it.name || it.id}」移入`
          : `已将「${it.name || it.id}」移至「${target}」`)
        await Promise.all([load(), loadClasses()])
      }
    } catch (e) { setMsg(`移动失败：${e instanceof Error ? e.message : String(e)}`) }
  }
  /** 重命名手动新建的分类（归类迁移由后端一并完成）。 */
  const renameManualClass = async (oldName: string) => {
    const name = (window.prompt('重命名手动分类「' + oldName + '」为：', oldName) || '').trim()
    if (!name || name === oldName) return
    try {
      const r = await hubPost<{ ok?: boolean; error?: string; moved?: number }>(
        SKILLS_MGMT_CLASSES_RENAME, { class_name: oldName, new_name: name })
      if (r && r.ok === false) setMsg('重命名失败：' + (r.error ?? ''))
      else {
        setMsg('已将分类「' + oldName + '」重命名为「' + name + '」'
          + (r?.moved ? '（迁移 ' + r.moved + ' 条归类）' : ''))
        await Promise.all([load(), loadClasses()])
      }
    } catch (e) { setMsg('重命名失败：' + (e instanceof Error ? e.message : String(e))) }
  }
  /** 删除手动新建的空分类（有技能引用时后端拒绝）。 */
  const deleteManualClass = async (name: string) => {
    if (!window.confirm('删除手动分类「' + name + '」？该分类下必须没有技能。')) return
    try {
      const r = await hubPost<{ ok?: boolean; error?: string }>(
        SKILLS_MGMT_CLASSES_DELETE, { class_name: name })
      if (r && r.ok === false) setMsg('删除失败：' + (r.error ?? ''))
      else {
        setMsg('已删除手动分类「' + name + '」')
        await Promise.all([load(), loadClasses()])
      }
    } catch (e) { setMsg('删除失败：' + (e instanceof Error ? e.message : String(e))) }
  }
  /** 可移动到的分类候选：分类视图 + 未分类 */
  const classOptions = useMemo(() => {
    const names = [...(classView ?? []).map((g) => g.name)]
    if (!names.includes('未分类')) names.push('未分类')
    return names
  }, [classView])
  /** 每个分类当前有多少技能（分类视图口径；手动分类管理弹窗据此判断能否删除）。 */
  const classCounts = useMemo(() => {
    const m = new Map<string, number>()
    for (const g of classView ?? []) m.set(g.name, g.count ?? (g.skills?.length ?? 0))
    return m
  }, [classView])
  const toggleCls = (name: string) => setCollapsedCls((p) => ({ ...p, [name]: !p[name] }))
  /** 技能 id → 分类名（分类视图为准；视图里没有 = 未分类） */
  const idCls = useMemo(() => {
    const m = new Map<string, string>()
    for (const g of classView ?? []) for (const s of g.skills ?? []) if (s?.id) m.set(s.id, g.name)
    return m
  }, [classView])
  /** 折叠视图里实际会出现的组名（分类组 + 有未分类成员时的「未分类」组） */
  const groupNames = useMemo(() => {
    const names = (classView ?? []).map((g) => g.name)
    if (items.some((it) => !idCls.has(it.id))) names.push('未分类')
    return names
  }, [classView, items, idCls])
  const allCollapsed = grouped && groupNames.length > 0 && groupNames.every((n) => collapsedCls[n])
  const foldAll = (fold: boolean) => setCollapsedCls(Object.fromEntries(groupNames.map((n) => [n, fold])))
  /** 未分类行数（运行时侧）——工具栏「一键归类未分类(N)」的 N */
  const uncCount = items.filter((it) => !it.class_name || it.class_name === '未分类').length
  const runtimeOnlyCount = items.filter((it) => it.runtime_only).length

  const toggleRow = (id: string) => setExpanded((p) => ({ ...p, [id]: !p[id] }))

  /** 点「更多」里的动作后收起菜单（<details> 不会自动关） */
  const closeRowMenu = (e: React.MouseEvent<HTMLElement>) => {
    e.currentTarget.closest('details')?.removeAttribute('open')
  }

  // ── 可拖动列宽（持久化到 localStorage；双击手柄恢复默认）──────────────
  // 状态/拖拽/持久化都在 lib/tableCols（工具集与工作流用的是同一份），这里只留列 key 的类型。
  const { cols, startDrag, reset: resetCol } = useResizableColumns(DEFAULT_COLS, COL_STORE)
  const startColDrag = (key: ColKey) => startDrag(key)
  /** 说明全文弹窗：中文说明可达 400 字，列窄时用弹窗看全文而不是把表撑开 */
  const [descTarget, setDescTarget] = useState<{ id: string; name: string; text: string } | null>(null)

  /** 资产行渲染（表格模式逐行；分类折叠模式下由分组头包裹） */
  const renderAssetRow = (it: SkillItem) => {
    const rv = it.review
    const open = !!expanded[it.id]
    // 2026-12-20：手动分类下拉不分视图 —— 不用先点「按分类折叠」也能改分类。
    let cur = '未分类'
    for (const g of classView ?? []) {
      if ((g.skills ?? []).some((s) => s?.id === it.id)) { cur = g.name; break }
    }
    return (
      <Fragment key={it.id}>
      <tr id={`skill-row-${it.id}`} className={`border-b border-slate-800/60 transition-colors hover:bg-slate-900/40 ${open ? 'bg-slate-900/60' : ''}`}>
        <td className="px-2 py-2">
          <Button aria-label={open ? '收起报告' : '展开评审-评估报告'} type="button" variant="ghost" size="icon-xs" onClick={() => toggleRow(it.id)} hint={open ? '收起报告' : '展开评审-评估报告'}>
            {open ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
          </Button>
        </td>
        <td className="px-2 py-2 align-top">
          <div className="flex min-w-0 flex-wrap items-center gap-1.5">
            <span className="truncate font-medium text-slate-200">{it.name || it.id}</span>
            {it.class_name && (
              <span className="inline-flex items-center gap-0.5 rounded-full border border-cyan-800/50 bg-cyan-500/10 px-1.5 py-0.5 text-micro text-cyan-300">
                <ClassIcon name={it.class_name} size={8} /> {it.class_name}
              </span>
            )}
            <CallabilityBadge info={it.callability ?? callability[it.id]} name={it.name || it.id} />
          </div>
          <div className="mt-0.5 truncate font-mono text-micro text-slate-600" title={`id: ${it.id}`}>{it.id}</div>
        </td>
        {/* 【2026-10-28】说明独立成列：3 行截断 + 悬浮看摘要 + 「查看全文」弹窗；不再和徽章挤一格 */}
        <td className="px-2 py-2 align-top">
          {/* 【2026-11-07】与工作流/工具表同一份组件（DescriptionCell）：三行截断 + 自动换行
              + 悬停看摘要；长说明才给「查看全文」弹窗（列宽不会被撑开） */}
          <DescriptionCell
            text={it.description_zh || it.description}
            onExpand={
              String(it.description_zh || it.description || '').trim().length > 60
                ? () => setDescTarget({
                    id: it.id,
                    name: it.name || it.id,
                    text: String(it.description_zh || it.description || '').trim(),
                  })
                : undefined
            }
          />
        </td>
        {/* 徽章列：触发条件 / 指令型·脚本型 / 敏感 / 标签 */}
        <td className="px-2 py-2 align-top">
          <div className="flex flex-wrap items-center gap-1">
            {it.runtime_only
              ? chip('仅运行时·无资产记录', 'bg-violet-500/10 text-violet-300 border-violet-800/50', RUNTIME_ONLY_TIP)
              : it.enabled && (it.status === 'published' || it.status === 'approved')
                ? chip(it.status === 'published' ? '已发布·注入生效' : '已通过·注入生效（未发布）',
                  'bg-emerald-500/10 text-emerald-400 border-emerald-800/60',
                  '运行时注入只看「启用」+ 状态属于 approved/published；发布不改注入，改的是治理状态与放行队列')
                : chip(it.enabled
                  ? `已启用·状态「${STATUS_ZH[it.status ?? ''] ?? it.status ?? '-'}」不注入`
                  : '停用·不触发',
                  'bg-slate-500/10 text-slate-400 border-slate-700',
                  '只有启用且状态为 approved/published 的技能会被注入；停用或待评审/驳回一律不注入')}
            {!it.runtime_only && chip(['python', 'javascript', 'shell', 'js'].includes(String(it.content_type ?? '').toLowerCase())
              ? '脚本型·命中后执行脚本'
              : `指令型·命中后注入提示`, 'bg-cyan-500/10 text-cyan-400 border-cyan-800/60')}
            {it.is_sensitive && chip('敏感·隔离注入', 'bg-amber-500/10 text-amber-400 border-amber-800/60')}
            {(it.tags ?? []).slice(0, 3).map((t) => <Fragment key={t}>{chip(`#${t}`, 'bg-indigo-500/10 text-indigo-300 border-indigo-800/50')}</Fragment>)}
            {(it.tags ?? []).length > 3 && <span className="text-micro text-slate-600" title={(it.tags ?? []).slice(3).join(", ")}>+{(it.tags ?? []).length - 3}</span>}
          </div>
        </td>
        <td className="px-2 py-2 align-top">
          <div className="flex flex-wrap gap-1">
            {it.runtime_only ? chip('仅运行时', 'bg-violet-500/10 text-violet-300 border-violet-800/50', RUNTIME_ONLY_TIP) : statusChip(it.status)}
            {/* 【2026-11-16 Owner 口径】启用状态是**开关**，不再是一枚「启用/停用」文字徽章 +
                动作列里再放一个同义按钮：开关本身就是状态列（审批状态是另一维，仍用 chip）。 */}
            <Switch
              size="sm"
              checked={Boolean(it.enabled)}
              disabled={busy !== ''}
              onCheckedChange={() => (it.runtime_only ? void toggleRuntime(it) : void toggle(it))}
              label={`${it.enabled ? '停用' : '启用'}技能 ${String(it.name ?? it.id)}`}
            />
          </div>
        </td>
        <td className="px-2 py-2">
          {it.runtime_only
            ? chip('无资产记录', 'bg-slate-500/10 text-slate-400 border-slate-700', RUNTIME_ONLY_TIP)
            : rv?.auto_assessed
              ? (rv.review_verdict === 'block'
                ? chip('阻断·待复核', 'bg-red-500/15 text-red-400 border-red-800')
                : chip('已自动评估', 'bg-cyan-500/10 text-cyan-400 border-cyan-800/60'))
              : chip('未评估', 'bg-slate-500/10 text-slate-400 border-slate-700')}
        </td>
        <td className="px-2 py-2 font-mono text-micro text-slate-400">
          {it.runtime_only ? '—' : `${Math.round(rv?.security_score ?? 0)}/${Math.round(rv?.quality_score ?? 0)}/${Math.round(rv?.compatibility_score ?? 0)}`}
        </td>
        {/* 近 7 日使用（来自 /api/skills-mgmt/usage/stats，台账由 loader/executor 写） */}
        <td className="px-2 py-2 align-top">
          {(() => {
            const u = usage?.skills?.[it.id]
            // 「执行」只有**真有 scripts/*.py** 的技能才是一个数（2026-11-09）：
            // 51 个文件轨技能里只有 1 个带脚本，其余把「不适用」显示成 0 =
            // 把没有的事写成"跑了 0 次"（L5：无数据不许折算成 0）。
            const execTxt = it.has_scripts ? String(u?.execs ?? 0) : '—'
            const execTip = it.has_scripts
              ? `执行 ${u?.execs ?? 0} 次（成功 ${u?.exec_ok ?? 0} / 失败 ${u?.exec_fail ?? 0}）`
              : '该技能没有 scripts/*.py：指令型技能只注入提示词，不执行代码（不适用，不是 0 次）'
            if (it.runtime_only) return <span className="text-micro text-slate-600">—</span>
            if (!u) {
              return (
                <span className="flex flex-wrap items-center gap-1">
                  {chip('未调用', 'bg-slate-500/10 text-slate-400 border-slate-700',
                    '近 7 天没有命中/加载/执行记录' + (it.has_scripts ? '' : '（该技能无脚本，执行不适用）'))}
                </span>
              )
            }
            const hits = u.hits ?? 0
            // 注入 = 命中后真正进了上下文；loads 还包含「人点开详情读一眼」
            const injected = u.loads_inject ?? 0
            // 身份技能（情感表达/语音交互等）不走语义检索，按启用随每次 LLM 调用注入（命中恒 0）
            const identity = u.loads_identity ?? 0
            const browsed = Math.max(0, (u.loads ?? 0) - injected)
            const ok = u.exec_ok ?? 0
            const bad = u.exec_fail ?? 0
            const tone = hits > 0 ? 'text-emerald-300' : (it.enabled ? 'text-amber-300' : 'text-slate-500')
            return (
              <span className="flex flex-wrap items-center gap-1"
                title={`近 7 日 命中 ${hits} · 注入（模型取用）${injected} 次`
                  + (identity > 0 ? `（其中身份技能常驻注入 ${identity} 次：情感表达/语音交互等按启用随每次 LLM 调用进系统提示词，不经语义命中，命中为 0 属正常）` : '')
                  + `${browsed ? ` · 另有 ${browsed} 次说明读取未计入（详情查看，或 2026-11-09 之前的旧记录未分源）` : ''}`
                  + ` · ${execTip}`}>
                {hits > 0
                  ? chip(`已调用·命中 ${hits}`, 'bg-emerald-500/10 text-emerald-400 border-emerald-800/60')
                  : chip(identity > 0 ? '已注入·常驻' : (injected > 0 ? '已注入·未命中' : '未调用'),
                    injected > 0 ? 'bg-amber-500/10 text-amber-300 border-amber-800/60'
                      : 'bg-slate-500/10 text-slate-400 border-slate-700')}
                <span className={`font-mono text-micro ${tone}`}>{hits}/{injected}/{execTxt}</span>
              </span>
            )
          })()}
        </td>
        <td className="w-[18rem] px-2 py-2">
          <div className="flex flex-wrap items-center gap-1">
            {it.runtime_only ? (
              <></>
            ) : (
              <>
                {classOptions.length > 0 && (
                  <Select
                    size="xs"
                    className="max-w-30"
                    value={cur}
                    onChange={(v) => void moveClass(it, v)}
                    title="人工移动到其它分类（之后自动重判不再覆盖人工选择）"
                    aria-label="移动到其它分类"
                    hidePlaceholder
                    options={[...classOptions.map((o) => ({ label: o, value: o })), { label: '＋ 新建自定义分类…', value: NEW_CLASS_OPTION }]}
                  />
                )}
                <Button type="button" variant="default" size="xs" onClick={() => setDetailTarget(it)} disabled={busy !== ''} title="详情：使用说明 / 脚本与沙箱执行 / 参数统计 / 反馈 / 重复技能">
                  <ScrollText size={11} /> 详情
                </Button>
                <Button type="button" variant="accent" size="xs" onClick={() => void assessOne(it.id)} disabled={busy !== ''} title="执行完整评审-评估（三审+扩展评估）">
                  <Zap size={11} /> 评审-评估
                </Button>
                {/* 低频动作收进「更多」：一排 10 个按钮会把行撑到 160px，且窄列换行后更难扫 */}
                <details className="inline-block">
                  <summary className={`${BTN} cursor-pointer list-none [&::-webkit-details-marker]:hidden`}
                    title="更多操作：建议 / 版本 / 再定义 / 命令">
                    <ChevronDown size={11} /> 更多
                  </summary>
                  <div className="mt-1 grid grid-cols-2 gap-1 rounded-md border border-slate-700 bg-slate-950/70 p-1">
                    <Button type="button" variant="default" size="xs" onClick={(e) => { closeRowMenu(e); setAdviceTarget(it) }} disabled={busy !== ''} title="学习/迭代建议：参数优化 + 评审改进意见">
                      <Lightbulb size={11} /> 建议
                    </Button>
                    <Button type="button" variant="default" size="xs" onClick={(e) => { closeRowMenu(e); setVersionsTarget(it) }} disabled={busy !== ''} title="版本历史：升级小/中版本、一键回滚到任意版本">
                      版本
                    </Button>
                    <Button type="button" variant="default" size="xs" onClick={(e) => { closeRowMenu(e); setRedraftTarget(it) }} disabled={busy !== ''} title="再定义：LLM/规则起草中文说明与展示名，差异预览后应用并重新评审">
                      再定义
                    </Button>
                    <Button type="button" variant="default" size="xs" onClick={(e) => { closeRowMenu(e); setCmdTarget(it) }} disabled={busy !== ''} title="斜杠命令：info/versions/execute/params 快捷操作">
                      命令
                    </Button>
                    {/* 2026-11-06：行内不再挂「合并重复…」——合并应在「发现重复」的现场发起
                        （评审-评估报告里的 findings 出口），列表里随手点等于第二个入口。 */}
                    {/* 2026-11-06：已有文件轨的行不再显示这个按钮（47/47 都有文件轨 ⇒ 永远是个灰按钮）。
                        只有「只在主轨」的运行时行才可能出现，那才是它唯一能动手的场景。 */}
                    {it.has_file_track !== true && (
                      <Button type="button" variant="default" size="xs" onClick={(e) => { closeRowMenu(e); void materializeFileTrack(it) }}
                        disabled={busy !== ''}
                        title="只在主轨的技能（没有 skill.md）：新建文件轨后才能写中文说明/展示名；已有文件轨会拒绝覆盖（409）">
                        <FilePlus size={11} /> 生成文件轨
                      </Button>
                    )}
                  </div>
                </details>
                <Button type="button" variant="accent" size="xs" onClick={() => setPublishTarget(it)}
                  disabled={busy !== '' || ['published', 'archived', 'rejected'].includes(String(it.status ?? ''))}
                  title={['published', 'archived', 'rejected'].includes(String(it.status ?? ''))
                    ? `当前状态「${STATUS_ZH[String(it.status)] ?? it.status}」不可再发布（发布是终态动作）`
                    : '发布 = 过评审闸门并置为已发布终态（未通过评审需填原因强制发布并写审计）'}>  
                  <Rocket size={11} /> {it.status === 'published' ? '已发布' : '发布'}
                </Button>
                <Button type="button" variant="danger-outline" size="xs" onClick={() => void remove(it)} disabled={busy !== ''} title="从资产库删除">
                  <Trash2 size={11} />
                </Button>
              </>
            )}
          </div>
        </td>
      </tr>
      {/* 报告必须紧跟本行（原来渲染在表格外，展开后报告飘到页尾，看不出属于哪一行） */}
      {open && (
        <tr className="bg-slate-950/40">
          <td colSpan={9} className="px-2 pb-2">
            <ReportPanel item={it} onClose={() => toggleRow(it.id)} onMerge={() => setMergeTarget(it)} />
          </td>
        </tr>
      )}
      </Fragment>
    )
  }

  /** 表体：分类折叠模式（同类分组头 + 可折叠行）或平铺模式 */
  const renderBody = () => {
    if (!grouped) return items.map(renderAssetRow)
    if (!classView) {
      return (
        <tr><td colSpan={9} className="px-2 py-4 text-caption text-slate-500">
          <Loader2 size={12} className="mr-1 inline animate-spin" /> 分类视图加载中…
        </td></tr>
      )
    }
    const out: React.ReactElement[] = []
    const pushGroup = (name: string, members: SkillItem[]) => {
      if (members.length === 0) return
      const isOpen = !collapsedCls[name]
      const g = classView.find((x) => x.name === name)
      out.push(
        <tr key={`g-${name}`} className="bg-slate-900/85">
          <td colSpan={9} className="px-1.5 py-1">
            <RowButton size="sm" onClick={() => toggleCls(name)} className="rounded-sm px-1.5 py-1 hover:bg-slate-800/60" title={isOpen ? '折叠该类' : '展开该类'} leading={<>
              {isOpen ? <ChevronDown size={13} className="shrink-0 text-slate-400" /> : <ChevronRight size={13} className="shrink-0 text-slate-400" />}
              <ClassIcon name={name} size={13} className="shrink-0 text-cyan-400" />
            </>}>
              <span className="text-caption font-medium text-slate-100">{name}</span>
              <span className="ml-2 rounded-full bg-slate-800 px-1.5 text-micro text-slate-400">{members.length}</span>
              {g?.auto && chip('自动建类', 'bg-violet-500/10 text-violet-300 border-violet-800/60')}
              {g?.manual && chip('手动建类', 'bg-cyan-500/10 text-cyan-300 border-cyan-800/60')}
            </RowButton>
          </td>
        </tr>
      )
      if (isOpen) members.forEach((m) => out.push(renderAssetRow(m)))
    }
    for (const g of classView) pushGroup(g.name, items.filter((it) => idCls.get(it.id) === g.name))
    pushGroup('未分类', items.filter((it) => !idCls.has(it.id)))
    return out
  }

  /** 动态行 → 定位资产库技能：展开该行报告并滚动到可视区（折叠模式下先展开所属类） */
  const handlePickSkill = (skillId: string) => {
    const it = items.find((x) => x.id === skillId)
    if (!it) {
      try { void navigator.clipboard?.writeText(skillId) } catch { /* 忽略 */ }
      setMsg(`技能「${skillId}」不在资产库（可能仅为运行时技能或已删除）。id 已复制，可到上方「LLM 技能」分类里查看。`)
      return
    }
    setExpanded((p) => ({ ...p, [skillId]: true }))
    if (grouped) {
      for (const g of classView ?? []) {
        if ((g.skills ?? []).some((s) => s?.id === skillId)) {
          setCollapsedCls((p) => ({ ...p, [g.name]: false }))
          break
        }
      }
    }
    setMsg(`已定位技能「${it.name || skillId}」，下方报告已展开。`)
    window.setTimeout(() => {
      document.getElementById(`skill-row-${skillId}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' })
    }, 80)
  }

  return (
    <div className="mt-5">
      <div className="mb-2 flex flex-wrap items-center gap-x-2 gap-y-1.5">
        <h3 className="flex items-center gap-1.5 text-body font-semibold text-slate-200">
          <ShieldCheck size={14} className="text-emerald-400" />
          LLM 技能 · 统一表（运行时 + 资产）
        </h3>
        <span className="text-caption text-slate-500">
          运行时技能与技能资产按 id 合并：资产行带评审/评分/版本/发布，仅运行时行标注「无资产记录」，仍可查看内容与启停
        </span>
        <span className="rounded-full border border-slate-700 px-1.5 py-0.5 font-mono text-micro text-slate-400"
          title="运行时条数来自 /api/skills，资产条数来自 /api/skills-mgmt；两者差集即「仅运行时·无资产记录」">
          运行时 {counts.runtime} · 资产 {counts.assets} · 仅运行时 {runtimeOnlyCount}
        </span>
        <div className="ml-auto flex flex-wrap items-center gap-1.5">
          {/* 2026-12-20 Owner：能力获取 → 粘贴文本（直通生成草稿）已覆盖「从文本新建」，
              且那条路有 preview / 安全体检 / 去重 / 转化评审 / 作业台账；
              技能中心不再设第二个新建入口（手写新建按钮与 CreateModal 已删）。 */}
          <Button type="button" size="xs" variant={grouped ? 'accent' : 'default'} onClick={toggleGrouped} disabled={busy !== ''}
            title="按自动分类分组，同类可折叠；新技能自动归类（不匹配时自动新建类）">
            <Layers size={12} /> {grouped ? '按分类折叠中' : '按分类折叠'}
          </Button>
          {grouped && (
            <Button type="button" variant="default" size="xs" onClick={() => foldAll(!allCollapsed)} disabled={busy !== ''}
              title={allCollapsed ? '展开全部分类' : '折叠全部分类（只留组头）'}>
              {allCollapsed ? '全部展开' : '全部折叠'}
            </Button>
          )}
          <Button type="button" size="xs" variant={uncCount > 0 ? 'accent' : 'default'}
            onClick={() => void rerunAutoClassify()} disabled={busy !== ''}
            title="为尚未归类的技能自动判定（含自动新建类；人工移动过的保留）。同时驱动运行时与资产两个命名空间">
            {busy === '自动分类' ? <Loader2 size={12} className="animate-spin" /> : <Folder size={12} />}
            {uncCount > 0 ? `一键归类未分类(${uncCount})` : '重新自动分类'}
          </Button>
          {/* 低频维护动作收进「维护」：全量评审 / 批量审核 / 冲突处置 / 补登记。
              它们仍可点，但日常只留「分类」「动态中心」「刷新」在台面上，少一排按钮抢视线。 */}
          <details className="relative inline-block">
            <summary className={`${BTN} cursor-pointer list-none [&::-webkit-details-marker]:hidden`}
              title="低频维护动作：全量自动评审-评估 / 批量审核 / 自动处置冲突 / 登记仅运行时技能">
              <Wrench size={12} /> 维护 <ChevronDown size={11} />
            </summary>
            <div className="absolute right-0 z-20 mt-1 flex w-60 flex-col gap-1 rounded-md border border-slate-700 bg-slate-950/95 p-1 shadow-lg">
              <Button type="button" variant="default" size="xs" className="justify-start"
                onClick={(e) => { closeRowMenu(e); void runAll() }} disabled={busy !== ''}>
                {busy === '全量自动评审-评估' ? <Loader2 size={12} className="animate-spin" /> : <Zap size={12} />}
                全量自动评审-评估
              </Button>
              <Button type="button" variant="default" size="xs" className="justify-start"
                onClick={(e) => { closeRowMenu(e); setConflictOpen(true) }} disabled={busy !== ''}
                title="把「交互抢占冲突 / 原生重叠」提示变成可预览、可回滚的动作：系统判定有增量⇒打标保留，无增量且未使用⇒建议停用；只停用/打标，不删除；有使用记录的一律保持">
                <ShieldCheck size={12} /> 自动处置冲突
              </Button>
              <Button type="button" variant="default" size="xs" className="justify-start"
                onClick={(e) => { closeRowMenu(e); void batchReview() }} disabled={busy !== ''}>
                批量审核
              </Button>
              {runtimeOnlyCount > 0 && (
                <Button type="button" variant="accent" size="xs" className="justify-start"
                  onClick={(e) => { closeRowMenu(e); void openBackfill() }} disabled={busy !== ''}
                  title="把只存在于文件轨（data/skills_repo/<id>/skill.md）的技能补登记为资产行：只补主轨登记、不写文件、不发布；登记后自动做咨询性评估">
                  <Layers size={12} /> 登记仅运行时技能({runtimeOnlyCount})
                </Button>
              )}
              {manualClasses.length > 0 && (
                <Button type="button" variant="default" size="xs" className="justify-start"
                  onClick={(e) => { closeRowMenu(e); setManualMgrOpen(true) }} disabled={busy !== ''}
                  title="重命名或删除手动新建的分类（有技能的分类需先把技能移走才能删除）">
                  <Folder size={12} /> 管理手动分类({manualClasses.length})
                </Button>
              )}
            </div>
          </details>
          <Button type="button" variant="default" size="xs" onClick={() => setFeedOpen(true)} hint="动态中心：评估事件 + 人工复核/发布审计（按数据源分 TAB，不再有第二个同名入口）">
            动态中心
          </Button>
          <Button type="button" variant="default" size="xs" onClick={() => void load()} disabled={busy !== ''}>
            <RefreshCw size={12} /> 刷新
          </Button>
        </div>
      </div>

      {error && <p className="mb-2 text-caption text-red-400">{error}</p>}
      {msg && <p className="mb-2 rounded-md border border-cyan-900/60 bg-cyan-950/30 px-2 py-1 text-caption text-cyan-300">{msg}</p>}

      {/* 【2026-11-30 核查】本页刷新**不会**把 loading 置 true（load 只在 finally 置 false）⇒ 内容不卸载，
          没有"点开关跳回顶部"这个问题，故这里保持原样（不再挂刷新徽条，免得成为死代码）。 */}
      {loading ? (
        <div className="flex items-center gap-2 py-6 text-xs text-slate-500">
          <Loader2 size={14} className="animate-spin" /> 加载技能资产…
        </div>
      ) : items.length === 0 ? (
        <div className="rounded-lg border border-dashed border-slate-800 px-4 py-8 text-center text-xs leading-relaxed text-slate-500">
          统一表暂无技能。到「能力获取」把外来技能 / 文档 / 插件包带进来（粘贴文本 → 直通生成草稿）——
          草稿经转化评审登记后才进这张表，通过后发布即为自身能力。
        </div>
      ) : (
        // 窄屏不压扁 6 列（会挤成不可读的一团）：给表一个最小宽度，横向滚动看全列
        <div className="overflow-x-auto rounded-lg border border-slate-800">
          <table className="w-full table-fixed text-left text-xs" style={{ minWidth: 980 }}>
            <colgroup>
              <col style={{ width: 32 }} />
              {(['name', 'desc', 'badges', 'status', 'review', 'score', 'usage', 'ops'] as ColKey[]).map((k) => (
                <col key={k} style={{ width: cols[k] }} />
              ))}
            </colgroup>
            <thead>
              <tr className="border-b border-slate-800 bg-slate-900/70 text-micro uppercase tracking-wider text-slate-500">
                <th className="px-2 py-1.5" />
                <th className="px-2 py-1.5 font-medium">技能<ColResizer onStart={startColDrag('name')} onReset={() => resetCol('name')} /></th>
                <th className="px-2 py-1.5 font-medium">说明<ColResizer onStart={startColDrag('desc')} onReset={() => resetCol('desc')} /></th>
                <th className="px-2 py-1.5 font-medium">徽章<ColResizer onStart={startColDrag('badges')} onReset={() => resetCol('badges')} /></th>
                <th className="px-2 py-1.5 font-medium">状态</th>
                <th className="px-2 py-1.5 font-medium">评审</th>
                <th className="px-2 py-1.5 font-medium">安全/质量/兼容</th>
                <th className="px-2 py-1.5 font-medium" title="近 7 天：命中（语义层 top1）/ 注入（模型取用；含情感表达/语音交互等身份技能按启用随每次 LLM 调用常驻注入，不含人点开详情查看）/ 脚本执行（无 scripts/*.py 的技能显示「—」=不适用）">近 7 日<ColResizer onStart={startColDrag('usage')} onReset={() => resetCol('usage')} /></th>
                <th className="px-2 py-1.5 font-medium">操作<ColResizer onStart={startColDrag('ops')} onReset={() => resetCol('ops')} /></th>
              </tr>
            </thead>
            <tbody>
              {renderBody()}
            </tbody>
          </table>
        </div>
      )}

      {/* 扩展登记：只显示「统一表里没有」的游离条目（目录已删/漏登记），
          表里已有的同 id 条目不再重复列一遍（否则同一技能在一页出现两次，用户不知道该点哪个）。
          队列/放行不在本页：唯一入口是「吞噬 · 转化评审」。 */}
      {!loading && (
        <div className="mt-3">
          <InstalledExtensions
            types={['skill']}
            title="扩展登记（统一表之外的游离条目）"
            hint="扩展系统登记为 skill、但统一表里没有对应行的条目（多为目录已删的残留登记）。已入表的技能不在此重复出现；这里可启停或卸载清理。"
            emptyText="没有游离的扩展登记：统一表已覆盖全部扩展注册。"
            excludeIds={items.map((it) => it.id)}
            hideWhenEmpty
          />
        </div>
      )}

      {publishTarget && (
        <PublishModal
          item={publishTarget}
          onClose={() => setPublishTarget(null)}
          onConfirm={(reason) => confirmPublish(publishTarget, reason)}
        />
      )}
      {adviceTarget && (
        <AdviceModal item={adviceTarget} onClose={() => setAdviceTarget(null)}
          onDone={() => { void load() }} />
      )}
      {versionsTarget && (
        <VersionsModal item={versionsTarget} onClose={() => setVersionsTarget(null)}
          onDone={() => { setVersionsTarget(null); void load() }} />
      )}
      {redraftTarget && (
        <RedraftModal item={redraftTarget} onClose={() => setRedraftTarget(null)}
          // 【2026-10-28 修】应用成功**不再自动关窗**：关掉就把「写入了哪些字段」的
          // 反馈一起关掉，用户只看到说明还是老样子（所以之前以为「没保存」）。
          // 现在只刷新背后的列表，窗口留着显示结果，由用户自己点关闭。
          onDone={() => { void load(); void loadEvents() }} />
      )}
      {feedOpen && <FeedModal onClose={() => setFeedOpen(false)} onPick={handlePickSkill} />}
      {backfill && (
        <BackfillModal
          data={backfill.data}
          busy={backfill.loading}
          error={backfill.error}
          onCancel={() => setBackfill(null)}
          onConfirm={() => void applyBackfill()}
        />
      )}
      {cmdTarget && (
        <CommandModal item={cmdTarget} onClose={() => setCmdTarget(null)} onDone={() => void load()} />
      )}
      {descTarget && (
        <ModalShell title={`说明 · ${descTarget.name}`} onClose={() => setDescTarget(null)}>
          <p className="mb-2 font-mono text-micro text-slate-500">技能 id：{descTarget.id} · {descTarget.text.length} 字</p>
          <div className="max-h-96 overflow-y-auto whitespace-pre-wrap wrap-break-word rounded-md border border-slate-800 bg-slate-950 p-2.5 text-body leading-relaxed text-slate-300">{descTarget.text}</div>
          <div className="mt-3 flex justify-end gap-2">
            <Button type="button" variant="default" size="xs" onClick={() => { void navigator.clipboard?.writeText(descTarget.text) }}>复制说明</Button>
            <Button type="button" variant="default" size="xs" onClick={() => setDescTarget(null)}>关闭</Button>
          </div>
        </ModalShell>
      )}
      {mergeTarget && (
        <MergeDuplicatesModal skillId={mergeTarget.id} skillName={mergeTarget.name} onClose={() => setMergeTarget(null)} onDone={() => void load()} />
      )}
      {conflictOpen && (
        <ConflictModal onClose={() => setConflictOpen(false)} onDone={() => void load()} />
      )}
      {manualMgrOpen && (
        <ManualClassesModal
          names={manualClasses}
          countOf={(name) => classCounts.get(name) ?? 0}
          onClose={() => setManualMgrOpen(false)}
          onRename={(oldName) => void renameManualClass(oldName)}
          onDelete={(name) => void deleteManualClass(name)}
        />
      )}
      {detailTarget && (
        <SkillDetailDrawer skill={detailTarget} onClose={() => setDetailTarget(null)} />
      )}

      {/* 评估通知（轻量推送源：未读角标 + 原生通知）。全量时间线在「动态中心」一处， */}
      {/* 本卡片只做「有新结果」的提示，不再重复展示同一事件流的长列表（2026-10-28）。 */}
      <div className="mt-3 rounded-lg border border-slate-800 bg-slate-900/30">
        <div className="flex flex-wrap items-center gap-2 px-3 py-2">
          <Zap size={12} className="text-cyan-400" />
          <span className="text-xs font-medium text-slate-200">评估通知</span>
          <span className="rounded-full bg-slate-800 px-1.5 text-micro text-slate-400">{events.length}</span>
          {unread > 0 && (
            <span className="rounded-full bg-red-500/20 px-1.5 text-micro font-semibold text-red-300" title={`${unread} 条未读（长轮询；授权后新结果会发系统通知）`}>
              {unread} 新
            </span>
          )}
          <span className="text-micro text-slate-600">只显示最新 3 条 · 未读角标与浏览器通知（需授权）</span>
          <div className="ml-auto flex flex-wrap items-center gap-1.5">
            {unread > 0 && (
              <Button type="button" variant="default" size="xs" onClick={markEventsSeen} hint="把当前全部事件标记为已读">
                全部已读
              </Button>
            )}
            <Button type="button" variant="default" size="xs" onClick={() => setFeedOpen(true)} hint="打开完整时间线（评估 / 人工复核 TAB + 分页 + 按技能过滤）">
              打开动态中心
            </Button>
            <Button type="button" variant="default" size="xs" onClick={() => void exportOverview()} hint="导出审计(人工复核)+评估事件 合并 CSV">
              <Download size={11} /> 导出总览(审计+动态)
            </Button>
            <Button type="button" variant="default" size="xs" onClick={() => void loadEvents()} hint="刷新 评估事件">
              <RefreshCw size={11} /> 刷新
            </Button>
          </div>
        </div>
        {events.length > 0 && (
          <div className="border-t border-slate-800 px-3 pb-2 pt-2">
            <div className="flex flex-col gap-1">
              {events.slice(0, 3).map((e, i) => (
                <div key={`${e.ts}-${i}`} className="flex flex-wrap items-center gap-1.5 rounded-sm border border-slate-800 bg-slate-950/60 px-2 py-1 text-micro text-slate-400">
                  <span className="font-mono text-micro text-slate-600">{e.kind ?? ''}</span>
                  <span className="text-cyan-300">{e.skill_id ?? ''}</span>
                  <span className={e.verdict === 'block' ? 'text-red-400' : 'text-emerald-400'}>
                    {e.verdict === 'block' ? '阻断' : e.verdict === 'ok' ? '通过' : e.verdict ?? ''}
                  </span>
                  <span className="max-w-md truncate text-slate-500">{e.summary}</span>
                  <span className="ml-auto font-mono text-micro text-slate-600">{e.ts ?? ''}</span>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  )
}

function PublishModal({ item, onClose, onConfirm }: {
  item: SkillItem; onClose: () => void; onConfirm: (reason?: string) => void
}) {
  const rv = item.review
  const needsReason = rv?.status !== 'passed' || rv?.review_verdict === 'block'
  const findings = rv?.findings ?? []
  const blockers = findings.filter((f) => f.severity === 'critical' || f.severity === 'error')
  const [reason, setReason] = useState('')

  return (
    <ModalShell title={`发布前人工复核 · ${item.name || item.id}`} onClose={onClose}>
      <p className="mb-2 text-caption leading-relaxed text-slate-400">
        发布后技能将进入运行时能力集。请人工复核下方评审-评估结论：系统评估为启发式护栏，
        最终发布决定由复核人做出。
      </p>
      <div className="mb-2 flex flex-wrap items-center gap-1.5 text-caption">
        {statusChip(item.status ?? '-')}
        {rv?.review_verdict === 'block'
          ? chip('存在阻断项', 'bg-red-500/15 text-red-400 border-red-800')
          : rv?.status === 'passed'
            ? chip('评审通过', 'bg-emerald-500/10 text-emerald-400 border-emerald-800/60')
            : chip('未通过正式评审', 'bg-amber-500/15 text-amber-400 border-amber-800')}
        <span className="font-mono text-slate-500">
          安全 {Math.round(rv?.security_score ?? 0)} · 质量 {Math.round(rv?.quality_score ?? 0)} ·
          兼容 {Math.round(rv?.compatibility_score ?? 0)} · 重复 {Math.round(rv?.duplicate_score ?? 0)}
        </span>
      </div>
      {needsReason && (
        <Notice tone="warning" size="sm" className="mb-2">
          该技能尚未通过正式评审（或无 PASSED 审核记录）。如仍要发布，属于<strong>人工强制发布</strong>，
          必须填写复核说明（将写入审计 data/skills_mgmt_review_audit.jsonl）。
        </Notice>
      )}
      {blockers.length > 0 && (
        <div className="mb-2 rounded-md border border-red-900/70 bg-red-950/30 px-2.5 py-2">
          <div className="mb-1 text-micro font-semibold uppercase tracking-wider text-red-400">
            阻断项（{blockers.length}）——发布前必须人工裁定
          </div>
          <ul className="max-h-28 space-y-0.5 overflow-y-auto">
            {blockers.map((f, i) => (
              <li key={i} className="flex items-start gap-1.5 text-caption text-red-300/90">
                <span className="shrink-0 font-mono text-micro text-red-500">{f.code}</span>
                <span>{f.message}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
      {needsReason && (
        <Field label="复核说明 *（人工强制发布时必填）">
          <Textarea size="sm" rows={3} value={reason}
            onChange={(e) => setReason(e.target.value)}
            placeholder="例如：已人工审查代码，阻断项为误报 / 使用场景受控……" />
        </Field>
      )}
      <div className="mt-3 flex flex-wrap justify-end gap-2">
        <Button type="button" variant="default" size="xs" onClick={onClose}>取消（不发布）</Button>
        {!needsReason ? (
          <Button type="button" variant="accent" size="xs" onClick={() => onConfirm()}>
            <Rocket size={12} /> 确认发布
          </Button>
        ) : (
          <Button type="button" variant="accent" size="xs" onClick={() => onConfirm(reason.trim())}
            disabled={reason.trim().length < 4}
            title="强制发布需 ≥4 字复核说明（写入审计）">
            <Rocket size={12} /> 强制发布（人工复核通过，写审计）
          </Button>
        )}
      </div>
    </ModalShell>
  )
}

// ── 仅运行时技能 → 资产补登记（dry-run 预览 → 确认）─────────────────
function BackfillModal({ data, busy, error, onCancel, onConfirm }: {
  data: BackfillResult | null; busy: boolean; error: string; onCancel: () => void; onConfirm: () => void
}) {
  const cands = data?.candidates ?? []
  return (
    <ModalShell title="登记仅运行时技能为资产" onClose={onCancel}>
      <p className="mb-2 text-caption leading-relaxed text-slate-400">
        这些技能只存在于文件轨（<code>data/skills_repo/&lt;id&gt;/skill.md</code>），没有资产记录。
        登记只补<strong className="text-slate-200">主轨</strong>（资产行 + 咨询性评估）——
        <strong className="text-slate-200">不写入文件轨、不改 front matter、不发布</strong>；
        登记后才会被评审/版本/发布门禁覆盖。
      </p>
      {busy && !data ? (
        <div className="flex items-center gap-2 py-4 text-caption text-slate-500">
          <Loader2 size={12} className="animate-spin" /> 读取候选…
        </div>
      ) : cands.length === 0 ? (
        <p className="py-3 text-caption text-slate-500">没有需要登记的技能。</p>
      ) : (
        <ul className="max-h-72 space-y-1 overflow-y-auto pr-1">
          {cands.map((c) => (
            <li key={c.id} className="rounded-md border border-slate-800 bg-slate-950/40 px-2 py-1.5 text-caption">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="font-mono text-cyan-300">{c.id}</span>
                <span className="text-slate-300">{c.name}</span>
                {c.has_scripts && chip('含脚本', 'bg-indigo-500/10 text-indigo-300 border-indigo-800/50')}
                {c.source && <span className="ml-auto font-mono text-micro text-slate-600">{c.source}</span>}
              </div>
              {c.description && <div className="mt-0.5 line-clamp-1 text-micro text-slate-500">{c.description}</div>}
            </li>
          ))}
        </ul>
      )}
      {error && <p className="mt-2 text-caption text-red-400">{error}</p>}
      <div className="mt-3 flex flex-wrap justify-end gap-2">
        <Button type="button" variant="default" size="xs" onClick={onCancel} disabled={busy}>取消</Button>
        <Button type="button" variant="accent" size="xs" onClick={onConfirm} disabled={busy || cands.length === 0} hint="确认把选中的候选登记为技能；登记后仍需评审或启用">
          {busy ? <Loader2 size={12} className="animate-spin" /> : <Layers size={12} />} 确认登记({cands.length})
        </Button>
      </div>
    </ModalShell>
  )
}

// ── 冲突自动处置（2026-10-30；2026-12-23 增原生重叠增量判定）──────────────
// 「存在交互抢占冲突风险」「原生重叠：有增量则吸收/无增量则停用」以前只能人工处理。
// 这里把后端 conflict_auto 的计划变成一次点击：
//   ① 打开即拉计划（只读，不写状态）；② 勾选建议停用 / 吸收打标的行；③ 确认处置（写审计+台账）；
//   ④ 随时「撤销最近一次」。动作只有「停用」与「增量吸收打标」，删除永远留给人工。
// 原生重叠项由系统先判定有/无增量（见后端 native_increment_verdict）：有增量→打标保留，
// 无增量且未使用→建议停用；有使用记录的一律保持。
interface ConflictItem {
  skill_id: string; name: string; kind: string; action: string
  increment?: string; increment_reason?: string
  score?: number; reason?: string; evidence?: string; usage?: { hits?: number; loads?: number; execs?: number }
}
interface ConflictPlan { ok?: boolean; items?: ConflictItem[]; summary?: Record<string, number>; error?: string }
const KIND_ZH: Record<string, string> = {
  trigger_collision: '交互抢占冲突', native_overlap: '原生重叠', operation_overlap: '操作面重叠',
}
const ACTION_ZH: Record<string, string> = {
  disable: '建议停用', absorb: '吸收保留（打标）', keep: '保持启用', escalate: '待人工确认',
}

function ConflictModal({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const [plan, setPlan] = useState<ConflictPlan | null>(null)
  const [picked, setPicked] = useState<Record<string, boolean>>({})
  const [busy, setBusy] = useState('')
  const [err, setErr] = useState('')
  const [msg, setMsg] = useState('')

  const loadPlan = useCallback(async () => {
    setBusy('plan'); setErr('')
    try {
      const r = await hubPost<ConflictPlan>(SKILLS_MGMT_CONFLICTS_PLAN, {})
      setPlan(r)
      const sel: Record<string, boolean> = {}
      for (const it of r.items ?? []) {
        if (it.action === 'disable' || it.action === 'absorb') sel[it.skill_id] = true
      }
      setPicked(sel)
    } catch (e) { setErr(e instanceof Error ? e.message : String(e)) } finally { setBusy('') }
  }, [])

  useEffect(() => { void loadPlan() }, [loadPlan])

  const actionable = (plan?.items ?? [])
    .filter((i) => i.action === 'disable' || i.action === 'absorb')
  const chosen = actionable.filter((i) => picked[i.skill_id])

  const apply = async () => {
    if (chosen.length === 0) return
    setBusy('apply'); setErr(''); setMsg('')
    try {
      const r = await hubPost<{ ok?: boolean; count?: number; absorbed?: number; disabled?: number; error?: string }>(
        SKILLS_MGMT_CONFLICTS_APPLY, { confirm: true, items: chosen })
      if (r?.ok === false) setErr(r.error || '执行失败')
      else {
        const parts: string[] = []
        if (typeof r?.disabled === 'number') parts.push(`已停用 ${r.disabled} 个`)
        if (typeof r?.absorbed === 'number') parts.push(`已吸收打标 ${r.absorbed} 个`)
        setMsg(parts.length > 0
          ? `已处置：${parts.join('、')}（可在下方「撤销最近一次」恢复）`
          : `已处置 ${r?.count ?? 0} 个技能（可在下方「撤销最近一次」恢复）`)
        onDone(); await loadPlan()
      }
    } catch (e) { setErr(e instanceof Error ? e.message : String(e)) } finally { setBusy('') }
  }

  const undoLast = async () => {
    setBusy('undo'); setErr(''); setMsg('')
    try {
      const d = await hubGet<{ records?: { decision_id?: string; skill_id?: string }[] }>(SKILLS_MGMT_CONFLICTS_DECISIONS)
      const last = (d.records ?? [])[0]
      if (!last?.decision_id) { setErr('没有可撤销的自动处置记录'); return }
      const r = await hubPost<{ ok?: boolean; skill_id?: string; error?: string }>(
        SKILLS_MGMT_CONFLICTS_UNDO, { decision_id: last.decision_id, confirm: true })
      if (r?.ok === false) setErr(r.error || '撤销失败')
      else { setMsg(`已恢复 ${r?.skill_id ?? last.skill_id} 为启用`); onDone(); await loadPlan() }
    } catch (e) { setErr(e instanceof Error ? e.message : String(e)) } finally { setBusy('') }
  }

  return (
    <ModalShell title="自动处置冲突（停用 / 增量吸收，不删除）" onClose={onClose}>
      <p className="text-caption leading-relaxed text-slate-400">
        判据：评估里的「交互抢占冲突 / 原生重叠 / 操作面重叠」+ 近 7 天使用台账。
        原生重叠由系统先判定是否有增量：<strong className="text-slate-300">有增量 ⇒ 打标保留</strong>
        （absorbed / native-overlap，可撤销）；无增量且未使用 ⇒ 建议停用。
        操作面重叠同样先判增量：说明/正文实质重复 ⇒ 无增量（未使用才建议停用）；正文主题不同 ⇒ 有增量（可共存）；
        <strong className="text-slate-300">有使用记录的技能一律保持</strong>（不拿正在用的东西冒险）；
        高分且判不了的交互抢占冲突交人工确认。动作写审计与决策台账，可一键撤销，删除永远留给人工。
      </p>
      {plan?.summary && (
        <div className="mt-2 flex flex-wrap gap-1.5 text-caption">
          {chip(`扫描 ${plan.summary.scanned ?? 0}`, 'bg-slate-500/10 text-slate-300 border-slate-700')}
          {chip(`建议停用 ${plan.summary.disable ?? 0}`, 'bg-amber-500/10 text-amber-300 border-amber-800/60')}
          {chip(`吸收保留 ${plan.summary.absorb ?? 0}`, 'bg-cyan-500/10 text-cyan-300 border-cyan-800/60')}
          {chip(`保持 ${plan.summary.keep ?? 0}`, 'bg-emerald-500/10 text-emerald-400 border-emerald-800/60')}
          {chip(`待人工 ${plan.summary.escalate ?? 0}`, 'bg-slate-500/10 text-slate-400 border-slate-700')}
        </div>
      )}
      {busy === 'plan' ? (
        <div className="flex items-center gap-2 py-4 text-caption text-slate-500">
          <Loader2 size={12} className="animate-spin" /> 正在读使用台账并生成计划…
        </div>
      ) : (plan?.items ?? []).length === 0 ? (
        <p className="py-3 text-caption text-slate-500">没有需要处置的冲突（评估里没有「交互抢占 / 原生重叠」发现项）。</p>
      ) : (
        <ul className="max-h-72 mt-2 space-y-1 overflow-y-auto pr-1">
          {(plan?.items ?? []).map((it) => (
            <li key={it.skill_id} className="rounded-md border border-slate-800 bg-slate-950/40 px-2 py-1.5 text-caption">
              <div className="flex flex-wrap items-center gap-1.5">
                {(it.action === 'disable' || it.action === 'absorb') && (
                  <Checkbox checked={!!picked[it.skill_id]} onChange={(e) => setPicked({ ...picked, [it.skill_id]: e.target.checked })} />
                )}
                <span className="font-mono text-cyan-300">{it.skill_id}</span>
                <span className="text-slate-300">{it.name}</span>
                {chip(KIND_ZH[it.kind] ?? it.kind, 'bg-indigo-500/10 text-indigo-300 border-indigo-800/50')}
                {it.increment === 'yes' && chip('有增量', 'bg-cyan-500/10 text-cyan-300 border-cyan-800/60')}
                {it.increment === 'no' && chip('无增量', 'bg-amber-500/10 text-amber-300 border-amber-800/60')}
                {chip(ACTION_ZH[it.action] ?? it.action,
                  it.action === 'disable' ? 'bg-amber-500/10 text-amber-300 border-amber-800/60'
                    : it.action === 'absorb' ? 'bg-cyan-500/10 text-cyan-300 border-cyan-800/60'
                      : it.action === 'keep' ? 'bg-emerald-500/10 text-emerald-400 border-emerald-800/60'
                        : 'bg-slate-500/10 text-slate-400 border-slate-700')}
                {it.score != null && <span className="font-mono text-micro text-slate-500">评分 {it.score}</span>}
              </div>
              {it.reason && <div className="mt-0.5 text-micro text-slate-500">{it.reason}</div>}
              {it.evidence && <div className="truncate text-micro text-slate-600" title={it.evidence}>依据：{it.evidence}</div>}
            </li>
          ))}
        </ul>
      )}
      {err && <p className="mt-2 text-caption text-red-400">{err}</p>}
      {msg && <p className="mt-2 text-caption text-cyan-300">{msg}</p>}
      <div className="mt-3 flex flex-wrap justify-end gap-2">
        <Button type="button" variant="default" size="xs" onClick={onClose} disabled={busy !== ''}>关闭</Button>
        <Button type="button" variant="default" size="xs" onClick={() => void undoLast()} disabled={busy !== ''}
          title="撤回最近一次自动处置（恢复启用状态与原标签；写审计）">撤销最近一次</Button>
        <Button type="button" variant="default" size="xs" onClick={() => void loadPlan()} disabled={busy !== ''}>重新生成计划</Button>
        <Button type="button" variant="accent" size="xs" onClick={() => void apply()}
          disabled={busy !== '' || chosen.length === 0}
          title="只执行勾选项：停用或按增量吸收打标（写审计 + 决策台账，可撤销）；不会删除任何技能">
          {busy === 'apply' ? <Loader2 size={12} className="animate-spin" /> : <ShieldCheck size={12} />}
          确认处置({chosen.length})
        </Button>
      </div>
    </ModalShell>
  )
}
// ── 评审-评估报告面板 ──────────────────────────────────────────────
function ReportPanel({ item, onClose, onMerge }: { item: SkillItem; onClose: () => void; onMerge?: () => void }) {
  const rv = item.review
  const findings = rv?.findings ?? []
  // 重复/重叠/交互冲突类发现项 ⇒ 给出「合并重复…」出口（合并语义见 merge-duplicates-modal）
  const hasDupFinding = findings.some((x) => /^(DUP|OVL|INT_)/i.test(String(x.code || '')))
  // 【2026-10-30 反馈】没有评估记录时，旧实现照样渲染 0 分 + 「未发现评估问题」，
  // 看起来像「报告是空的」。这里改成明确的「尚未评估 + 怎么生成」。
  if (!rv) {
    return (
      <div className="mt-1.5 rounded-lg border border-slate-800 bg-slate-900/50 p-3" data-testid="assess-report-empty">
        <div className="mb-1 flex items-center gap-2 text-xs font-medium text-slate-200">
          <ShieldCheck size={13} className="text-slate-500" />
          评审-评估报告 · {item.name || item.id}
          {chip('尚未评估', 'bg-slate-500/15 text-slate-400 border-slate-700')}
        </div>
        <p className="text-caption leading-relaxed text-slate-500">
          该技能还没有评估记录（新建 / 外来安装 / 生成文件轨会自动评估一次）。
          点行内「评审-评估」生成报告：综合/安全/质量/兼容四项分数 + 发现项（重复、安全、质量、兼容）。
        </p>
      </div>
    )
  }
  const stat = (label: string, v?: number) => (
    <div className="rounded-md border border-slate-800 bg-slate-950/60 px-2 py-1 text-center">
      <div className="text-micro uppercase tracking-wider text-slate-500">{label}</div>
      <div className="font-mono text-body text-cyan-300">{Math.round(v ?? 0)}</div>
    </div>
  )
  return (
    <div className="mt-1.5 rounded-lg border border-slate-800 bg-slate-900/50 p-3">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2 text-xs font-medium text-slate-200">
          <ShieldCheck size={13} className="text-emerald-400" />
          评审-评估报告 · {item.name || item.id}
          {rv?.review_verdict === 'block'
            ? chip('存在阻断项 · 需人工复核', 'bg-red-500/15 text-red-400 border-red-800')
            : rv?.auto_assessed ? chip('无阻断项', 'bg-emerald-500/10 text-emerald-400 border-emerald-800/60') : null}
          {rv?.summary && <span className="text-micro font-normal text-slate-500">{rv.summary}</span>}
        </div>
        {onMerge && hasDupFinding && (
          <Button type="button" variant="default" size="xs" onClick={onMerge} data-testid="report-merge-btn"
            hint="重复/重叠类发现项：把相似的对方并进本技能（先写两侧快照，可凭 merge_id 撤销）">
            <Copy size={11} /> 合并重复…
          </Button>
        )}
        <Button type="button" onClick={onClose} variant="ghost" size="icon-sm" aria-label="关闭评估详情" hint="关闭评估详情弹窗；不会修改评估结果"><X size={13} /></Button>
      </div>
      <div className="mb-2 grid max-w-md grid-cols-4 gap-1.5">
        {stat('综合', rv?.score)}{stat('安全', rv?.security_score)}
        {stat('质量', rv?.quality_score)}{stat('兼容', rv?.compatibility_score)}
      </div>
      {findings.length === 0 ? (
        <p className="text-caption text-slate-500">未发现评估问题（重复/安全/质量/兼容）。</p>
      ) : (
        <ul className="max-h-56 space-y-1 overflow-y-auto pr-1">
          {findings.map((f, i) => (
            <li key={`${f.code}-${i}`} className="flex items-start gap-2 text-caption leading-relaxed">
              {chip(f.severity ?? 'info', SEV[f.severity ?? 'info'] ?? SEV.info)}
              <span className="shrink-0 font-mono text-micro text-slate-500">{f.code}</span>
              <span className="min-w-0 flex-1 text-slate-300">{f.message}</span>
              {f.location && <span className="shrink-0 text-micro text-slate-600">{f.location}</span>}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

// ── 外来安装模态 ─────────────────────────────────────────────────
function AdviceModal({ item, onClose, onDone }: { item: SkillItem; onClose: () => void; onDone?: () => void }) {
  const [sug, setSug] = useState<string[]>([])
  const [busy, setBusy] = useState(true)
  const [err, setErr] = useState('')
  const [fixList, setFixList] = useState<{ code?: string; severity?: string; finding?: string; fix?: string }[]>([])
  const [fixBusy, setFixBusy] = useState(false)
  const [fixMsg, setFixMsg] = useState('')
  useEffect(() => {
    let cancelled = false
    hubPost<{ suggestions?: string[] }>(skillOptimize(item.id)).then((r) => {
      if (cancelled) return
      setSug(Array.isArray(r?.suggestions) ? r.suggestions : [])
    }).catch((e) => {
      if (cancelled) return
      const m = e instanceof Error ? e.message : String(e)
      // 后端 4xx（如暂无执行数据）按“暂无建议”优雅降级，不显示红色 HTTP 400
      if (!/^HTTP 4/.test(m)) setErr(m)
    })
      .finally(() => { if (!cancelled) setBusy(false) })
    hubPost<{ fixes?: { code?: string; severity?: string; finding?: string; fix?: string }[] }>(
      skillSuggestFix(item.id),
    ).then((r) => { if (!cancelled) setFixList(Array.isArray(r?.fixes) ? r.fixes : []) }).catch(() => {})
    return () => { cancelled = true }
  }, [item.id])
  const rv = item.review
  /** 评审发现中云枢可直接自动完成的项 */
  const AUTO_FIX_CODES = ['QUAL_NO_SCHEMA', 'QUAL_NO_TAGS', 'DATA_COLLECT_SENSITIVE'] as const
  const autoCodes = [...new Set((rv?.findings ?? [])
    .map((f) => f.code)
    .filter((c): c is typeof AUTO_FIX_CODES[number] => (AUTO_FIX_CODES as readonly string[]).includes(c ?? '')))]
  const runAutoFix = async () => {
    if (autoCodes.length === 0) return
    setFixBusy(true); setFixMsg('')
    try {
      const r = await hubPost<{ applied?: { code?: string; action?: string }[]; applied_codes?: string[]; already_fixed?: string[]; refreshed?: boolean }>(
        skillFixAuto(item.id), { codes: autoCodes })
      const appliedN = (r?.applied_codes ?? []).length
      const done = (r?.already_fixed ?? []).length
      setFixMsg(`云枢已完成自动修复：应用 ${appliedN} 项${done ? `，另 ${done} 项已就绪无需改动` : ''}${r?.refreshed ? '，并已重新评审（建议关闭后重新打开查看最新结论）' : ''}。`)
      onDone?.()
    } catch (e) {
      setFixMsg(`自动修复失败：${e instanceof Error ? e.message : String(e)}`)
    } finally { setFixBusy(false) }
  }
  const reviewAdvice: string[] = []
  if (rv) {
    if (rv.review_verdict === 'block') reviewAdvice.push('评审存在阻断项：先处理 critical/error 发现并重新「评审-评估」后再发布。')
    else if (rv.status === 'passed') reviewAdvice.push('评审通过：可「发布」使其进入运行时注入生效。')
    else reviewAdvice.push('尚未通过正式评审：先「评审-评估」，达标后发布（未通过也可人工复核强制发布并留审计）。')
    if (rv.summary) reviewAdvice.push(`评审摘要：${rv.summary}`)
    const warns = (rv.findings ?? []).filter((f) => f.severity === 'warn' || f.severity === 'info').slice(0, 4)
    if (warns.length) reviewAdvice.push(`改进建议：${warns.map((f) => f.message).join('；')}`)
  } else reviewAdvice.push('尚无评审记录：先「评审-评估」获取权限/合规/兼容性结论。')
  return (
    <ModalShell title={`学习/迭代建议 · ${item.name || item.id}`} onClose={onClose}>
      <div className="mb-2 text-caption font-medium uppercase tracking-wider text-slate-500">评审-评估建议</div>
      <ul className="mb-3 space-y-1">
        {reviewAdvice.map((t, i) => (
          <li key={i} className="flex items-start gap-1.5 text-caption leading-relaxed text-slate-300">
            <Lightbulb size={11} className="mt-0.5 shrink-0 text-cyan-400" /> {t}
          </li>
        ))}
      </ul>
      <div className="mb-1 text-caption font-medium uppercase tracking-wider text-slate-500">参数优化建议（基于使用指标）</div>
      {err && <p className="text-caption text-red-400">{err}</p>}
      {busy ? (
        <div className="flex items-center gap-2 py-2 text-caption text-slate-500">
          <Loader2 size={12} className="animate-spin" /> 分析中…
        </div>
      ) : sug.length === 0 ? (
        <p className="py-2 text-caption text-slate-500">暂无参数优化建议（需积累足够执行记录后自动给出）。</p>
      ) : (
        <ul className="space-y-1">
          {sug.map((t, i) => (
            <li key={i} className="rounded-md border border-slate-800 bg-slate-950/40 px-2 py-1 text-caption text-slate-300">{t}</li>
          ))}
        </ul>
      )}
      {fixList.length > 0 && (
        <>
          <div className="mb-1 text-caption font-medium uppercase tracking-wider text-slate-500">自动修复建议（评审 → 对策）</div>
          <ul className="mb-3 space-y-1">
            {fixList.map((f, i) => (
              <li key={i} className="rounded-md border border-slate-800 bg-slate-950/40 px-2 py-1 text-caption">
                <div className="flex items-center gap-1.5">
                  <span className="font-mono text-micro text-amber-300">{f.code ?? ''}</span>
                  {f.severity && chip(f.severity, 'bg-red-500/10 text-red-400 border-red-800/60')}
                </div>
                <div className="mt-0.5 text-slate-300">{f.fix ?? ''}</div>
              </li>
            ))}
          </ul>
        </>
      )}
      {autoCodes.length > 0 && (
        <div className="mb-3 rounded-md border border-emerald-800/60 bg-emerald-950/20 px-2.5 py-2">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-caption font-medium text-emerald-300">云枢可自动完成（{autoCodes.length} 项）</span>
            <span className="text-micro text-emerald-500/80">
              {autoCodes.map((c) => c === 'QUAL_NO_SCHEMA' ? '补 config_schema' : c === 'QUAL_NO_TAGS' ? '补检索标签' : '标记敏感隔离').join(' · ')}
            </span>
            <Button type="button" variant="accent" size="xs" className="ml-auto" onClick={() => void runAutoFix()} disabled={fixBusy}
              title="一键让云枢自动补 config_schema / 标签 / is_sensitive，并重新评审">
              {fixBusy ? <Loader2 size={12} className="animate-spin" /> : <Zap size={12} />} 一键自动修复并重新评审
            </Button>
          </div>
          {fixMsg && <p className="mt-1.5 text-caption text-emerald-300">{fixMsg}</p>}
        </div>
      )}
      <div className="mt-3 flex justify-end">
        <Button type="button" variant="default" size="xs" onClick={onClose}>关闭</Button>
      </div>
    </ModalShell>
  )
}

interface SkillVersionLike {
  version?: string
  created_at?: string
  changelog?: string
  content?: string
}

function VersionsModal({ item, onClose, onDone }: { item: SkillItem; onClose: () => void; onDone: () => void }) {
  const [versions, setVersions] = useState<SkillVersionLike[]>([])
  const [busy, setBusy] = useState('')
  const [err, setErr] = useState('')
  const [msg, setMsg] = useState('')

  const load = useCallback(async () => {
    setErr('')
    try {
      const r = await hubGet<{ versions?: SkillVersionLike[] }>(skillVersions(item.id))
      setVersions(Array.isArray(r.versions) ? r.versions : [])
    } catch (e) {
      setErr(`版本读取失败：${e instanceof Error ? e.message : String(e)}`)
    }
  }, [item.id])
  useEffect(() => { void load() }, [load])

  const bump = async (kind: 'patch' | 'minor') => {
    setBusy(kind); setErr(''); setMsg('')
    try {
      await hubPost(skillVersionsBump(item.id), { kind, changelog: `UI 升级 ${kind}` })
      setMsg(`已升级 ${kind} 版本。`)
      await load(); onDone()
    } catch (e) { setErr(e instanceof Error ? e.message : String(e)) }
    finally { setBusy('') }
  }
  const roll = async (v: string) => {
    if (!window.confirm(`确定回滚到 ${v}？当前内容将切到该版本快照（可再升级回来）。`)) return
    setBusy('rb'); setErr(''); setMsg('')
    try {
      await hubPost(skillVersionsRollback(item.id), { target_version: v })
      setMsg(`已回滚到 ${v}。`)
      await load(); onDone()
    } catch (e) { setErr(e instanceof Error ? e.message : String(e)) }
    finally { setBusy('') }
  }

  return (
    <ModalShell title={`版本历史 · ${item.name || item.id}（当前 ${item.version ?? '-'}）`} onClose={onClose}>
      {err && <p className="mb-2 text-caption text-red-400">{err}</p>}
      {msg && <p className="mb-2 rounded-md border border-emerald-800/60 bg-emerald-950/30 px-2 py-1 text-caption text-emerald-300">{msg}</p>}
      <div className="mb-2 flex flex-wrap gap-1.5">
        <Button type="button" variant="accent" size="xs" onClick={() => void bump('patch')} disabled={busy !== ''} title="语义化 PATCH（修复级）">升级 PATCH</Button>
        <Button type="button" variant="accent" size="xs" onClick={() => void bump('minor')} disabled={busy !== ''} title="语义化 MINOR（特性级）">升级 MINOR</Button>
      </div>
      {busy !== '' && <div className="flex items-center gap-2 py-2 text-caption text-slate-500"><Loader2 size={12} className="animate-spin" /> 处理中…</div>}
      {versions.length === 0 ? (
        <p className="py-3 text-caption text-slate-500">暂无版本记录（首次保存/升级后出现）。</p>
      ) : (
        <ul className="max-h-64 space-y-1 overflow-y-auto pr-1">
          {versions.map((v) => (
            <li key={v.version ?? v.created_at ?? Math.random()}
              className="flex flex-wrap items-center gap-2 rounded-md border border-slate-800 bg-slate-950/40 px-2 py-1.5 text-caption">
              <span className="font-mono text-cyan-300">{v.version}</span>
              {v.version === item.version && <span className="text-micro text-slate-500">(当前)</span>}
              <span className="font-mono text-micro text-slate-600">{v.created_at ?? ''}</span>
              {v.changelog && <span className="min-w-0 flex-1 truncate text-slate-400">{v.changelog}</span>}
              <span className="text-micro text-slate-600">{v.content ? `${v.content.length} 字符` : ''}</span>
              <Button type="button" variant="default" size="xs" disabled={busy !== '' || v.version === item.version}
                onClick={() => void roll(v.version ?? '')} title={`回滚到 ${v.version}`}>回滚到此版</Button>
            </li>
          ))}
        </ul>
      )}
      <div className="mt-3 flex justify-end">
        <Button type="button" variant="default" size="xs" onClick={onClose}>关闭</Button>
      </div>
    </ModalShell>
  )
}

// ── 再定义草稿（LLM/规则起草 + 差异预览 + 应用）────────────────────────
function RedraftModal({ item, onClose, onDone }: { item: SkillItem; onClose: () => void; onDone: () => void }) {
  const [busy, setBusy] = useState(false)
  const [cur, setCur] = useState<{ name?: string; description?: string } | null>(null)
  const [draftName, setDraftName] = useState('')
  const [draftDesc, setDraftDesc] = useState('')
  const [source, setSource] = useState('')
  const [genAt, setGenAt] = useState('')
  const [llmHint, setLlmHint] = useState('')
  const [err, setErr] = useState('')
  const [msg, setMsg] = useState('')

  const gen = async (useLlm: boolean) => {
    setBusy(true); setErr(''); setMsg(''); setLlmHint('')
    try {
      const r = await hubPost<{ current?: { name?: string; description?: string }; proposed?: { name?: string; description?: string }; source?: string; llm_error?: string }>(
        skillRedraft(item.id), { llm: useLlm })
      setCur(r?.current ?? null)
      setDraftName(r?.proposed?.name ?? item.name ?? '')
      setDraftDesc(r?.proposed?.description ?? '')
      setSource(r?.source ?? 'rules')
      // 即使草稿内容与当前一致，也要有可见反馈（否则看起来"点了没反应"）
      setGenAt(new Date().toLocaleTimeString())
      setLlmHint(r?.llm_error ?? '')
    } catch (e) { setErr(e instanceof Error ? e.message : String(e)) }
    finally { setBusy(false) }
  }
  useEffect(() => { void gen(false) }, [item.id]) // eslint-disable-line react-hooks/exhaustive-deps

  const apply = async () => {
    setBusy(true); setErr(''); setMsg('')
    try {
      // 【2026-10-28 修】此前这里 PATCH /api/skills-mgmt/<id>，而该接口的白名单
      // 自 G1-B/M0 起**不含** description/description_zh ⇒ 后端 200、界面提示成功、
      // 说明却一字未变（用户实测）。再定义的合法写路径是 skill.md front matter：
      // 走专用 redraft/apply（没有文件轨时后端 409 并给出补轨指引）。
      const r = await hubPost<{ ok?: boolean; applied?: string[]; error?: string }>(
        skillRedraftApply(item.id),
        { name: draftName.trim(), description_zh: draftDesc.trim(), source: source || 'rules' },
      )
      if (r?.ok === false) throw new Error(r.error ?? '应用失败')
      // 应用后仍自动重新评审-评估（与旧行为一致；旧行为只是写错了落库字段）
      await hubPost(skillAssess(item.id))
      const label = (f: string) => (f === 'description_zh' ? '中文说明' : f === 'name' ? '展示名' : f)
      const applied = (r?.applied ?? []).map(label)
      setMsg(applied.length
        ? '已写入 ' + applied.join(' / ') + '（skill.md）并重新评审-评估。'
        : '草稿与当前内容一致，没有字段被写入。')
      onDone()
    } catch (e) { setErr(e instanceof Error ? e.message : String(e)) }
    finally { setBusy(false) }
  }

  return (
    <ModalShell title={`再定义草稿 · ${item.name || item.id}`} onClose={onClose}>
      <p className="mb-2 text-caption leading-relaxed text-slate-500">
        起草新的中文说明/展示名（LLM 不可用自动回退规则草稿），右侧可编辑；应用后自动重新评审-评估。
      </p>
      <div className="mb-2 flex flex-wrap items-center gap-1.5">
        <Button type="button" variant="default" size="xs" onClick={() => void gen(false)} disabled={busy} title="规则起草（快、确定）">规则起草</Button>
        <Button type="button" variant="accent" size="xs" onClick={() => void gen(true)} disabled={busy} title="尝试用 LLM 起草（失败回退规则）">LLM 起草</Button>
        {source && <span className="text-micro text-slate-600">来源：{source === 'llm' ? 'LLM' : '规则'}</span>}
        {genAt && <span className="text-micro text-slate-600">· 最近生成 {genAt}</span>}
        <span className="ml-auto text-micro text-slate-600">LLM 不可用会自动回退规则草稿</span>
      </div>
      {llmHint && (
        <p className="mb-2 rounded-md border border-amber-800/60 bg-amber-950/20 px-2 py-1 text-caption text-amber-300">
          LLM 起草未生效：{llmHint}
        </p>
      )}
      {err && <p className="mb-2 text-caption text-red-400">{err}</p>}
      {msg && <p className="mb-2 rounded-md border border-emerald-800/60 bg-emerald-950/30 px-2 py-1 text-caption text-emerald-300">{msg}</p>}
      <div className="mb-2 grid gap-2 md:grid-cols-2">
        <div>
          <div className="mb-1 text-micro uppercase tracking-wider text-slate-500">当前</div>
          <div className="rounded-md border border-slate-800 bg-slate-950/40 p-2 text-caption text-slate-500">
            <div className="mb-1 font-medium text-slate-300">{cur?.name ?? item.name}</div>
            <div className="whitespace-pre-wrap">{cur?.description ?? '（无说明）'}</div>
          </div>
        </div>
        <div>
          <div className="mb-1 text-micro uppercase tracking-wider text-slate-500">草稿（可编辑）</div>
          <Input size="sm" value={draftName} onChange={(e) => setDraftName(e.target.value)} placeholder="展示名" />
          <Textarea size="sm" className="mt-1 font-mono" rows={6} value={draftDesc}
            onChange={(e) => setDraftDesc(e.target.value)} placeholder="中文说明（≤160 字）" />
        </div>
      </div>
      <div className="mt-3 flex flex-wrap justify-end gap-2">
        <Button type="button" variant="default" size="xs" onClick={onClose}>取消</Button>
        <Button type="button" variant="accent" size="xs" onClick={() => void apply()} disabled={busy || !draftDesc.trim()}>
          {busy ? <Loader2 size={12} className="animate-spin" /> : <Lightbulb size={12} />} 应用草稿并评审
        </Button>
      </div>
    </ModalShell>
  )
}

// ── 全部动态（聚合时间线：评估事件 + 人工复核审计）───────────────────
function FeedModal({ onClose, onPick }: { onClose: () => void; onPick?: (skillId: string) => void }) {
  type FeedItem = { kind?: string; ts?: string; skill_id?: string; tag?: string; detail?: string }
  const PAGE = 60
  const [items, setItems] = useState<FeedItem[]>([])
  const [total, setTotal] = useState<number | null>(null)
  const [busy, setBusy] = useState(true)
  const [hasMore, setHasMore] = useState(false)
  const [err, setErr] = useState('')
  const [filterId, setFilterId] = useState('')   // 已生效的技能过滤（含匹配）
  const [draft, setDraft] = useState('')
  const baseRef = useRef<FeedItem[]>([])
  const load = useCallback(async (offset: number, append: boolean) => {
    setErr('')
    if (!append) setBusy(true)
    try {
      const q = filterId.trim() ? `&skill_id=${encodeURIComponent(filterId.trim())}` : ''
      const r = await hubGet<{ records?: FeedItem[]; total?: number }>(`${SKILLS_MGMT_ASSESS_FEED}?limit=${PAGE}&offset=${offset}${q}`)
      const recs = Array.isArray(r.records) ? r.records : []
      // total = 过滤后的**全量**行数（后端真计数，不是本页条数）；缺字段时退回旧判据
      const totalRows = typeof r.total === 'number' ? r.total : null
      const next = append ? [...baseRef.current, ...recs] : recs
      baseRef.current = next
      setItems(next)
      setTotal(totalRows)
      setHasMore(totalRows != null ? next.length < totalRows : recs.length === PAGE)
    } catch (e) { setErr(`动态加载失败：${e instanceof Error ? e.message : String(e)}`) }
    finally { setBusy(false) }
  }, [filterId])
  useEffect(() => { void load(0, false) }, [load])
  const applyFilter = () => setFilterId(draft.trim())
  // 【2026-10-28】「评估动态」与「评审动态」不是两套数据（feed = 评估事件 + 复核审计），
  // 只是同一事件流的两个入口。这里按数据源拆 3 个 TAB，把两个入口收成一个「动态中心」；
  // 默认「全部」保持旧行为，kind 由 feed 自带（assess/audit），不需要后端改动。
  const [kindTab, setKindTab] = useState<'all' | 'assess' | 'audit'>('all')
  const assessCount = items.filter((r) => r.kind !== 'audit').length
  const auditCount = items.length - assessCount
  const shown = kindTab === 'all' ? items : items.filter((r) => (kindTab === 'audit') === (r.kind === 'audit'))
  return (
    <ModalShell title="动态中心（评估 + 人工复核）" onClose={onClose}>
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <span className="text-caption text-slate-500">
          {total != null ? `共 ${total} 条 · 已加载 ${items.length} 条` : `已加载 ${items.length} 条`}（时间倒序，分页加载）
        </span>
        <div className="flex items-center gap-1" role="tablist" aria-label="动态类型">
          {([
            ['all', '全部', items.length],
            ['assess', '评估', assessCount],
            ['audit', '人工复核', auditCount],
          ] as const).map(([key, label, n]) => (
            <Button key={key} type="button" role="tab" aria-selected={kindTab === key} size="xs"
              variant={kindTab === key ? 'accent' : 'default'}
              onClick={() => setKindTab(key)}
              hint={'切换到「' + label + '」列表；只改当前视图'}>
              {label}（{n}）
            </Button>
          ))}
        </div>
        <Input
          size="sm" className="mb-0! w-44"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter') applyFilter() }}
          placeholder="按技能 id 过滤（含匹配）"
        />
        <Button type="button" variant="default" size="xs" onClick={applyFilter} hint="按技能 id 过滤动态">
          <Filter size={11} /> 过滤
        </Button>
        {filterId && (
          <Button type="button" variant="default" size="xs" onClick={() => { setDraft(''); setFilterId('') }} hint="清除过滤">
            <X size={11} /> 清除
          </Button>
        )}
        <Button type="button" variant="default" size="xs" onClick={() => void load(0, false)}>
          <RefreshCw size={11} /> 刷新
        </Button>
      </div>
      {filterId && <p className="mb-1 text-micro text-cyan-400/80">当前过滤：skill_id 含 “{filterId}”</p>}
      {err && <p className="mb-2 text-caption text-red-400">{err}</p>}
      {busy ? (
        <div className="flex items-center gap-2 py-4 text-caption text-slate-500"><Loader2 size={12} className="animate-spin" /> 加载中…</div>
      ) : shown.length === 0 ? (
        <p className="py-4 text-caption text-slate-500">{items.length === 0 ? '暂无动态。' : '该类型暂无记录（切到「全部」看看）。'}</p>
      ) : (
        <ul className="max-h-104 space-y-1 overflow-y-auto pr-1">
          {shown.map((r, i) => (
            <li key={`${r.ts}-${i}`} className="flex items-start gap-2 rounded-md border border-slate-800 bg-slate-950/40 px-2 py-1.5 text-caption">
              {chip(r.kind === 'audit' ? '审计' : '评估', r.kind === 'audit' ? 'bg-amber-500/10 text-amber-400 border-amber-800/60' : 'bg-cyan-500/10 text-cyan-400 border-cyan-800/60')}
              {onPick && r.skill_id ? (
                <Button aria-label="在下方资产表中定位该技能（存在则展开报告并滚动定位）" type="button" onClick={() => onPick(r.skill_id ?? '')} className="shrink-0" hint="在下方资产表中定位该技能（存在则展开报告并滚动定位）" variant="accent" size="xs">
                  {r.skill_id}
                </Button>
              ) : (
                <span className="shrink-0 text-slate-300">{r.skill_id ?? '-'}</span>
              )}
              {r.tag && <span className={r.tag === 'block' ? 'text-red-400' : r.tag === '强制发布' ? 'text-amber-300' : 'text-emerald-400'}>{r.tag}</span>}
              <span className="min-w-0 flex-1 text-slate-500">{r.detail}</span>
              <span className="shrink-0 font-mono text-micro text-slate-600">{r.ts ?? ''}</span>
            </li>
          ))}
        </ul>
      )}
      <div className="mt-3 flex flex-wrap justify-end gap-2">
        {hasMore && (
          <Button type="button" variant="default" size="xs" onClick={() => void load(baseRef.current.length, true)} disabled={busy}>
            {busy ? <Loader2 size={11} className="animate-spin" /> : <ChevronDown size={11} />} 加载更多
          </Button>
        )}
        <Button type="button" variant="default" size="xs" onClick={onClose}>关闭</Button>
      </div>
    </ModalShell>
  )
}

// ── 斜杠命令（Slash 解析器入口：info/versions/execute/params）─────────────
function CommandModal({ item, onClose, onDone }: { item: SkillItem; onClose: () => void; onDone?: () => void }) {
  const [cmd, setCmd] = useState('info')
  const [scriptName, setScriptName] = useState('main.py')
  const [paramsText, setParamsText] = useState('')
  const [out, setOut] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const run = async () => {
    setBusy(true); setErr(''); setOut('')
    const body: Record<string, unknown> = { command: cmd }
    if (cmd === 'execute') {
      body.script_name = scriptName || 'main.py'
      try { body.params = paramsText.trim() ? JSON.parse(paramsText) : {} } catch { setErr('params 需为合法 JSON'); setBusy(false); return }
    }
    if (cmd === 'params') {
      try { body.params = paramsText.trim() ? JSON.parse(paramsText) : {} } catch { setErr('patch 需为合法 JSON'); setBusy(false); return }
    }
    try {
      const r = await hubPost<{ ok?: boolean; error?: string }>(skillSlash(item.id), body)
      setOut(JSON.stringify(r, null, 2).slice(0, 3000))
      // 成功执行/打补丁后刷新父级行数据（启用状态、描述等可能已变化）
      if (r && r.ok !== false) onDone?.()
    } catch (e) { setErr(e instanceof Error ? e.message : String(e)) }
    finally { setBusy(false) }
  }
  return (
    <ModalShell title={`斜杠命令 · ${item.name || item.id}`} onClose={onClose}>
      <p className="mb-2 text-caption text-slate-500">技能库已接入统一 Slash 解析器（/api/skills-mgmt/slash/&lt;id&gt;）——直接执行 info / versions / execute / params。</p>
      <div className="mb-2 flex flex-wrap items-center gap-1.5">
        {['info', 'versions', 'execute', 'params'].map((c) => (
          <Button key={c} type="button" size="xs" variant={cmd === c ? 'accent' : 'default'}
            onClick={() => setCmd(c)}
            hint={'切换到 ' + c + ' 命令页；切换本身不会执行，执行需另点下方按钮'}>{c}</Button>
        ))}
      </div>
      {cmd === 'execute' && (
        <div className="mb-2 grid gap-2 md:grid-cols-2">
          <Input size="sm" value={scriptName} onChange={(e) => setScriptName(e.target.value)} placeholder="script_name（默认 main.py）" />
          <Input size="sm" value={paramsText} onChange={(e) => setParamsText(e.target.value)} placeholder='params JSON，如 {"file":"a.pdf"}' />
        </div>
      )}
      {cmd === 'params' && (
        <Textarea size="sm" className="mb-2 font-mono" rows={3} value={paramsText} onChange={(e) => setParamsText(e.target.value)}
          placeholder='patch JSON，如 {"description":"…","enabled":true}' />
      )}
      {err && <p className="mb-2 text-caption text-red-400">{err}</p>}
      {out && <pre className="mb-2 max-h-56 overflow-auto rounded-md border border-slate-800 bg-slate-950/60 p-2 font-mono text-micro text-cyan-200">{out}</pre>}
      <div className="mt-3 flex justify-end gap-2">
        <Button type="button" variant="default" size="xs" onClick={onClose}>关闭</Button>
        <Button type="button" variant="accent" size="xs" onClick={() => void run()} disabled={busy}>
          {busy ? <Loader2 size={12} className="animate-spin" /> : <Zap size={12} />} 执行
        </Button>
      </div>
    </ModalShell>
  )
}

// ── 手动分类管理（重命名 / 删除；2026-12-20 后续）──────────────────────
function ManualClassesModal({ names, countOf, onClose, onRename, onDelete }: {
  names: string[]; countOf: (name: string) => number
  onClose: () => void; onRename: (oldName: string) => void; onDelete: (name: string) => void
}) {
  return (
    <ModalBase open onClose={onClose} title="管理手动分类" width="max-w-lg" scrollable closeButton>
      <p className="mb-2 text-caption leading-relaxed text-slate-400">
        只列手动新建的分类（种子类与自动建类归分类引擎，不在此改名/删除）。
        删除前须先把分类下的技能移到其它分类；重命名会连同技能归类一并迁移。
      </p>
      {names.length === 0 ? (
        <p className="py-3 text-caption text-slate-500">暂无手动新建的分类。</p>
      ) : (
        <ul className="space-y-1">
          {names.map((name) => {
            const n = countOf(name)
            return (
              <li key={name} className="flex flex-wrap items-center gap-2 rounded-md border border-slate-800 bg-slate-950/40 px-2 py-1.5">
                <span className="min-w-0 flex-1 truncate text-body text-slate-200">{name}</span>
                {chip(n > 0 ? n + ' 个技能' : '空分类',
                  n > 0 ? 'bg-cyan-500/10 text-cyan-300 border-cyan-800/60' : 'bg-slate-500/10 text-slate-400 border-slate-700')}
                <Button type="button" variant="default" size="xs" onClick={() => onRename(name)}>重命名</Button>
                <Button type="button" variant="danger-outline" size="xs" onClick={() => onDelete(name)}
                  disabled={n > 0}
                  hint={n === 0 ? '删除这个空分类（不可撤销）' : undefined}
                  title={n > 0 ? '该分类仍有 ' + n + ' 个技能：先在行内把它们移到其它分类，再回来删除' : undefined}>
                  <Trash2 size={11} /> 删除
                </Button>
              </li>
            )
          })}
        </ul>
      )}
      <div className="mt-3 flex justify-end gap-2">
        <Button type="button" variant="default" size="xs" onClick={onClose}>关闭</Button>
      </div>
    </ModalBase>
  )
}
function ModalShell({ title, onClose, children }: { title: string; onClose: () => void; children: React.ReactNode }) {
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-6" onClick={onClose}>
      <div className="max-h-[85vh] w-full max-w-xl overflow-y-auto rounded-xl border border-slate-700 bg-slate-900 p-5 shadow-2xl" onClick={(e) => e.stopPropagation()}>
        <h3 className="mb-3 text-body font-semibold text-slate-100">{title}</h3>
        {children}
      </div>
    </div>
  )
}
function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="mb-2.5 block">
      <span className="mb-1 block text-caption text-slate-400">{label}</span>
      {children}
    </label>
  )
}
