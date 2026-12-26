/**
 * 装配车间 —— 分身创建与组装（多 agent 设计系统）
 * ------------------------------------------------------------------
 * 【2026-10-08 组装台：本页成为「分身装配」的唯一入口】**三个视图**（2026-12-13 合并后）：
 *   ① 分身        —— 存活分身列表 / 销毁 + 生效徽章（`/api/subagent/*`）；
 *   ② 组装台      —— 六步拼装 + **主权清单**（后端三态投影）+ 装配预览（真实请求体），
 *                     取代原「创建分身」四格弹表单（**唯一创建入口**）；
 *   ③ 带走/自复制 —— 把一个分身打包导出 bundle / 从包导入（原独立导航项「系统自我复制」，
 *                     2026-10-15 并入本页 —— 后端契约本就是 `/api/subagent/<name>/bundle`，
 *                     讲的是同一件事的两端："装一个"与"把它带走"）；
 *   （原 ④ 主线档案 / ⑤ 主线 × 四面 于 2026-12-13 并成组装台的内层页签「主线模板」「主线 × 四面」：
 *     它们本是"装一个分身"的素材与总览，并列成顶层页签会让人觉得是另外两件事。）
 *
 * 【为什么把"创建"搬进组装台】原创建表单把"主权二十面"压成四个输入框，其中
 * `memory_provider` / `tool_sources` **没有任何运行时消费者**（只进状态与热更新日志）。
 * 组装台把每一面的真实状态（拥有 / 声明未接线 / 未做）由后端投影摆出来，并把
 * "装配预览 = 真实请求体"钉成同源 —— 表单承诺与运行时事实不再各说各话。
 * 权威设计见 `docs/主权分身_维度与组装页设计_20261008.md`。
 *
 * 【Tab 选择记忆】与「工具调用」Tab 容器同款：localStorage 记住上次视图，非法值回落
 * 「分身」。注意两个 key 是**分开的**（`yunshu.workshop.view` 与本页无关的
 * `yunshu.tools.tab`）：原「工具调用 → 主线管理」Tab 被摘掉后，那边记忆里残留的
 * `'lines'` 会在**那边**回落成「工具集」（由 `tools/index.test.tsx` 钉住），
 * 不会漂移到本页；本页视图 id 复用 `'lines'` 只是名字相同，两处互不影响。
 */
import { Suspense, lazy, useCallback, useEffect, useState } from 'react'
import type { LucideIcon } from 'lucide-react'
import { BookOpen, Hammer, Loader2, Package, RotateCcw, Trash2, Users } from 'lucide-react'
import { Button, Card, Loading, ErrorBox, DataTable, Badge, Input, ModalBase, Notice, PageTabsHeader, SectionTitle, Tabs, hubGet, hubPost } from '../components/ui'

import SubagentRowActions from './SubagentRowActions'
// 分身身份与运行：bundle 种子/导入/离线运行/三种包对照（2026-12-06 从带走页搬来）
import SubagentBundlePanels from '@/components/SubagentBundlePanels'
// 弹窗组件放 components/（口径：src/pages/** 多一个 .tsx 会让 reports/ui_reachability.json 漂移 ⇒ CI 红）
import TaskBoardHelp from '@/components/TaskBoardHelp'
import {
  SUBAGENT_BOARD,
  SUBAGENT_DELEGATE,
  SUBAGENT_LIST,
  SUBAGENT_RUNS,
  subagentBoardAck,
  subagentBoardClaim,
  subagentBoardHandoff,
  subagentBoardRelease,
  subagentDestroyByName,
  subagentRunInterrupt,
  subagentRunMessage,
  subagentRunResume,
} from '@/api/endpoints';
// 【P1-front 第三批】后端 GET /api/subagent/list 已带 X-Envelope: v2，改用显式信封解析。
import { getEnvelope } from '@/api/envelope';

interface Subagent {
  name: string
  model_id?: string
  memory_provider?: string
  /** 后端 `memory_view`：生效档位 / 域（含 topics 白名单）/ 降级（**不含记忆正文**） */
  memory?: {
    mode?: string
    scope?: { topics?: string[] }
    /** 顶层可装载主题类（与记忆档位无关） */
    topics?: string[]
    provider?: string
    error?: string
    degraded?: string
  }
  status?: string
  tool_sources?: string[]
  tags?: string[]
  /** 后端补的"实际会用哪个模型"（三档来源，见 agent/subagent/llm_factory.py） */
  llm?: SubagentLlm
  /** 后端补的"角色生效情况"（受控模板 / 档位 / 红档，见 agent/subagent/role_templates.py） */
  role?: SubagentRole
  [k: string]: unknown
}

/** 逐分身的模型生效情况（后端 `resolve_subagent_llm(...).to_dict()`） */
interface SubagentLlm {
  /** 配置里点的模型名（空 = 跟随母体） */
  requested?: string
  /** **实际生效**的模型名（取自实例本身，不取配置） */
  model?: string
  /** inherit=跟随母体 / explicit=指定且已派生 / fallback-after-error=指定未生效已回退 */
  source?: string
  error?: string
  /** 实际生效的生成温度；null/undefined = **未干预**执行器默认（不是 0.0） */
  temperature?: number | null
}

/** 逐分身的角色生效情况（后端 `resolve_subagent_role(...).to_dict()`，**不含自由文本正文**） */
interface SubagentRole {
  /** 生效的受控模板 id；空 = 未装角色（system prompt 与改动前逐字相同） */
  template?: string
  /** template / template+text / full-system */
  tier?: string
  /** 片段来源（如 role_template:code_review；未装角色为空） */
  source?: string
  /** 角色片段字符数（不是配置里那串声明的长度） */
  fragment_chars?: number
  /** 追加进 ②约束 的行数（template+text 档为 1，其余为 0） */
  constraints?: number
  /** 该档位是否必须留审计（非默认档 = true） */
  audit_required?: boolean
  /** 是否红档（full-system：自由文本进 system prompt） */
  red?: boolean
  /** 解析失败原因（非空 = 这份配置在委派时会被拒） */
  error?: string
}

/** 部署级角色事实（`GET /api/subagent/list` 的 `role` 段，后端 `role_catalog()`） */
interface RoleCatalog {
  templates?: { id?: string; title?: string; body?: string; note?: string }[]
  tiers?: { value?: string; label?: string; semantics?: string; red?: boolean; audit?: boolean }[]
  default_tier?: string
  role_text_max_chars?: number
  /** 分身身份提示词方案库（按角色类型分组；编辑角色弹窗据此给"一键填入"） */
  prompt_sets?: {
    role_id?: string
    role_title?: string
    sets?: { id?: string; title?: string; scene?: string; body?: string; chars?: number }[]
  }[]
}

/** 部署级 LLM 事实 + 可选模型清单（`GET /api/subagent/list` 的 `llm` 段） */
interface DeploymentLlm {
  model?: string
  provider?: string
  /** 只列"有出处"的模型名（部署默认 + 已声明），**不是**一份模型目录 */
  options?: { model?: string; source?: string }[]
}

