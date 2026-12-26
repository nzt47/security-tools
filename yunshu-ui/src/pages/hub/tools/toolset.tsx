/**
 * 工具集 —— 按【四能力平面】分组的工具配置 / 启停
 *
 * 数据源：
 *   - TOOLS_CONFIG        工具列表 + 启用状态 + 调用次数（plugins/skills.py）
 *   - TOOLS_TOGGLE        启停
 *   - AGENT_LINES_PLANES  治理元数据（plane/effect/risk/needs_approval）+ 平面分类法
 *                               + 每行 `callability`（「可被 LLM 调用」统一标注）与
 *                                 `callability_marks` / `callability_note`（三档标识图例）
 *   - SKILLS_MGMT_USAGE_STATS?days=7  工具级使用台账（`tools` 段，stage=tool，2026-10-29）
 *                               失败独立降级：拿不到就整列显示 '-'（不假装 0 次）
 *
 * 【为什么工具行上要标"可调用性"】
 *   plane/effect/risk 回答的是"这工具能造成多大后果"，回答不了"模型到底能不能自己发起调用"：
 *   后者由声明 llm_callable / callable_mode / schema / 执行器 / 权限策略**五条共同**决定。
 *   三档标识（✅ 可调用 / ⚠️ 条件可调用 / ❌ 不可调用）与判定同源，直接取自后端，
 *   本页不重算 —— 悬浮说明给出 reason / conditions / notes / 权限 / 执行器。
 *   【退化】`callability` 为 `{}`（旧后端或清单不可用）时不显示徽章，界面与加标注之前一致。
 *
 * 【为什么要按平面分组】
 *   旧的"分类"是学科轴（web/file/code/system…），它回答了"这工具是干什么的"，
 *   但回答不了"它能造成多大后果"。四能力平面是**治理轴**：
 *     resident 常驻 / perceive 感知 / act 行动 / govern 治理（改自身能力集 = 审批边界）
 *   所以本页同时展示 effect（效果上限）与 risk（风险），并把 govern 平面单独置于末尾
 *   并标注"需审批"，让人一眼看见哪些工具能改变云枢自己。
 *
 * 两个接口任一失败都降级：没有治理元数据时只显示旧口径（分类 + 启停），不白屏。
 */
import { useEffect, useMemo, useState } from 'react'
import { hubHref } from '../../../workbench/hubNav'
import { ShieldAlert, Trash2 } from 'lucide-react'
import { Badge, Button, CallabilityBadge, Card, DataTable, ErrorBox, hubGet, hubPost, Loading, Notice, RefreshHint, SectionTitle, Switch } from '../components/ui'
import { callabilityCounts, callabilityLegend, hasCallabilityMark, type CallabilityInfo } from '@/lib/callability'
import DescriptionCell from '@/components/DescriptionCell'
// 行内按钮形状与技能中心/工作流同一口径（2026-11-08：三张表按钮大小不一，统一到 lib/tableActions）
import { TABLE_BTN_DANGER } from '@/lib/tableActions'
// 深链里的名字常是作业/卡片 id（连字符），注册表里是下划线 —— 归一与查行见叶子模块
import { findToolByName } from '@/lib/toolName'
// 【P1-front 第四批】后端 GET /api/tools/config 已带 X-Envelope: v2，改用显式信封解析。
// 同页的 AGENT_LINES_PLANES（治理元数据）尚未迁移，继续走 hubGet 的旧解析。
import { getEnvelope } from '@/api/envelope'
import ConfirmDialog from '@/components/ConfirmDialog'

import {
  AGENT_LINES_PLANES,
  SKILLS_MGMT_USAGE_STATS,
  TOOLS_CONFIG,
  TOOLS_TOGGLE,
  TOOLS_REMOVE_RUNTIME,
} from '@/api/endpoints';

interface ToolItem {
  name: string
  description?: string
  enabled?: boolean
  category?: string
  call_count?: number
  [k: string]: unknown
}

interface MetaRow {
  name: string
  plane?: string
  effect?: string
  risk?: string
  tags?: string[]
  category?: string
  needs_approval?: boolean
  internal?: boolean
  /** 该工具「可被 LLM 调用」的统一标注（可能为 `{}` = 清单不可用） */
  callability?: CallabilityInfo
}

/** 工具级使用台账（GET /api/skills-mgmt/usage/stats 的 tools 段，2026-10-29） */
interface ToolUsageRow { calls?: number; ok?: number; fail?: number; avg_ms?: number; last_error?: string }

