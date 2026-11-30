/**
 * 工作流技能管理 —— 学习到的工作流列表与启停（本地确定性执行）
 * 数据源：/api/workflow-learning/workflows（返回完整 model_dump）
 *
 * 2026-10-23：与「LLM 技能」对齐信息密度 —— 列表补「说明 / 步骤链 / 类型 / 执行统计」，
 * 并新增「查看」弹窗（workflow-detail.tsx）把 description、触发词、步骤定义完整展示出来。
 * 此前这张表只有 名称 / 匹配数（该字段后端并不存在，恒为 -）/ 状态 / 操作。
 */
import { useEffect, useMemo, useState } from 'react'
import { Eye, Play, Trash2 } from 'lucide-react'
import { Badge, Button, Card, DataTable, ErrorBox, hubDelete, hubPost, Loading, RefreshHint, Switch } from '../components/ui'
import DescriptionCell from '@/components/DescriptionCell'
// 行内按钮形状与技能中心/工具集同一口径（2026-11-08 统一；颜色表达语义）
import { TABLE_BTN, TABLE_BTN_PRIMARY, TABLE_BTN_INFO, TABLE_BTN_DANGER } from '@/lib/tableActions'

import {
  WORKFLOW_LEARNING_WORKFLOWS,
  workflowLearnConvertToSkill,
  workflowLearnExecute,
  workflowLearnToggle,
  workflowLearnWorkflows,
} from '@/api/endpoints';
// 【P1-front 第二批】后端该端点已带 X-Envelope: v2，故改用显式信封解析，
// 不再用 pickList 在候选键里"找数组"（那种写法换包法时会静默返回空列表）。
import { getEnvelope } from '@/api/envelope';
import { WorkflowDetailModal, type WorkflowDetail, type WorkflowStep } from './workflow-detail'

interface Workflow extends WorkflowDetail {
  match_count?: number
  [k: string]: unknown
}

/** `/api/workflow-learning/workflows` 的业务载荷（后端：`{ok, items, total}`）。 */
interface WorkflowList {
  ok?: boolean
  items?: Workflow[]
  total?: number
}

/** 一句话说明：优先 description，其次来源任务，最后用步骤链兜底（不留空列）。 */
export function workflowSummary(wf: Workflow): string {
  if (wf.description && wf.description.trim()) return wf.description.trim()
  if (wf.source_user_input && wf.source_user_input.trim()) return wf.source_user_input.trim()
  const tools = (wf.steps ?? []).map((s) => s.tool_name || (s.need_llm ? 'LLM' : '')).filter(Boolean)
  return tools.length ? `工具链：${tools.slice(0, 4).join(' → ')}` : '（无说明）'
}

/** 步骤链（工具名 → 工具名），用于列表里的「步骤」列。 */
export function workflowChain(steps?: WorkflowStep[]): string {
  const tools = (steps ?? []).map((s) => s.tool_name || (s.need_llm ? 'LLM' : '')).filter(Boolean)
  if (!tools.length) return '—'
  return tools.slice(0, 5).join(' → ') + (tools.length > 5 ? ' → …' : '')
}

/** 工作流表各列默认宽度（px）：列宽可拖（与技能中心同口径），这些只是初值 */
const WORKFLOW_COL_WIDTHS: Record<string, number> = {
  name: 240, description: 340, steps: 200, workflow_type: 130, enabled: 110, stats: 150, actions: 300,
}
/** 表格最小宽度（px）：7 列低于这个宽度就横向滚动 */
const WORKFLOW_TABLE_MIN_WIDTH = 980