/** `GET /api/subagent/list` 的业务载荷（后端：`{ok, subagents, count, channel, llm}`）。
 *
 * `count` / `channel` / `llm` 本页此前不读，但**必须**在类型里保留 ——
 * 它们是后端契约的一部分（`channel` 用于"通道不可用时提前提示"，`llm` 用于
 * "这个分身实际跑哪个模型 + 我能填哪些模型名"），前端不读不等于可以删。
 */
interface SubagentList {
  ok?: boolean
  subagents?: Subagent[]
  count?: number
  channel?: Record<string, unknown>
  llm?: DeploymentLlm
  role?: RoleCatalog
}

/** 模型来源徽章（三档与后端 `source` 一一对应；"未生效"必须是红档，不许静默） */
function LlmSourceBadge({ llm }: { llm?: SubagentLlm }) {
  if (!llm) return null
  const source = String(llm.source || '')
  if (source === 'explicit') return <Badge color="green">指定模型</Badge>
  if (source === 'inherit') return <Badge color="slate">跟随母体</Badge>
  return <Badge color="red">指定未生效</Badge>
}

/** 角色档位徽章（默认档 = 受控模板；红档 = full-system，自由文本进 system prompt） */
function RoleBadge({ role }: { role?: SubagentRole }) {
  if (!role) return null
  if (role.error) return <Badge color="red">角色配置无效</Badge>
  if (!role.template) return <Badge color="slate">未装角色</Badge>
  if (role.red) return <Badge color="red">红档·自由文本进系统提示词</Badge>
  if (role.tier === 'template+text') return <Badge color="amber">模板+文本（进约束）</Badge>
  return <Badge color="slate">受控模板</Badge>
}

/** 顶层视图键（= 原导航/Tab 身份，便于对照历史记录） */
export type WorkshopView = 'agents' | 'assembly' | 'replicate'

/**
 * 组装台里的三个内层页签。
 * 【2026-12-13 Owner】原来的「主线档案」「主线 × 四面」两个顶层页签并进这里：
 *   同页并列四个页签（分身 / 组装台 / 带走 / 主线档案 / 主线 × 四面）看着像五件事，
 *   其实后两个只是「装一个分身」的素材与总览。
 */
export type AssemblyPane = 'create' | 'lines' | 'faces'

export interface WorkshopViewDef {
  id: WorkshopView
  label: string
  icon: LucideIcon
  hint: string
}

/** 三个视图：先有分身 → 再装一个（含模板）→ 装好带走 */
export const WORKSHOP_VIEWS: WorkshopViewDef[] = [
  { id: 'agents', label: '分身', icon: Users, hint: '存活分身列表与销毁（生效模型 / 角色来源见表中徽章；离线包构建已移到「带走 / 自复制」）' },
  { id: 'assembly', label: '组装台', icon: Hammer, hint: '新建分身（六步 + 主权清单 + 装配预览）· 主线模板（原主线档案）· 主线 × 四面' },
  { id: 'replicate', label: '带走 / 自复制', icon: Package, hint: '两种带走包 + 内容目录；离线依赖/CPython 与分身身份也在这里选（服务端后台构建，可取消）' },
]

/** 组装台内层页签（顺序 = 装 → 给它配哪套能力 → 横向看四个面） */
export const ASSEMBLY_PANES: { id: AssemblyPane; label: string; hint: string }[] = [
  { id: 'create', label: '新建分身', hint: '六步拼装一个主权分身：主权清单（三态）+ 装配预览（真实请求体）' },
  { id: 'lines', label: '主线模板', hint: '分身与母体共用的装配档：权重 / 核心工具 / 效果上限 / 技能包 / 提示词 / 窗口，含实时装配预览' },
  { id: 'faces', label: '主线 × 四面', hint: '一条主线在工具 / 技能 / 提示词 / 分身四个面上的横向对比' },
]

/** 旧顶层视图 id →（新顶层视图, 组装台内层）。旧深链与 localStorage 里的 `lines` / `line-assembly` 照旧能用。 */
const LEGACY_VIEW: Record<string, { view: WorkshopView; pane?: AssemblyPane }> = {
  lines: { view: 'assembly', pane: 'lines' },
  'line-assembly': { view: 'assembly', pane: 'faces' },
}

/** 视图选择记忆（会话级偏好；刷新/重开不跳回第一个视图） */
export const WORKSHOP_VIEW_STORAGE_KEY = 'yunshu.workshop.view'

export const isWorkshopView = (v: unknown): v is WorkshopView =>
  typeof v === 'string' && WORKSHOP_VIEWS.some((t) => t.id === v)

/** 把任意历史值解析成（视图, 内层页签）；认不出返回 null（调用方回落到「分身」） */
export function parseWorkshopView(v: unknown): { view: WorkshopView; pane: AssemblyPane } | null {
  if (typeof v !== 'string' || !v) return null
  if (isWorkshopView(v)) return { view: v, pane: 'create' }
  const legacy = LEGACY_VIEW[v]
  if (legacy) return { view: legacy.view, pane: legacy.pane || 'create' }
  return null
}

/** URL 里的 ?tab=（深链/摘要「去看」写进来的；旧链接可能是 lines / line-assembly）
 *
 *  【必须读 hash 而不是 search】本应用是 **hash 路由**（`#/workbench?panel=...&tab=...`，
 *  见 `useNavUrlSync` / `navStore`）：参数在 hash 里，`window.location.search` 永远是空。
 *  2026-12-13 第一次写这段时就栽在这（真机深链落回了「新建分身」），所以两条都读、hash 优先。
 */
function readUrlView(): { view: WorkshopView; pane: AssemblyPane } | null {
  try {
    const raw = String(window.location.hash || '')
    const q = raw.indexOf('?')
    const fromHash = q >= 0 ? new URLSearchParams(raw.slice(q + 1)).get('tab') : null
    const fromSearch = new URLSearchParams(window.location.search || '').get('tab')
    return parseWorkshopView(fromHash || fromSearch)
  } catch {
    return null
  }
}

function readSavedView(): { view: WorkshopView; pane: AssemblyPane } {
  try {
    // 两个 key 分开：本页的视图记忆与「工具调用」的 Tab 记忆互不影响
    // （那边残留的 'lines' 在那边回落「工具集」，见 tools/index.test.tsx）
    // 本页旧值 'lines' / 'line-assembly' 由 parseWorkshopView 映射到组装台内层页签。
    const v = localStorage.getItem(WORKSHOP_VIEW_STORAGE_KEY)
    return parseWorkshopView(v) || { view: 'agents', pane: 'create' }
  } catch {
    return { view: 'agents', pane: 'create' }
  }
}

const AssemblyConsole = lazy(() => import('./assembly'))
// 带走/自复制：原独立导航项「系统自我复制」（pages/hub/workshop/replicate）并入本页第 3 视图
const ReplicateView = lazy(() => import('./replicate'))
const AgentLinesView = lazy(() => import('./agent-lines'))
const LineAssemblyView = lazy(() => import('./line-assembly'))