interface PlaneDef {
  key: string
  label: string
  hint: string
  count: number
}

/** 平面展示顺序：常驻 → 感知 → 行动 → 治理；未登记归入"未声明" */
const PLANE_ORDER = ['resident', 'perceive', 'act', 'govern'] as const
const PLANE_STYLE: Record<string, { badge: 'cyan' | 'green' | 'amber' | 'red' | 'slate'; desc: string }> = {
  resident: { badge: 'cyan', desc: '每轮必发的高频基础工具' },
  perceive: { badge: 'green', desc: '只读取信息，不改变世界' },
  act: { badge: 'amber', desc: '会改变世界：写文件 / 执行 / 进程 / 出网' },
  govern: { badge: 'red', desc: '会改变云枢自身能力集 ⇒ 审批边界' },
}
const RISK_STYLE: Record<string, 'green' | 'amber' | 'red' | 'slate'> = {
  low: 'green', medium: 'amber', high: 'red', critical: 'red',
}
const EFFECT_LABEL: Record<string, string> = {
  read: '只读', write: '写入', execute: '执行', extend: '改自身',
}
/** 定位：高亮持续时长（毫秒）——横幅会一直说明"已定位到"，高亮只是放大器 */
const FOCUS_HIGHLIGHT_MS = 8000

/** 工具表各列默认宽度（px）：列宽可拖（与技能中心同口径），这些只是初值 */
const TOOL_COL_WIDTHS: Record<string, number> = {
  name: 240, description: 360, effect: 96, risk: 88, category: 110, usage: 120, enabled: 96, actions: 200,
}
/** 表格最小宽度（px）：8 列低于这个宽度就横向滚动，不把「说明」挤成一条竖线 */
const TOOL_TABLE_MIN_WIDTH = 1080
/** 定位：等待目标行画出来的帧数上限（约 0.2s@60fps）；超时如实报"没找到"，不许一直"正在定位" */
const FOCUS_RETRY_FRAMES = 12

type Merged = ToolItem & MetaRow