/** 列表体（技能中心「工作流技能」Tab 复用；页面/中心各自提供外壳） */
export function MemoryWorkflowTable() {
  const [items, setItems] = useState<Workflow[]>([])
  /** 深链定位：?workflow=<id>（登记后/队列「去工作流页启用」带过来）→ 滚动 + 高亮那一行 */
  const [focusWorkflow, setFocusWorkflow] = useState<string>(() => {
    try {
      return new URLSearchParams((window.location.hash || '').split('?')[1] ?? '').get('workflow') ?? ''
    } catch {
      return ''
    }
  })
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [execMsg, setExecMsg] = useState('')
  const [detail, setDetail] = useState<Workflow | null>(null)

  const load = () => {
    setLoading(true)
    getEnvelope<WorkflowList>(WORKFLOW_LEARNING_WORKFLOWS).then((d) => {
      setItems(d?.items ?? [])
      setLoading(false)
    }).catch((e) => { setError(String(e)); setLoading(false) })
  }

  useEffect(load, [])

  /** 同名工作流（自动学习常把同一任务学成多条）→ 列表标「同名重复」提醒人工清理。
      不做自动合并：步骤可能不同，合并语义不安全；先让人看清楚，再决定删哪条。 */
  const dupNames = useMemo(() => {
    const count = new Map<string, number>()
    items.forEach((w) => {
      const key = String(w.name ?? '').trim()
      if (key) count.set(key, (count.get(key) ?? 0) + 1)
    })
    return new Set([...count.entries()].filter(([, n]) => n > 1).map(([name]) => name))
  }, [items])

  const toggle = async (id: string) => {
    try {
      await hubPost(workflowLearnToggle(id))
      load()
    } catch (e) { setError(String(e)) }
  }

  const remove = async (wf: Workflow) => {
    const label = String(wf.name ?? wf.id)
    if (!window.confirm(`确定删除工作流「${label}」？步骤定义会一并删除，且不可恢复。`)) return
    try {
      await hubDelete(workflowLearnWorkflows(wf.id))
      setExecMsg(`已删除「${label}」`)
      load()
    } catch (e) {
      setExecMsg(`删除失败：${e instanceof Error ? e.message : e}`)
    }
  }

  const exec = async (id: string, fallbackTask?: string) => {
    try {
      const r = await hubPost(workflowLearnExecute(id), {
        task_text: fallbackTask || '执行该工作流',
      })
      setExecMsg(`执行结果：${JSON.stringify(r).slice(0, 120)}`)
    } catch (e) { setExecMsg(`执行失败：${e instanceof Error ? e.message : e}`) }
  }

  /** 工作流 → LLM 参考说明导出：把工作流步骤叙述成给 LLM 看的说明（markdown）。
      注意：此导出**不替代工作流本体**——原工作流仍在「工作流技能」Tab（本地执行
      免 LLM）；导出副本仅作 LLM 参考（skills-mgmt），不改变工作流的执行属性。
      满足质量门控(成功次数/置信度/ACTIVE)才可导出。 */
  const convert = async (wf: Workflow) => {
    try {
      const r = await hubPost<{ skill_id?: string; skill_name?: string; action?: string; error?: string; review?: { verdict?: string; status?: string }; digest?: { verdict?: string; status?: string } }>(
        workflowLearnConvertToSkill(wf.id),
        // 术语纪律（TASK-S0-01）：新参数 auto_review（评审语义；旧 auto_digest 由后端兼容）
        { force: false, auto_review: true },
      )
      if (r?.error) { setExecMsg(`导出失败：${r.error}`); return }
      const action = r?.action === 'already_converted' ? '已导出过' : '已导出为 LLM 参考'
      const review = r?.review ?? r?.digest  // 兼容旧服务端响应键 digest（≤1 minor）
      const verdictMsg = review?.verdict === 'block' ? '，评审存在阻断项(待人工复核)' : '，评审-评估通过'
      setExecMsg(`${action}「${r?.skill_name ?? wf.name ?? wf.id}」（skill_id=${r?.skill_id}）${verdictMsg}——本工作流仍保留在「工作流技能」Tab，本地执行免 LLM`)
      load()
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e)
      setExecMsg(`导出失败：${msg}（未达质量门控时需先积累成功次数/置信度）`)
    }
  }

  useEffect(() => {
    if (!focusWorkflow || loading) return
    const el = document.querySelector('[data-focus-workflow="' + focusWorkflow + '"]')
    if (!el) return
    el.scrollIntoView({ block: 'center', behavior: 'smooth' })
    el.classList.add('ring-2', 'ring-cyan-500', 'bg-cyan-500/10')
    const timer = window.setTimeout(() => {
      el.classList.remove('ring-2', 'ring-cyan-500', 'bg-cyan-500/10')
      setFocusWorkflow('')
    }, 4000)
    return () => window.clearTimeout(timer)
  }, [focusWorkflow, loading, items])

  return (
    <div>
      {error && <div className="mb-4"><ErrorBox message={error} /></div>}
      {execMsg && <div className="mb-4 rounded-lg border border-slate-800 bg-slate-900 px-4 py-2 text-sm text-cyan-400">{execMsg}</div>}
      {/* 【2026-11-30】刷新不卸载表格：否则内容塌陷 ⇒ scrollTop 被夹到 0（点开关跳回顶部）。首次加载才用大占位。 */}
      {loading && items.length > 0 ? <div className="mb-3"><RefreshHint /></div> : null}
      {loading && items.length === 0 ? <Loading /> : (
        <Card>
          <DataTable
            data={items}
            keyField="id"
            // 列宽可自由拖动（与技能中心同一份实现：lib/tableCols + components/ColResizer）
            resizable
            colStore="yunshu.workflows.table.cols.v1"
            colWidths={WORKFLOW_COL_WIDTHS}
            minWidth={WORKFLOW_TABLE_MIN_WIDTH}
            rowProps={(r) => (String(r.id) === focusWorkflow ? { 'data-focus-workflow': String(r.id) } : {})}
            empty="暂无工作流。工作流由历史交互自动学习，或在「可视化编辑」里编排。"
            columns={[
              {
                key: 'name', title: '工作流',
                render: (r) => (
                  <div className="min-w-0">
                    <div className="flex items-center gap-1.5">
                      <span className="truncate text-slate-200" title={String(r.name ?? r.id)}>{String(r.name ?? r.id)}</span>
                      {dupNames.has(String(r.name ?? '').trim()) && <Badge color="amber">同名重复</Badge>}
                    </div>
                    <div className="font-mono text-micro text-slate-500">{r.id}</div>
                  </div>
                ),
              },
              {
                key: 'description', title: '说明',
                // 【2026-11-07】说明列统一走 @/components/DescriptionCell（三张表同一口径：
                // 最多 3 行 + 自动换行 + 悬停看全文）。以前这里自己写一份 className，
                // 与技能中心/工具表的字号与宽度上限对不齐。完整文本仍可点「查看」进详情弹窗。
                render: (r) => <DescriptionCell text={workflowSummary(r)} />,
              },
              {
                key: 'steps', title: '步骤',
                render: (r) => (
                  <div className="min-w-0">
                    <div className="text-slate-300">{(r.steps ?? []).length} 步</div>
                    <div className="max-w-[220px] truncate font-mono text-micro text-slate-500" title={workflowChain(r.steps)}>{workflowChain(r.steps)}</div>
                  </div>
                ),
              },
              {
                key: 'workflow_type', title: '类型',
                render: (r) => (
                  <Badge color={r.workflow_type === 'hybrid' ? 'amber' : 'cyan'}>
                    {r.workflow_type === 'hybrid' ? '含 LLM 步骤' : '免 LLM 工具链'}
                  </Badge>
                ),
              },
              {
                key: 'enabled', title: '状态',
                render: (r) => (
                  <div className="flex flex-col items-start gap-1">
                    <Switch
                    size="sm"
                    checked={Boolean(r.enabled)}
                    onCheckedChange={() => void toggle(r.id)}
                    label={`${r.enabled ? '停用' : '启用'}工作流 ${String(r.name ?? r.id)}`}
                  />
                    {r.status && r.status !== 'active' ? <span className="font-mono text-micro text-slate-500">{r.status}</span> : null}
                  </div>
                ),
              },
              {
                key: 'stats', title: '执行',
                render: (r) => (
                  <div className="whitespace-nowrap font-mono text-caption text-slate-400">
                    成功 {r.success_count ?? 0} · 失败 {r.failure_count ?? 0}
                    {typeof r.confidence === 'number' ? <div className="text-micro text-slate-500">置信 {r.confidence.toFixed(2)}</div> : null}
                  </div>
                ),
              },
              {
                key: 'actions', title: '操作',
                render: (r) => (
                  <div className="flex flex-wrap items-center gap-1">
                    <Button onClick={() => setDetail(r)} variant="default" size="xs" title="查看说明、触发词与步骤定义">
                      <Eye size={11} /> 查看
                    </Button>
                    <Button onClick={() => exec(r.id, String(r.source_user_input ?? r.name ?? r.id ?? ''))} variant="primary" size="xs" title="立即执行该工作流">
                      <Play size={11} /> 执行
                    </Button>
                    <Button onClick={() => void remove(r)}
                      variant="danger-outline" size="xs"
                      title="删除该工作流（不可恢复）；自动学习产生的同名重复项可用它清理">
                      <Trash2 size={11} /> 删除
                    </Button>
                    <Button
                      onClick={() => convert(r)}
                      variant="accent" size="xs"
                      title={
                        r.converted_to_skill_id
                          ? `已导出 LLM 参考 ${r.converted_to_skill_id}（再次点击返回既有参考）`
                          : '把工作流步骤导出为 LLM 参考说明（markdown，skills-mgmt）——不替代本工作流，本工作流仍本地执行免 LLM'
                      }
                    >
                      导出为 LLM 参考
                    </Button>
                  </div>
                ),
              },
            ]}
          />
        </Card>
      )}
      {detail && <WorkflowDetailModal wf={detail} onClose={() => setDetail(null)} />}
    </div>
  )
}