export interface WorkshopAgentsProps {
  /** `initialView` 优先于 URL 的 ?tab=，URL 优先于 localStorage 记忆；非法值回落「分身」；
   *  旧 id 'lines' / 'line-assembly'（含 URL 与记忆里的旧值）落到组装台对应内层。 */
  initialView?: WorkshopView | 'lines' | 'line-assembly'
}

// ═══════════════════════════════════════════════════════════
//  ① 分身：创建 / 列表 / 销毁（本页原有内容，一字未改语义）
// ═══════════════════════════════════════════════════════════

/** 正在运行的一次委派（后端 `RunRegistry.snapshot()` 的一行；运行期状态，不是历史记录） */
interface RunRow {
  run_id: string
  subagent?: string
  delegation_id?: string
  status?: string
  rounds?: number
  elapsed_s?: number
  last_output?: string
  cancelled?: boolean
  reason?: string
  /** P2-4 P0a：是否进程重启读回的历史记录（本进程运行/刚结束为 false） */
  persisted?: boolean
  /** P2-4 P1：是否带可恢复输入（旧记录无 resume_input 时为 false，不能冷恢复） */
  has_resume_input?: boolean
  name?: string
  path?: string
  started_at?: string
  resumed_from?: string
  [k: string]: unknown
}

interface RunsPayload {
  ok?: boolean
  runs?: RunRow[]
  count?: number
  running?: number
  enabled?: boolean
}

/** 运行态徽章：running=绿 / interrupted=琥珀 / failed=红 / 其余=灰（done 是刚结束的残留行） */
const RUN_STATUS_COLOR: Record<string, 'green' | 'amber' | 'red' | 'slate'> = {
  running: 'green', interrupted: 'amber', failed: 'red', done: 'slate',
}

/**
 * 「运行中」块（E2-1b）—— 正在执行的委派 + 追加指令 + 协作式打断。
 *
 * 【为什么不新增叶子页】`reports/ui_reachability.json` 按页面文件集派生，多一个 .tsx 就漂移；
 * 控制运行中的分身本就属于「分身」视图的一部分。
 * 【语义如实】send 不打断当前轮（下一轮生效）；interrupt 是协作式的（执行器在轮间结束，
 * 已产出保留），不是硬杀进程 —— 文案不能写成"立即终止"。
 * 【关闭开关】`CP_SUBAGENT_CONTROL_ENABLED=0` 时后端 404 ⇒ 本块整体隐藏（不把"未启用"报成错误）。
 */
function RunningRuns({ onError }: { onError: (msg: string) => void }) {
  const [runs, setRuns] = useState<RunRow[]>([])
  const [drafts, setDrafts] = useState<Record<string, string>>({})
  const [disabled, setDisabled] = useState(false)

  const load = useCallback(async () => {
    try {
      const d = await hubGet<RunsPayload>(SUBAGENT_RUNS)
      // 重启读回的历史（persisted=true）归下方「历史与冷恢复」块；这里只显示本进程的 run
      setRuns((Array.isArray(d?.runs) ? d.runs : []).filter((r) => r.persisted !== true))
      setDisabled(false)
    } catch (e) {
      const msg = String(e)
      // 关闭开关时后端回 404：隐藏本块即可，不弹错误（这是"关掉了"，不是"坏了"）
      if (msg.includes('404')) { setDisabled(true); setRuns([]); return }
      onError(msg)
    }
  }, [onError])

  useEffect(() => { void load() }, [load])

  // 运行中列表是"活的"：定时刷新（后端只是读快照，代价很低）
  useEffect(() => {
    if (disabled) return
    const timer = setInterval(() => { void load() }, 3000)
    return () => clearInterval(timer)
  }, [disabled, load])

  const send = async (runId: string) => {
    const text = String(drafts[runId] || '').trim()
    if (!text) return
    try {
      await hubPost(subagentRunMessage(runId), { message: text })
      setDrafts((d) => ({ ...d, [runId]: '' }))
      await load()
    } catch (e) { onError(String(e)) }
  }

  const interrupt = async (runId: string) => {
    try {
      await hubPost(subagentRunInterrupt(runId), { reason: '界面打断' })
      await load()
    } catch (e) { onError(String(e)) }
  }

  if (disabled) return null
  if (runs.length === 0) {
    return (
      <div className="mb-4 text-caption text-slate-500" data-testid="runs-empty">
        当前没有正在运行的分身（委派进行中会出现在这里，可追加指令或协作式打断）
      </div>
    )
  }

  return (
    <div className="mb-5" data-testid="running-runs">
      <SectionTitle
        title="运行中"
        description="正在执行的委派；追加指令在下一轮生效，打断为协作式（已产出保留）"
      />
      <Card>
        <DataTable
          data={runs}
          keyField="run_id"
          columns={[
            {
              key: 'run_id', title: '运行',
              render: (r) => (
                <span className="flex flex-col" data-testid={`run-row-${r.run_id}`}>
                  <span className="font-mono text-caption text-cyan-400">{r.run_id}</span>
                  <span className="text-micro text-slate-500">{String(r.subagent || r.delegation_id || '')}</span>
                </span>
              ),
            },
            {
              key: 'status', title: '状态',
              render: (r) => {
                const s = String(r.status || '')
                return <Badge color={RUN_STATUS_COLOR[s] ?? 'slate'}>{s || '?'}</Badge>
              },
            },
            { key: 'rounds', title: '轮次', render: (r) => <span className="text-xs text-slate-300">{Number(r.rounds || 0)}</span> },
            { key: 'elapsed_s', title: '耗时', render: (r) => <span className="text-xs text-slate-400">{Math.round(Number(r.elapsed_s || 0))}s</span> },
            {
              key: 'last_output', title: '最后输出',
              render: (r) => (
                <span className="line-clamp-2 max-w-xs text-caption text-slate-400" title={String(r.last_output || '')}>
                  {String(r.last_output || '（暂无）')}
                </span>
              ),
            },
            {
              key: 'actions', title: '操作',
              render: (r) => {
                const running = String(r.status) === 'running'
                return (
                  <div className="flex items-center justify-end gap-1">
                    <Input
                      size="xs"
                      className="w-48"
                      value={drafts[r.run_id] || ''}
                      placeholder="追加指令（下一轮生效）"
                      disabled={!running}
                      data-testid={`run-input-${r.run_id}`}
                      onChange={(e) => setDrafts((d) => ({ ...d, [r.run_id]: e.target.value }))}
                    />
                    <Button
                      size="xs"
                      variant="default"
                      disabled={!running}
                      data-testid={`run-send-${r.run_id}`}
                      onClick={() => send(r.run_id)}
                    >
                      发送
                    </Button>
                    <Button
                      size="xs"
                      variant="danger-outline"
                      disabled={!running}
                      data-testid={`run-interrupt-${r.run_id}`}
                      onClick={() => interrupt(r.run_id)}
                    >
                      打断
                    </Button>
                  </div>
                )
              },
            },
          ]}
        />
      </Card>
    </div>
  )
}