export default function ToolsToolset() {
  const [tools, setTools] = useState<ToolItem[]>([])
  const [meta, setMeta] = useState<Record<string, MetaRow>>({})
  const [planes, setPlanes] = useState<PlaneDef[]>([])
  const [undeclared, setUndeclared] = useState<string[]>([])
  const [metaOk, setMetaOk] = useState(true)
  /** 三档标识的图例文案与计数（后端 callability_note / callability_marks；缺失即空） */
  const [callabilityNote, setCallabilityNote] = useState('')
  const [callabilityMarks, setCallabilityMarks] = useState<Record<string, number>>({})
  const [filter, setFilter] = useState<string>('all')
  /** 近 7 天工具调用（按工具名索引；接口不可用时为空表，列显示 '-'，不影响启停） */
  const [toolUsage, setToolUsage] = useState<Record<string, ToolUsageRow>>({})
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  /** 页面内提示（操作成功的一句话结果，如「已移除 X」） */
  const [notice, setNotice] = useState('')
  /** 运行时工具移除的预览（dry_run 返回：将删的文件清单 + 是否在能力清单里） */
  const [removePreview, setRemovePreview] = useState<{
    name: string
    files: string[]
    in_manifest: boolean
    note: string
  } | null>(null)
  const [removeBusy, setRemoveBusy] = useState(false)
  /** 深链定位：`?tool=<name>`（转化评审「去工具页启用」会带过来）——滚动+高亮这一行 */
  const [focusTool, setFocusTool] = useState<string>(() => {
    try {
      const hash = window.location.hash || ''
      return new URLSearchParams(hash.split('?')[1] ?? '').get('tool') ?? ''
    } catch {
      return ''
    }
  })

  // 关键：**已经在工具页时再点深链**不会重新挂载组件（hashchange 而已），
  // 所以必须监听 hashchange 重新取 ?tool= —— 否则"点第二次没反应"（实测）。
  useEffect(() => {
    const onHash = () => {
      try {
        const v = new URLSearchParams((window.location.hash || '').split('?')[1] ?? '').get('tool') ?? ''
        setFocusState('')
        setFocusRow('')
        setFocusTool(v)
      } catch {
        /* 非法 hash：保持现状 */
      }
    }
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])
  /** 定位结果：'' 未触发 / 'found' 已高亮 / 'missing' 没这个工具（未启用/已删/拼错） */
  const [focusState, setFocusState] = useState<'' | 'found' | 'missing'>('')
  /**
   * 归一后命中的**注册表真实名**。
   *
   * 【为什么必须有这个状态】深链带过来的常是作业/卡片 id（连字符写法），而 DOM 上
   * 打标只能打在真实行上。此前 `rowProps` 用 `row.name === focusTool` 判断，
   * 连字符形态永远不相等 ⇒ 那一行**从来没被标记** ⇒ 下面的 `querySelector` 拿到 null
   * ⇒ effect 直接 return，横幅永远停在「正在定位 …」（2026-11-07 实测）。
   */
  const [focusRow, setFocusRow] = useState('')

  // 第一步：把深链里的名字解析成一行（并先把平面筛过去，避免"滚不到"）
  useEffect(() => {
    if (!focusTool || loading) return
    const row = findToolByName(tools, focusTool)
    if (!row) {
      setFocusRow('')
      setFocusState('missing')
      return
    }
    setFocusRow(row.name)
    const plane = String(meta[row.name]?.plane ?? '')
    if (plane && filter !== plane) setFilter(plane)
  }, [focusTool, loading, tools, meta, filter])

  // 第二步：等打标的那一行真的画出来再滚/高亮；画不出来就如实说"没找到"，不许一直"正在定位"
  useEffect(() => {
    if (!focusRow) return undefined
    let raf = 0
    let tries = 0
    let timer = 0
    const tick = () => {
      const el = document.querySelector('[data-focus-tool="' + focusRow + '"]')
      if (el) {
        el.scrollIntoView({ block: 'center', behavior: 'smooth' })
        el.classList.add('ring-2', 'ring-cyan-500', 'bg-cyan-500/10')
        setFocusState('found')
        timer = window.setTimeout(() => {
          el.classList.remove('ring-2', 'ring-cyan-500', 'bg-cyan-500/10')
        }, FOCUS_HIGHLIGHT_MS)
        return
      }
      if (++tries < FOCUS_RETRY_FRAMES) { raf = window.requestAnimationFrame(tick); return }
      setFocusState('missing')
    }
    raf = window.requestAnimationFrame(tick)
    return () => {
      window.cancelAnimationFrame(raf)
      window.clearTimeout(timer)
    }
  }, [focusRow, filter, loading])

  // 定位横幅：高亮 8 秒会消失，把"到底定位到没有"用文字说清楚（没找到也给原因）
  const focusBanner = focusTool ? (
    <div className="mb-3 flex flex-wrap items-center gap-2 rounded-lg border border-cyan-900/60 bg-cyan-950/20 px-3 py-1.5 text-caption">
      {focusState === 'found' ? (
        <span className="text-cyan-200">已定位到 <span className="font-mono">{focusTool}</span>（高亮 8 秒）</span>
      ) : focusState === 'missing' ? (
        <>
        <span className="text-amber-300">
          未找到工具 <span className="font-mono">{focusTool}</span> —— 已按「连字符/下划线、大小写」归一比对过。
          三种可能：① 只在 <span className="font-mono">data/tool_definitions/</span> 有 YAML，但模块没进
          <span className="font-mono"> agent/tools/custom/</span>（注册表里没有）；② 注册了但 enabled=false；
          ③ 注册名被改过。①→用「能力获取 → 转化评审 → 登记为工具」重登记；②→在下方列表启用。
        </span>
        <a href={hubHref('tools', { tab: 'governance' })}
          className="rounded border border-amber-800/70 px-2 py-0.5 text-micro text-amber-200 hover:bg-amber-950/40">
          去工具治理看注册名
        </a>
        </>
      ) : (
        <span className="text-slate-400">正在定位 <span className="font-mono">{focusTool}</span> …</span>
      )}
      <Button type="button" onClick={() => { setFocusTool(''); setFocusRow(''); setFocusState('') }} className="ml-auto" variant="default" size="xs">
        清除定位
      </Button>
    </div>
  ) : null

  const load = () => {
    setLoading(true)
    // 旧口径（启用状态）——失败则整体报错
    // 【P1-front 第四批】显式信封解析：data 就是工具数组本身（原来靠 pickList 在候选键里猜）。
    // 取不到数组时按空表处理（与 pickList 的「找不到就返回空表」语义一致）。
    getEnvelope<ToolItem[]>(TOOLS_CONFIG).then((list) => {
      setTools(Array.isArray(list) ? list : [])
      setLoading(false)
    }).catch((e) => { setError(String(e)); setLoading(false) })

    // 工具使用台账（stage=tool）——独立降级：拿不到就整列显示 '-'，不影响启停
    hubGet<{ tools?: Record<string, ToolUsageRow> }>(`${SKILLS_MGMT_USAGE_STATS}?days=7`)
      .then((r) => setToolUsage(r?.tools ?? {}))
      .catch(() => setToolUsage({}))

    // 治理元数据——独立降级：拿不到就不显示平面，不影响启停功能
    hubGet(AGENT_LINES_PLANES).then((r) => {
      const resp = r as {
        tools?: MetaRow[]
        planes?: PlaneDef[]
        tools_without_declaration?: string[]
        callability_marks?: Record<string, number>
        callability_note?: string
      }
      const map: Record<string, MetaRow> = {}
      for (const row of resp.tools ?? []) {
        if (row?.name) map[row.name] = row
      }
      setMeta(map)
      setPlanes(resp.planes ?? [])
      setUndeclared(resp.tools_without_declaration ?? [])
      setCallabilityNote(resp.callability_note ?? '')
      setCallabilityMarks(resp.callability_marks ?? {})
      setMetaOk(true)
    }).catch(() => {
      // 拿不到治理元数据 ⇒ 连带清掉图例（不留上一次的陈旧标注）
      setMetaOk(false)
      setCallabilityNote('')
      setCallabilityMarks({})
    })
  }

  useEffect(load, [])

  const toggle = async (name: string, enabled: boolean) => {
    try {
      await hubPost(TOOLS_TOGGLE, { name, enabled: !enabled })
      load()
    } catch (e) { setError(String(e)) }
  }

  /** 移除第一步：dry_run 预览（列出将删的文件 / 是否牵动能力清单） */
  const openRemove = async (name: string) => {
    setError('')
    setNotice('')
    try {
      const r = await hubPost<{
        ok?: boolean; files?: string[]; in_manifest?: boolean; note?: string; error?: string
      }>(TOOLS_REMOVE_RUNTIME, { name, dry_run: true })
      if (!r?.ok) throw new Error(r?.error || '预览失败')
      setRemovePreview({
        name,
        files: Array.isArray(r.files) ? r.files : [],
        in_manifest: !!r.in_manifest,
        note: String(r.note || ''),
      })
    } catch (e) { setError(String(e)) }
  }

  /** 移除第二步：confirm=true 真删（后端先快照，失败自动回滚） */
  const doRemove = async () => {
    const p = removePreview
    if (!p) return
    setRemoveBusy(true)
    setError('')
    try {
      const r = await hubPost<{ ok?: boolean; backup?: string; error?: string }>(
        TOOLS_REMOVE_RUNTIME, { name: p.name, dry_run: false, confirm: true })
      if (!r?.ok) throw new Error(r?.error || '移除失败')
      setNotice('已移除运行时工具 ' + p.name + '（快照：' + (r.backup || '见 data/backups') + '）')
      setRemovePreview(null)
      load()
    } catch (e) { setError(String(e)) } finally { setRemoveBusy(false) }
  }

  const merged: Merged[] = useMemo(
    () => tools.map((t) => ({ ...t, ...(meta[t.name] ?? {}) })),
    [tools, meta],
  )

  /** 按平面分组；未登记 plane 的工具单列一组（fail-closed 语义下它们不会进装配） */
  const groups = useMemo(() => {
    const byPlane = new Map<string, Merged[]>()
    for (const t of merged) {
      const p = (t.plane && PLANE_ORDER.includes(t.plane as typeof PLANE_ORDER[number])) ? t.plane : 'undeclared'
      if (!byPlane.has(p)) byPlane.set(p, [])
      byPlane.get(p)!.push(t)
    }
    const order = [...PLANE_ORDER, 'undeclared']
    return order
      .filter((p) => byPlane.has(p))
      .map((p) => ({ plane: p, rows: byPlane.get(p)!.sort((a, b) => a.name.localeCompare(b.name)) }))
  }, [merged])

  const shown = filter === 'all' ? groups : groups.filter((g) => g.plane === filter)

  /**
   * 图例：后端给了说明文案（新接口）或至少一个工具带标识时才显示。
   * 旧后端（两个字段都没有）⇒ 整行不渲染，页面与本改动之前完全一致。
   */
  const marksText = callabilityCounts(callabilityMarks)
  const anyMark = useMemo(
    () => merged.some((t) => hasCallabilityMark(t.callability)),
    [merged],
  )
  const showLegend = metaOk && (callabilityNote !== '' || marksText !== '' || anyMark)

  const columns = [
    {
      key: 'name', title: '工具', render: (r: Merged) => (
        <div>
          <div className="flex flex-wrap items-center gap-1.5 font-medium text-slate-200">
            <span>{String(r.name)}</span>
            {/* 可调用性标识：mark 缺失时该组件不渲染任何东西 */}
            <CallabilityBadge info={r.callability} name={String(r.name)} />
            {r.needs_approval && (
              <span className="inline-flex items-center gap-1 rounded-sm bg-red-500/15 px-1.5 py-0.5 text-micro text-red-300">
                <ShieldAlert size={10} /> 需审批
              </span>
            )}
            {r.internal && (
              <span className="rounded-sm bg-slate-700 px-1.5 py-0.5 text-micro text-slate-400">内部</span>
            )}
          </div>
        </div>
      ),
    },
    {
      key: 'description', title: '说明',
      // 【2026-11-07 Operator 反馈】工具表此前**没有**说明列，描述挤在「工具」列名字底下；
      // 而技能中心/工作流早就是独立「说明」列。现在三张表统一走 @/components/DescriptionCell
      // （最多 3 行 + 自动换行 + 悬停看全文），形状与字号只有一处定义。
      render: (r: Merged) => <DescriptionCell text={r.description} />,
    },
    {
      key: 'effect', title: '效果', render: (r: Merged) =>
        r.effect ? <Badge color="slate">{EFFECT_LABEL[r.effect] ?? String(r.effect)}</Badge> : '-',
    },
    {
      key: 'risk', title: '风险', render: (r: Merged) =>
        r.risk ? <Badge color={RISK_STYLE[r.risk] ?? 'slate'}>{String(r.risk)}</Badge> : '-',
    },
    {
      key: 'category', title: '分类', render: (r: Merged) =>
        r.category ? <Badge color="cyan">{String(r.category)}</Badge> : '-',
    },
    {
      key: 'usage', title: '近 7 日调用', render: (r: Merged) => {
        // 数据来自工具使用台账（stage=tool）；旧后端/接口失败 ⇒ 该工具显示 '-'，不假装 0 次
        const u = toolUsage[String(r.name)]
        if (!u || !u.calls) return <span className="text-slate-600">-</span>
        const fail = u.fail ?? 0
        return (
          <span
            className={fail ? 'text-amber-300' : 'text-slate-300'}
            title={fail
              ? `失败 ${fail} 次；最近错误：${u.last_error || '（未记录）'}`
              : `成功 ${u.ok ?? 0} 次`}
          >
            {u.calls} 次{fail ? `（失败 ${fail}）` : ''}
          </span>
        )
      },
    },
    {
      // 【2026-11-16 Owner 口径】开关就是状态列：不再用「启用/停用」文字徽章 + 另一个启停按钮
      // （那等于把同一件事写两遍，而且按钮上的"停用"会被读成动作栏里的一项）。
      key: 'enabled', title: '启用', render: (r: Merged) => (
        <Switch
          size="sm"
          checked={Boolean(r.enabled)}
          onCheckedChange={() => void toggle(String(r.name), Boolean(r.enabled))}
          label={`${r.enabled ? '停用' : '启用'}工具 ${String(r.name)}`}
        />
      ),
    },
    {
      key: 'actions', title: '操作', render: (r: Merged) => (
        <div className="flex items-center gap-1.5">
          {/* 【只给运行时登记的工具】内建工具是代码注册：删了下次启动又回来，真删必须改代码 +
              重派生五处（口径 §3.1）⇒ 页面不给按钮，避免"点了就删了"的错觉。 */}
          {r.removable && (
            <Button
              onClick={() => void openRemove(String(r.name))}
              variant="danger-outline" size="xs"
              hint="移除这个运行时登记的工具：台账 + YAML + 实现 + 单测 + UI 开关（先预览再确认；内建工具需走 PR）"
            >
              <Trash2 size={11} /> 移除
            </Button>
          )}
        </div>
      ),
    },
  ]

  return (
    <div className="p-6">
      <SectionTitle
        title="工具集"
        description="按四能力平面分组的工具总览：常驻 / 感知 / 行动 / 治理（治理平面 = 审批边界）"
      />
      {error && <div className="mb-4"><ErrorBox message={error} /></div>}
      {notice && (
        <Notice tone="success" size="md" className="mb-4">
          {notice}
        </Notice>
      )}
      <ConfirmDialog
        open={!!removePreview}
        title="移除这个运行时工具？"
        message={
          (removePreview
            ? '将删除「' + removePreview.name + '」在台账 / YAML / 实现 / 单测里的全部落点，并清掉 UI 开关；'
              + '删前会快照到 data/backups（失败自动回滚）。已入库的内建工具不受影响。'
            : '') + (removePreview?.note ? ' ' + removePreview.note : '')
        }
        details={removePreview ? removePreview.files : []}
        confirmText="移除"
        danger
        loading={removeBusy}
        onCancel={() => setRemovePreview(null)}
        onConfirm={() => void doRemove()}
      />

      {!metaOk && (
        <Notice tone="warning" size="md" className="mb-4">
          未取到治理元数据（/api/agent-lines/planes 不可用），当前仅显示旧口径的分类与启停状态。
        </Notice>
      )}

      {undeclared.length > 0 && (
        <Notice tone="danger" size="md" className="mb-4">
          以下工具缺少 plane/effect/risk 声明，主线装配会 fail-closed 拒绝它们：
          {undeclared.join('、')}
        </Notice>
      )}

      {/* 平面筛选 */}
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <Button
          size="sm"
          variant={filter === 'all' ? 'default' : 'ghost'}
          className={filter === 'all' ? 'bg-muted' : undefined}
          onClick={() => setFilter('all')}
          hint={'显示全部工具（' + merged.length + ' 项）；只改当前筛选'}
        >
          全部 {merged.length}
        </Button>
        {groups.map((g) => {
          const def = planes.find((p) => p.key === g.plane)
          const style = PLANE_STYLE[g.plane]
          return (
            <Button 
              key={g.plane}
              size="sm"
              variant={filter === g.plane ? 'default' : 'ghost'}
              className={filter === g.plane ? 'bg-muted' : undefined}
              onClick={() => setFilter(g.plane)}
              hint= {def?.hint ?? style?.desc ?? ''}
            >
              {def?.label ?? (g.plane === 'undeclared' ? '未声明' : g.plane)} {g.rows.length}
            </Button>
          )
        })}
      </div>

      {/* 可调用性图例：三档标识均为后端判定结果的直接映射，此处只做说明 */}
      {showLegend && (
        <div className="mb-4 flex flex-wrap items-center gap-x-2 gap-y-1 text-caption text-slate-500">
          <span className="text-slate-400">可调用性标识</span>
          <span>{callabilityLegend(callabilityNote)}</span>
          {marksText && <span className="ml-auto text-slate-500">{marksText}</span>}
        </div>
      )}

      {focusBanner}
      {/* 【2026-11-30】刷新时让列表常驻：整块换 Loading 会把内容卸载 ⇒ 页面高度塌陷 ⇒ 浏览器把 scrollTop 夹到 0，
          表现就是"点完开关自己跳回顶部"。首次加载（还没有任何工具）才用大占位。 */}
      {loading && tools.length > 0 ? <div className="mb-2"><RefreshHint /></div> : null}
      {loading && tools.length === 0 ? <Loading /> : (
        <div className="space-y-5">
          {shown.map((g) => {
            const def = planes.find((p) => p.key === g.plane)
            const style = PLANE_STYLE[g.plane]
            return (
              <Card key={g.plane}>
                <div className="mb-3 flex items-center gap-2 px-1">
                  {style
                    ? <Badge color={style.badge}>{def?.label ?? g.plane}</Badge>
                    : <Badge color="slate">未声明平面</Badge>}
                  <span className="text-xs text-slate-500">
                    {def?.hint ?? style?.desc ?? '无治理声明 —— 主线装配会拒绝这些工具'}
                  </span>
                  <span className="ml-auto text-xs text-slate-500">{g.rows.length} 个</span>
                </div>
                <DataTable data={g.rows} keyField="name" columns={columns}
                  // 列宽可自由拖动（与技能中心同一份实现）：8 列在宽屏上按默认宽度铺开，窄屏横向滚动
                  resizable
                  colStore="yunshu.tools.table.cols.v1"
                  colWidths={TOOL_COL_WIDTHS}
                  minWidth={TOOL_TABLE_MIN_WIDTH}
                  rowProps={(row) => (row.name === focusRow ? { 'data-focus-tool': row.name } : {})} />
              </Card>
            )
          })}
          {shown.length === 0 && (
            <Card><div className="p-4 text-sm text-slate-400">该平面下暂无工具。</div></Card>
          )}
        </div>
      )}
    </div>
  )
}