/** 历史 run 的开始时间（本地短格式；非法值原样显示） */
function fmtHistoryTime(value?: string): string {
  if (!value) return ''
  const d = new Date(value)
  if (Number.isNaN(d.getTime())) return value
  return d.toLocaleString('zh-CN', {
    month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false,
  })
}

/**
 * 「历史与冷恢复」块（P2-4 P1）—— 进程重启后读回的只读历史 run + 显式恢复。
 *
 * 【与「运行中」的分工】上方「运行中」块显示本进程的 run（含刚结束的行，可追加/打断）；
 * 本块只列 persisted=true 的记录（启动时从 data/subagent_runs/ 读回的历史），只读 + 恢复。
 * 【恢复语义如实】恢复 = 新建一次委派（新 run_id / 新 delegation_id，resumed_from 指向旧 run），
 * 旧 run 不改；不继承旧授权/审批/凭据，工具子集按当前调查边界默认工具重算（只读 + 隔离调查代码）；同一 run 最多 2 次。
 * 【默认关】CP_SUBAGENT_RESUME_ENABLED=0 时后端回 403 resume_disabled ⇒ 就地显示后端原因，
 * 不假装成功；运行中控制本身关了（404）则整块隐藏。
 * 【旧记录】老 meta 没有 resume_input（has_resume_input=false）⇒ 恢复按钮禁用并说明原因。
 */
function SubagentHistory({ onError }: { onError: (msg: string) => void }) {
  const [runs, setRuns] = useState<RunRow[]>([])
  const [disabled, setDisabled] = useState(false)
  const [confirmId, setConfirmId] = useState<string | null>(null)
  const [busyId, setBusyId] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const [actionNotice, setActionNotice] = useState<string | null>(null)

  const load = useCallback(async () => {
    try {
      const d = await hubGet<RunsPayload>(SUBAGENT_RUNS)
      setRuns((Array.isArray(d?.runs) ? d.runs : []).filter((r) => r.persisted === true))
      setDisabled(false)
    } catch (e) {
      const status = (e as { status?: number } | null)?.status
      if (status === 404) { setDisabled(true); setRuns([]); return }
      onError(String(e))
    }
  }, [onError])

  useEffect(() => { void load() }, [load])

  const resume = async (runId: string) => {
    setBusyId(runId)
    setActionError(null)
    setActionNotice(null)
    try {
      const r = await hubPost<{ ok?: boolean; new_run_id?: string; new_delegation_id?: string }>(
        subagentRunResume(runId), { replay: 'summary' })
      const newId = String(r?.new_run_id || r?.new_delegation_id || '')
      setActionNotice(newId
        ? `已恢复为一次新委派（新 run ${newId}）；旧记录保持不变，新委派进度见上方「运行中」`
        : '已恢复为一次新委派；旧记录保持不变，新委派进度见上方「运行中」')
      setConfirmId(null)
      await load()
    } catch (e) {
      setActionError(String((e as { message?: string } | null)?.message ?? e))
    } finally {
      setBusyId(null)
    }
  }

  if (disabled) return null

  return (
    <div className="mb-5" data-testid="subagent-history">
      <SectionTitle
        title="历史与冷恢复"
        description="重启后读回的只读历史 run；恢复 = 新建一次委派（按当前权限/只读工具集重算，不继承旧授权/凭据；需 CP_SUBAGENT_RESUME_ENABLED=1）"
      />
      {actionError && (
        <Notice tone="danger" size="sm" className="mb-1.5">
          {actionError}
        </Notice>
      )}
      {actionNotice && (
        <Notice tone="info" size="sm" className="mb-1.5">
          {actionNotice}
        </Notice>
      )}
      {runs.length === 0 ? (
        <div className="text-caption text-slate-500" data-testid="run-history-empty">
          暂无历史 run（开启 CP_SUBAGENT_PERSIST_ENABLED=1 后，重启时会读回历史记录）
        </div>
      ) : (
        <Card>
          <DataTable
            data={runs}
            keyField="run_id"
            columns={[
              {
                key: 'name', title: '名称 / 路径',
                render: (r) => (
                  <span className="flex flex-col" data-testid={`history-row-${r.run_id}`}>
                    <span className="text-body text-slate-200">{String(r.name || r.subagent || r.run_id)}</span>
                    <span className="font-mono text-micro text-slate-500">{String(r.path || r.run_id)}</span>
                    {r.resumed_from && (
                      <span className="text-micro text-slate-500">由 {String(r.resumed_from)} 恢复</span>
                    )}
                  </span>
                ),
              },
              {
                key: 'status', title: '状态',
                render: (r) => {
                  const s = String(r.status || '')
                  return <Badge color={RUN_STATUS_COLOR[s] ?? 'slate'}>{s || '?'}</Badge>
                },
              },
              {
                key: 'started_at', title: '开始',
                render: (r) => <span className="text-micro text-slate-500">{fmtHistoryTime(String(r.started_at || ''))}</span>,
              },
              { key: 'rounds', title: '轮次', render: (r) => <span className="text-xs text-slate-300">{Number(r.rounds || 0)}</span> },
              {
                key: 'last_output', title: '最后输出',
                render: (r) => (
                  <span className="line-clamp-2 max-w-xs text-caption text-slate-400" title={String(r.last_output || '')}>
                    {String(r.last_output || '（暂无）')}
                  </span>
                ),
              },
              {
                key: 'actions', title: '操作',
                render: (r) => {
                  const runId = String(r.run_id)
                  const running = String(r.status) === 'running'
                  const missing = r.has_resume_input === false
                  const busy = busyId !== null
                  const blocked = running || missing || busy
                  // 禁用态必须用原生 title 说明"为什么点不了"（自定义气泡在 disabled 元素上不触发）
                  const blockedReason = running
                    ? '该 run 仍在运行中，不能冷恢复（请用上方「运行中」块的追加/打断）'
                    : missing
                      ? '该历史记录缺少恢复输入（旧记录未落 resume_input），无法冷恢复'
                      : busy
                        ? '已有恢复在执行中，请稍候'
                        : ''
                  if (confirmId === runId) {
                    return (
                      <div className="flex flex-col items-end gap-1">
                        <span className="text-micro text-slate-400">恢复 = 新建一次委派（不继承旧授权/凭据）</span>
                        <div className="flex items-center gap-1">
                          <Button
                            size="xs"
                            variant="primary"
                            disabled={busy}
                            data-testid={`run-resume-confirm-${runId}`}
                            onClick={() => void resume(runId)}
                            hint="确认恢复：按当前调查边界工具子集新建一次委派"
                          >
                            确认恢复
                          </Button>
                          <Button
                            size="xs"
                            variant="ghost"
                            disabled={busy}
                            onClick={() => setConfirmId(null)}
                            hint="取消恢复"
                          >
                            取消
                          </Button>
                        </div>
                      </div>
                    )
                  }
                  return (
                    <div className="flex justify-end">
                      <Button
                        size="xs"
                        variant="primary"
                        data-testid={`run-resume-${runId}`}
                        disabled={blocked}
                        title={blocked ? blockedReason || undefined : undefined}
                        onClick={() => { setConfirmId(runId); setActionError(null); setActionNotice(null) }}
                        hint={blocked ? undefined : '恢复：新建一次委派，重放原目标与结果摘要（不继承旧授权/凭据）'}
                      >
                        <RotateCcw size={11} /> 恢复
                      </Button>
                    </div>
                  )
                },
              },
            ]}
          />
        </Card>
      )}
    </div>
  )
}


/** 看板一行（后端 TaskBoard.board() 的折叠当前态） */
interface BoardTask {
  task_id: string
  status?: string
  goal?: string
  owner?: string
  version?: number
  round?: number
  lease_until?: string
  updated_at?: string
  created_at?: string
  subagent?: string
  source?: string
  /** 人工「标记已处理」时间（只影响待介入视图，不改 status） */
  handled_at?: string
  handled_by?: string
  [k: string]: unknown
}

interface BoardPayload {
  ok?: boolean
  records?: BoardTask[]
  counts?: Record<string, number>
  count?: number
  /** 折叠后的**任务数**（不是事件行数；2026-12-02 修） */
  total?: number
  /** append-only 事件行数（与 total 分别披露，不再拿它冒充任务数） */
  events?: number
  /** 过滤后命中的任务数（> count 说明还有更多） */
  matched?: number
  /** 需要人介入的任务数（pending/running/failed 且未标记已处理） */
  attention?: number
  limit?: number
  /** true = 全量折叠退回 256 KiB 尾窗，此时计数只是窗口内读数 */
  truncated?: boolean
}

const BOARD_STATUS_LABELS: Record<string, string> = {
  pending: '待办', running: '进行中', done: '完成', failed: '失败', superseded: '被取代',
}

/** 状态展示顺序（与后端 STATUSES 同序） */
const BOARD_STATUS_ORDER = ['pending', 'running', 'done', 'failed', 'superseded']

const BOARD_OWNER_KEY = 'yunshu.team.owner'

/** 看板视图：服务端过滤（不是在 100 条里筛）—— 待介入 / 失败 / 全部 */
type BoardScope = 'attention' | 'failed' | 'all'

const BOARD_SCOPE_ITEMS: ReadonlyArray<{ value: BoardScope; label: string }> = [
  { value: 'attention', label: '待介入' },
  { value: 'failed', label: '失败' },
  { value: 'all', label: '全部' },
]

/** 每页条数（后端上限 200；「本页失败全部标记」也按本页） */
const BOARD_PAGE_SIZE = 100

/**
 * 「任务板」块（E2-2）—— 委派任务的全量折叠视图 + 认领 / 释放 / 交接 / 标记已处理。
 *
 * 【2026-12-02 修】旧实现只折叠 256 KiB 尾窗 ⇒ 真机 1363 个任务只显示 50 个，
 * 更早的静默消失；「共 N 条」的分母又是事件行数。现在读数由后端**全量折叠**给出，
 * 本组件只负责如实展示：任务数 / 事件行数 / 命中数 / 本页条数 / 是否退回窗口。
 * 【为什么默认「待介入」】1363 条里 done 1184 条是终态，全展开只会把待办的埋掉；
 * failed 可「标记已处理」移出视图（只加标记，**不改执行结果**）。
 * 【为什么批量标记只按本页】179 条历史 failed 逐个点不现实，但也不能一键清空全部
 * ——只清"眼前这一屏"，剩下的重新筛选后再点，动作范围始终可见。
 */
function TaskBoardPanel({ onError }: { onError: (msg: string) => void }) {
  const [tasks, setTasks] = useState<BoardTask[]>([])
  const [meta, setMeta] = useState<BoardPayload>({})
  const [scope, setScope] = useState<BoardScope>('attention')
  // 交接走弹窗（行内放「输入框 + 按钮」会把状态/认领者挤成竖排，且按钮被裁掉）
  const [handoffFor, setHandoffFor] = useState<BoardTask | null>(null)
  const [handoffTo, setHandoffTo] = useState('')
  const [disabled, setDisabled] = useState(false)
  // 【2026-12-02】联机帮助：四个动作的语义/条件/流程都在弹窗里说清（按钮本身的 title 只够一句话）
  const [helpOpen, setHelpOpen] = useState(false)
  const [me, setMe] = useState<string>(() => {
    try { return localStorage.getItem(BOARD_OWNER_KEY) || '我' } catch { return '我' }
  })

  const counts = meta.counts || {}
  const total = Number(meta.total || 0)
  const events = Number(meta.events || 0)
  const matched = Number(meta.matched ?? meta.total ?? 0)
  const shown = Number(meta.count ?? tasks.length)
  const truncated = !!meta.truncated

  const load = useCallback(async () => {
    try {
      const qs = new URLSearchParams({ limit: String(BOARD_PAGE_SIZE) })
      if (scope === 'attention') qs.set('scope', 'attention')
      // 【2026-12-02】「失败」是**复查面**：只按 status 过滤，不叠加 scope=attention
      // （叠加会把已「标记已处理」的失败也藏掉 ⇒ 标完就再也点不到重试；
      //  「标记」的口径只是把它移出「待介入」，见 §16 / 帮助手册）。
      if (scope === 'failed') qs.set('status', 'failed')
      const d = await hubGet<BoardPayload>(SUBAGENT_BOARD + '?' + qs.toString())
      setTasks(Array.isArray(d?.records) ? d.records : [])
      setMeta(d || {})
      setDisabled(false)
    } catch (e) {
      const msg = String(e)
      if (msg.includes('404')) { setDisabled(true); setTasks([]); setMeta({}); return }
      onError(msg)
    }
  }, [onError, scope])

  useEffect(() => { void load() }, [load])

  const saveMe = (value: string) => {
    setMe(value)
    try { localStorage.setItem(BOARD_OWNER_KEY, value) } catch { /* 仅内存态 */ }
  }

  const act = async (url: string, body: Record<string, unknown>, taskId: string) => {
    try {
      await hubPost(url, body)
      if (url === subagentBoardHandoff) {
        setHandoffFor(null)
        setHandoffTo('')
      }
      await load()
    } catch (e) { onError(String(e)) }
  }

  if (disabled) return null

  // 空板折叠成一行：1363 条里没有待介入的时候，不该占掉半屏
  if (total === 0) {
    return (
      <div className="mb-4 flex flex-wrap items-center gap-2 text-caption text-slate-500" data-testid="team-board">
        <span data-testid="board-empty">任务板：暂无任务（子代理委派完成后自动上板）</span>
        <Button
          size="xs"
          variant="default"
          data-testid="board-help"
          hint="任务板使用手册：它是什么、四个按钮怎么用、什么时候能点"
          onClick={() => setHelpOpen(true)}
        >
          <BookOpen size={11} /> 帮助
        </Button>
        <TaskBoardHelp open={helpOpen} onClose={() => setHelpOpen(false)} />
      </div>
    )
  }

  const failedIds = tasks
    .filter((r) => String(r.status || '') === 'failed' && !r.handled_at)
    .map((r) => r.task_id)

  return (
    <div className="mb-5" data-testid="team-board">
      <SectionTitle
        title="任务板"
        description="全量折叠的委派任务；认领/交接只是协作标记，不改变执行结果"
        actions={(
          <Button
            size="xs"
            variant="default"
            data-testid="board-help"
            hint="任务板使用手册：设计目的、四个按钮的条件与效果、三个常见流程"
            onClick={() => setHelpOpen(true)}
          >
            <BookOpen size={11} /> 帮助
          </Button>
        )}
      />
      <div className="mb-2 flex flex-wrap items-center gap-2 text-caption text-slate-500">
        <Tabs
          aria-label="任务板视图"
          value={scope}
          onChange={(v) => setScope(v as BoardScope)}
          items={BOARD_SCOPE_ITEMS.map((i) => ({ value: i.value, label: i.label }))}
        />
        <span>认领身份</span>
        <Input
          size="xs"
          className="w-32"
          value={me}
          placeholder="你的名字"
          data-testid="board-me"
          onChange={(e) => saveMe(e.target.value)}
        />
        <span data-testid="board-counts">
          共 {total} 个任务（事件 {events} 行）：
          {BOARD_STATUS_ORDER.map((key) => (BOARD_STATUS_LABELS[key] || key) + ' ' + (counts[key] || 0)).join(' · ')}
          {' · '}待介入 {Number(meta.attention || 0)}
        </span>
        <span data-testid="board-window">当前显示 {shown} / {matched} 条</span>
        {truncated && (
          <span className="text-amber-400" data-testid="board-truncated">
            看板文件过大：以上计数只覆盖最近窗口，不是全量
          </span>
        )}
      </div>
      <Card>
        {tasks.length === 0 ? (
          <div className="p-3 text-caption text-slate-500" data-testid="board-empty">
            {scope === 'attention'
              ? '没有需要介入的任务（完成 / 已标记已处理的失败已折叠）'
              : '该筛选下没有任务'}
          </div>
        ) : (
          <>
            <DataTable
              data={tasks}
              keyField="task_id"
              resizable
              colStore="yunshu.team.board.cols"
              minWidth={720}
              colWidths={{ goal: 320, status: 100, owner: 84, actions: 212 }}
              columns={[
                {
                  key: 'goal', title: '任务',
                  render: (r) => (
                    <span className="flex flex-col" data-testid={'board-row-' + r.task_id}>
                      <span className="line-clamp-1 max-w-md text-xs text-slate-200" title={String(r.goal || '')}>
                        {String(r.goal || '（无目标）')}
                      </span>
                      <span className="font-mono text-micro text-slate-500">
                        {r.task_id} · 第 {Number(r.round || 1)} 轮 · v{Number(r.version || 0)}
                      </span>
                      <span className="whitespace-nowrap font-mono text-micro text-slate-600">
                        {String(r.updated_at || '—').replace('T', ' ').slice(0, 19)}
                        {' · '}{String(r.subagent || '—')}{r.source ? ' · ' + String(r.source) : ''}
                      </span>
                    </span>
                  ),
                },
                {
                  key: 'status', title: '状态',
                  render: (r) => {
                    const s = String(r.status || 'pending')
                    return (
                      <span className="flex items-center gap-1">
                        <Badge color={RUN_STATUS_COLOR[s] ?? 'slate'}>{BOARD_STATUS_LABELS[s] || s}</Badge>
                        {r.handled_at && (
                          <span className="text-micro text-slate-500" title={'标记人 ' + String(r.handled_by || '')}>
                            已处理
                          </span>
                        )}
                      </span>
                    )
                  },
                },
                {
                  key: 'owner', title: '认领',
                  render: (r) => {
                    const owner = String(r.owner || '')
                    return (
                      <span className="whitespace-nowrap text-xs" data-testid={'board-owner-' + r.task_id}>
                        {owner || <span className="text-slate-500">未认领</span>}
                      </span>
                    )
                  },
                },
                {
                  key: 'actions', title: '操作',
                  render: (r) => {
                    const owner = String(r.owner || '')
                    const mine = owner === me && !!me
                    const canAck = String(r.status || '') === 'failed' && !r.handled_at
                    // 重试 = 用看板上记录的目标 + 上一轮 delegation_id 走既有「二次派发」
                    // （服务端 validate_previous 会再校验一次；已到第二轮的直接禁用）
                    const failed = String(r.status || '') === 'failed'
                    const roundNo = Number(r.round || 1)
                    // 【2026-12-02 Owner 授权定调】claim = "谁在跟这条任务"：认领不接调度器
                    // （owner 是界面自由文本，没有身份绑定），但**重试权**归认领者 ——
                    // 他人持有效租约时禁用重试（要抢就交接或等租约过期），无人认领/自己认领放行。
                    const leaseActive = !!String(r.lease_until || '')
                      && Date.parse(String(r.lease_until)) > Date.now()
                    const claimedByOther = !!owner && !mine && leaseActive
                    // 【2026-12-02】按钮的提示气泡（title）：说清"能不能点 / 点了会怎样"，
                    // 与「帮助」弹窗里的条件表同源（改判据时两处一起改）。
                    const claimTitle = claimedByOther
                      ? '已被 ' + owner + ' 认领（租约到 ' + String(r.lease_until || '—') +
                        '）：先用「交接」接过来，或等租约过期（过期后这里会自动可点）'
                      : mine
                        ? '你已认领这条任务（再点无效）'
                        : '认领 = 我来跟这条任务：只记协作、不改变执行结果；认领后可「释放 / 交接」，并获得重试权'
                    const releaseTitle = mine
                      ? '释放 = 放弃认领（清空认领人与租约）；释放后任何人都可认领或重试'
                      : '只有当前认领人能释放'
                    const handoffTitle = mine
                      ? '交接 = 把任务转给另一个人：弹窗填接手人后对方成为认领人，重试权随之转移'
                      : '只有当前认领人能交接'
                    const canRetry = failed
                      && !!String(r.delegation_id || '')
                      && roundNo < 2
                      && !claimedByOther
                    const retryTitle = !failed
                      ? '只有失败的任务需要重试'
                      : roundNo >= 2
                        ? '已是第二轮：二次派发最多两轮（再做请新建任务）'
                        : claimedByOther
                          ? '已被 ' + owner + ' 认领（租约到 ' + String(r.lease_until) + '）：先交接或等租约过期'
                          : '用看板上记录的目标重新派发一轮（目标按 160 字截断；会记成第 2 轮、消耗 token，点后会二次确认）'
                    return (
                      <div className="flex items-center justify-end gap-1">
                        <Button
                          size="xs"
                          variant="default"
                          disabled={claimedByOther}
                          title={claimTitle}
                          aria-label={'认领：' + claimTitle}
                          data-testid={'board-claim-' + r.task_id}
                          onClick={() => act(subagentBoardClaim, { task_id: r.task_id, owner: me }, r.task_id)}
                        >
                          认领
                        </Button>
                        <Button
                          size="xs"
                          variant="default"
                          disabled={!mine}
                          title={releaseTitle}
                          aria-label={'释放：' + releaseTitle}
                          data-testid={'board-release-' + r.task_id}
                          onClick={() => act(subagentBoardRelease, { task_id: r.task_id, owner: me }, r.task_id)}
                        >
                          释放
                        </Button>
                        <Button
                          size="xs"
                          variant="default"
                          disabled={!mine}
                          title={handoffTitle}
                          aria-label={'交接：' + handoffTitle}
                          data-testid={'board-handoff-' + r.task_id}
                          onClick={() => { setHandoffFor(r); setHandoffTo('') }}
                        >
                          交接
                        </Button>
                        {canRetry && (
                          <Button
                            size="xs"
                            variant="default"
                            title={retryTitle}
                            aria-label={'重试：' + retryTitle}
                            data-testid={'board-retry-' + r.task_id}
                            onClick={() => {
                              const ok = window.confirm(
                                '重试：按看板记录的目标「' + String(r.goal || '').slice(0, 60) +
                                '」重新派发一轮（记成第 2 轮，会消耗 token）。继续？',
                              )
                              if (!ok) return
                              void act(SUBAGENT_DELEGATE, {
                                task: String(r.goal || ''),
                                previous_delegation_id: String(r.delegation_id || ''),
                              }, r.task_id)
                            }}
                          >
                            重试
                          </Button>
                        )}
                        {canAck && (
                          <Button
                            size="xs"
                            variant="danger-outline"
                            hint="标记已处理 = 人已看过这条失败：只把它移出「待介入」视图，不改状态/成绩；下一次真实执行会写新行，标记自然消失"
                            aria-label="标记已处理：只移出待介入视图，不改执行结果"
                            data-testid={'board-ack-' + r.task_id}
                            onClick={() => act(subagentBoardAck, { task_id: r.task_id, owner: me }, r.task_id)}
                          >
                            标记
                          </Button>
                        )}
                      </div>
                    )
                  },
                },
              ]}
            />
            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-800 px-3 py-2 text-caption text-slate-500">
              <span>按最近更新排序；标记已处理只把失败移出「待介入」，不改执行结果</span>
              {failedIds.length > 0 && (
                <Button
                  size="xs"
                  variant="default"
                  hint="把本页失败的子代理任务全部标记为已处理；只移出待介入，不改执行结果"
                  data-testid="board-ack-bulk"
                  onClick={() => act(subagentBoardAck, { task_ids: failedIds, owner: me }, '')}
                >
                  本页失败全部标记已处理（{failedIds.length}）
                </Button>
              )}
            </div>
          </>
        )}
      </Card>
      <ModalBase
        open={!!handoffFor}
        title="把任务交接给谁"
        closeButton
        testId="board-handoff-modal"
        onClose={() => { setHandoffFor(null); setHandoffTo('') }}
        footer={(
          <>
            <Button size="sm" variant="default" onClick={() => { setHandoffFor(null); setHandoffTo('') }}>取消</Button>
            <Button
              size="sm"
              variant="primary"
              disabled={!handoffTo.trim() || !handoffFor}
              data-testid={handoffFor ? 'board-handoff-confirm-' + handoffFor.task_id : 'board-handoff-confirm'}
              onClick={() => {
                if (!handoffFor) return
                void act(subagentBoardHandoff, {
                  task_id: handoffFor.task_id, to: handoffTo, owner: me,
                }, handoffFor.task_id)
              }}
            >
              确认交接
            </Button>
          </>
        )}
      >
        <p className="mb-2 text-xs text-slate-400" data-testid="board-handoff-goal">
          {String(handoffFor?.goal || handoffFor?.task_id || '')}
        </p>
        <Input
          size="xs"
          className="w-full"
          placeholder="交接给（名字）"
          value={handoffTo}
          data-testid={handoffFor ? 'board-handoff-input-' + handoffFor.task_id : 'board-handoff-input'}
          onChange={(e) => setHandoffTo(e.target.value)}
        />
      </ModalBase>
      {/* 联机帮助（与空板那一份同一个组件；按钮各挂一处） */}
      <TaskBoardHelp open={helpOpen} onClose={() => setHelpOpen(false)} />
    </div>
  )
}

function SubagentView({ onShowAssembly }: { onShowAssembly?: () => void }) {
  const [agents, setAgents] = useState<Subagent[]>([])
  const [deployment, setDeployment] = useState<DeploymentLlm | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  // 角色模板词表：仅用于把 template id 显示成人读标题（生效情况由后端 role 段给）
  const [roleCatalog, setRoleCatalog] = useState<RoleCatalog | null>(null)

  const load = () => {
    setLoading(true)
    getEnvelope<SubagentList>(SUBAGENT_LIST).then((d) => {
      setAgents(d?.subagents ?? [])
      setDeployment(d?.llm ?? null)
      setRoleCatalog(d?.role ?? null)
      setLoading(false)
    }).catch((e) => { setError(String(e)); setLoading(false) })
  }

  useEffect(load, [])

  const destroy = async (n: string) => {
    try {
      await hubPost(subagentDestroyByName(n))
      load()
    } catch (e) { setError(String(e)) }
  }

  const deploymentModel = String(deployment?.model || '')

  return (
    <>
      {error && <div className="mb-4"><ErrorBox message={error} /></div>}
      {loading ? <Loading /> : (
        <Card>
          <DataTable
            data={agents}
            keyField="name"
            columns={[
              { key: 'name', title: '分身', render: (r) => <span className="font-medium text-slate-200">{String(r.name)}</span> },
              {
                key: 'model_id', title: '模型（实际生效）',
                render: (r) => {
                  const llm = r.llm
                  const effective = String(llm?.model || r.model_id || '')
                  const t = llm?.temperature
                  return (
                    <span className="flex flex-wrap items-center gap-1.5" data-testid={`subagent-llm-${String(r.name)}`}>
                      <span className="font-mono text-xs text-cyan-400" data-testid="subagent-llm-model">
                        {effective || '未解析'}
                      </span>
                      {/* 温度：null/undefined = 未干预（**不显示 T=0**，那会把"没表态"说成"最确定性"） */}
                      {typeof t === 'number' && (
                        <span className="font-mono text-caption text-slate-400" data-testid="subagent-llm-temperature">
                          T={t}
                        </span>
                      )}
                      <LlmSourceBadge llm={llm} />
                      {llm?.error && (
                        <span className="text-micro text-red-300" title={String(llm.error)}>
                          回退原因
                        </span>
                      )}
                    </span>
                  )
                },
              },
              {
                key: 'role', title: '角色',
                render: (r) => {
                  const role = r.role
                  const tpl = String(role?.template || '')
                  const title = (roleCatalog?.templates ?? []).find((t) => t.id === tpl)?.title
                  return (
                    <span className="flex flex-wrap items-center gap-1.5" data-testid={`subagent-role-${String(r.name)}`}>
                      <span className="text-xs text-slate-300">{tpl ? String(title || tpl) : '未装'}</span>
                      <RoleBadge role={role} />
                    </span>
                  )
                },
              },
              {
                key: 'memory_provider',
                title: '记忆',
                render: (r) => {
                  const mode = String(r.memory?.mode || 'none')
                  const topics = r.memory?.topics ?? r.memory?.scope?.topics ?? []
                  return (
                    <span className="flex flex-wrap items-center gap-1.5" data-testid={`subagent-memory-${String(r.name)}`}>
                      <Badge color="cyan">{String(r.memory_provider ?? 'default')}</Badge>
                      <span className="text-caption text-slate-500">{mode}</span>
                      {topics.length > 0 && (
                        <span className="flex flex-wrap gap-1" data-testid={`subagent-topics-${String(r.name)}`}>
                          {topics.map((t) => (
                            <span key={t} className="rounded-full border border-slate-700 bg-slate-800/60 px-2 py-0.5 font-mono text-micro text-slate-300">
                              {t}
                            </span>
                          ))}
                        </span>
                      )}
                    </span>
                  )
                },
              },
              { key: 'status', title: '状态', render: (r) => <Badge color={String(r.status) === 'running' ? 'green' : 'slate'}>{String(r.status ?? '?')}</Badge> },
              {
                key: 'actions', title: '操作',
                render: (r) => (
                  <div className="flex flex-col items-end gap-1">
                    <SubagentRowActions
                      name={String(r.name)}
                      role={r.role}
                      catalog={roleCatalog ?? undefined}
                      onChanged={load}
                    />
                    <Button onClick={() => destroy(String(r.name))} variant="danger-outline" size="xs">
                      <Trash2 size={11} /> 销毁
                    </Button>
                  </div>
                ),
              },
            ]}
          />
        </Card>
      )}
      <RunningRuns onError={setError} />
      <SubagentHistory onError={setError} />
      <TaskBoardPanel onError={setError} />
      <div className="mt-5" data-testid="subagent-deploy-roles">
        <SectionTitle
          title="部署 / 角色卡"
          description="模型与角色的生效来源（逐行见上表「模型 / 角色 / 操作」）；装配与角色卡请到「组装台」"
        />
        <div className="flex items-center justify-between gap-3">
          <span className="text-xs text-slate-500">
            装配一个分身请到「组装台」（六步 + 主权清单 + 装配预览，唯一创建入口）。
            本页只列<strong>存活分身</strong>与生效来源：<span className="text-slate-400">模型已接线</span>
            （空 = 跟随母体{deploymentModel ? `：${deploymentModel}` : '（母体模型未知）'}，指定则派生独立模型实例），
            <span className="text-slate-400">角色已接线</span>
            （受控模板；自由文本须显式选 template+text / full-system 档）。
            记忆提供商业已接线（scoped 档按 provider 选真实后端）；工具源（tool_sources）仍是<strong>声明字段</strong>（尚未接线）。
          </span>
          <Button variant="primary" size="sm" onClick={onShowAssembly} data-testid="go-assembly"><Hammer size={12} /> 前往组装台</Button>
        </div>
      </div>
      <div className="mt-5" data-testid="subagent-identity-runtime">
        <SectionTitle
          title="分身身份与运行（与带走包无关）"
          description="bundle 种子 / 导入 / 离线运行 / 三种包对照；要带走整套云枢请到「带走 / 自复制」视图"
        />
        <SubagentBundlePanels />
      </div>
    </>
  )
}

// ═══════════════════════════════════════════════════════════
//  容器：四视图 Tab
// ═══════════════════════════════════════════════════════════

export default function WorkshopAgents({ initialView }: WorkshopAgentsProps) {
  // 初始值：显式 initialView（可含旧 id）> 记忆值 > 分身
  const [boot] = useState(() => parseWorkshopView(initialView) || readUrlView() || readSavedView())
  const [view, setView] = useState<WorkshopView>(boot.view)
  // 组装台内层页签（新建分身 / 主线模板 / 主线 × 四面）。切走再切回时保留上次的内层，
  // 但从「分身」点「前往组装台」要回「新建分身」——那才是"去装一个"的默认动作。
  const [pane, setPane] = useState<AssemblyPane>(boot.pane)

  useEffect(() => {
    try {
      localStorage.setItem(WORKSHOP_VIEW_STORAGE_KEY, view)
    } catch {
      /* localStorage 不可用时仅内存态 */
    }
  }, [view])

  const active = WORKSHOP_VIEWS.find((t) => t.id === view) ?? WORKSHOP_VIEWS[0]

  return (
    <div className="flex h-full min-h-0 flex-col">
      {/* 顶栏：模块标题 + 四视图 Tab 条（子视图即 Tab，点击切换、无需回导航树） */}
      <PageTabsHeader
        icon={<Users size={14} className="text-primary" />}
        title="分身与带走"
        hint={active.hint}
        tabs={(
          <Tabs
            variant="folder"
            className="-mb-px"
            aria-label="分身装配视图"
            value={view}
            onChange={(v) => setView(v as typeof view)}
            items={WORKSHOP_VIEWS.map((t) => {
              const Icon = t.icon
              return { value: t.id, label: <><Icon size={13} />{t.label}</>, title: t.hint }
            })}
          />
        )}
      />

      {/* 视图内容：key={view} 强制重挂载，避免切换后残留上一个视图的局部状态 */}
      <div className="min-h-0 flex-1 overflow-y-auto bg-slate-950">
        <Suspense
          fallback={
            <div className="flex h-full items-center justify-center gap-2 text-slate-500">
              <Loader2 size={16} className="animate-spin" />
              <span className="text-sm">加载中…</span>
            </div>
          }
        >
          {view === 'agents' && (
            <div className="p-6">
              <SectionTitle
                title="分身列表"
                description="存活分身与生效来源（创建请到「组装台」）"
              />
              <SubagentView
                key="agents"
                onShowAssembly={() => { setPane('create'); setView('assembly') }}
              />
            </div>
          )}
          {view === 'assembly' && (
            <>
              {/* 组装台内层页签：装一个（新建）· 给它配哪套能力（主线模板）· 横向看四个面 */}
              <div className="sticky top-0 z-10 border-b border-slate-800/70 bg-slate-900/80 px-6 py-1.5 backdrop-blur-sm">
                <Tabs
                  variant="segmented"
                  aria-label="组装台视图"
                  value={pane}
                  onChange={(v) => setPane(v as AssemblyPane)}
                  items={ASSEMBLY_PANES.map((t) => ({ value: t.id, label: t.label, title: t.hint }))}
                />
              </div>
              {pane === 'create' && (
                <AssemblyConsole key="assembly" onShowAgents={() => setView('agents')} />
              )}
              {pane === 'lines' && <AgentLinesView key="assembly-lines" />}
              {pane === 'faces' && <LineAssemblyView key="assembly-faces" />}
            </>
          )}
          {view === 'replicate' && <ReplicateView key="replicate" />}
        </Suspense>
      </div>
    </div>
  )
}
