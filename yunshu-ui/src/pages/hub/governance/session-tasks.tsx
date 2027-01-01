/**
 * 会话任务 · 会话任务台账（2027-01-01，任务管理重构 Phase 3 最小任务 UI）
 * ------------------------------------------------------------------
 * 数据源：GET /api/session-tasks/summary | /api/session-tasks | /<id> | /<id>/events
 * 动作：POST /<id>/cancel | /<id>/resume | /<id>/steps/<step_id>/reconcile
 * 开关：CP_TASK_LEDGER_ENABLED 默认关，关时接口 404 disabled —— 本页显示未启用提示而不是红错。
 *
 * 【为什么列表只放最小列、详情放下面】台账是排障面，不是仪表盘：先看状态与最近更新，
 * 再点开一条看阻塞/失败步骤与事件；只有 uncertain 步骤才出现人工裁决按钮（不可撤销）。
 */
import { useCallback, useEffect, useState } from 'react'
import { BookOpen, Eye, ListChecks, RefreshCw, RotateCcw } from 'lucide-react'

import {
  Badge, Button, Card, DataTable, ErrorBox, hubGet, hubPost, Input, Loading, ModalBase,
  Notice, PageHeader, Select, SectionTitle, StatCard, useRevealOnChange,
} from '../components/ui'
import SessionTasksHelp from '@/components/SessionTasksHelp'
import {
  SESSION_TASKS, SESSION_TASKS_SUMMARY,
  sessionTaskCancel, sessionTaskDetail, sessionTaskEvents, sessionTaskResume, sessionTaskStepReconcile,
} from '@/api/endpoints'

type Tone = 'neutral' | 'primary' | 'success' | 'warning' | 'danger'

const STATUS_LABEL: Record<string, string> = {
  queued: '排队中', running: '运行中', blocked: '已阻塞', cancelling: '取消中',
  succeeded: '已成功', partial: '部分成功', failed: '失败', cancelled: '已取消',
}
const STATUS_TONE: Record<string, Tone> = {
  queued: 'neutral', running: 'primary', blocked: 'warning', cancelling: 'warning',
  succeeded: 'success', partial: 'warning', failed: 'danger', cancelled: 'neutral',
}
const STEP_STATUS_LABEL: Record<string, string> = {
  running: '运行中', succeeded: '成功', failed: '失败', uncertain: '不确定',
  interrupted: '被中断', cancelled: '已取消',
}
const BLOCK_LABEL: Record<string, string> = {
  need_user: '等待用户', approval: '等待审批', dependency: '等待依赖',
  external: '等待外部', process_lost: '进程中断', needs_reconcile: '需人工裁决',
}
const KIND_LABEL: Record<string, string> = {
  user: '手工回合', inbox: '收件箱投递', scheduled: '计划任务', goal_round: '目标续轮',
  subagent: '子代理', orchestration: '编排', resume: '恢复',
}
const STATUS_OPTIONS = [
  { label: '全部状态', value: '' },
  ...Object.entries(STATUS_LABEL).map(([value, label]) => ({ label, value })),
]

interface TaskSummary {
  ok: boolean
  counts: Record<string, number>
  open_tasks: number
  oldest_running_age_s: number
  stale_running: number
  blocked_by_reason: Record<string, number>
  failed_or_partial_24h: number
  server_time: string
}

interface TaskRow {
  task_id: string
  session_id: string
  turn_id: string
  parent_task_id: string
  root_task_id: string
  goal_id: string
  kind: string
  title: string
  prompt_preview: string
  status: string
  block_reason: string
  block_detail: string
  waiting_on: string[]
  version: number
  resume_count: number
  unresolved_failures: number
  warnings: number
  result_summary: string
  error_code: string
  error_message: string
  trace_id: string
  created_at: string
  started_at: string
  ended_at: string
  updated_at: string
  heartbeat_at: string
  stale: boolean
}

interface TaskStep {
  step_id: string
  seq: number
  kind: string
  name: string
  status: string
  attempt: number
  input_preview: string
  output_preview: string
  error_code: string
  error_message: string
  error_class: string
  duration_ms: number
  started_at: string
  ended_at: string
  resolved_by: string
}

interface TaskEvent {
  global_seq: number
  seq: number
  type: string
  at: string
  actor: string
  from_status: string
  to_status: string
  payload: Record<string, unknown>
}

interface TaskDetail {
  ok: boolean
  task: TaskRow
  steps: TaskStep[]
  steps_total: number
  blocked: { reason: string; detail: string; waiting_on: string[]; since: string; ttl_at: string } | null
  stale: boolean
  heartbeat_age_s: number | null
  failed_steps: TaskStep[]
  links: { trace_id: string; goal_id: string; parent_task_id: string }
}

interface TaskListResp { ok: boolean; tasks: TaskRow[]; total: number; count: number }
interface TaskEventsResp { ok: boolean; events: TaskEvent[] }
interface ReconcileTarget { step: TaskStep; resolution: 'succeeded' | 'failed' }

function statusLabel(s: string): string { return STATUS_LABEL[s] ?? s }
function toneOf(s: string): Tone { return STATUS_TONE[s] ?? 'neutral' }
function stepLabel(s: string): string { return STEP_STATUS_LABEL[s] ?? s }
function kindLabel(k: string): string { return KIND_LABEL[k] ?? k }

function fmtTime(value: string): string {
  if (!value) return '—'
  const d = new Date(value)
  if (Number.isNaN(d.getTime())) return value
  const p = (n: number) => String(n).padStart(2, '0')
  return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate())
    + ' ' + p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds())
}

function fmtDuration(ms: number): string {
  if (!Number.isFinite(ms) || ms <= 0) return '—'
  if (ms < 1000) return Math.round(ms) + ' ms'
  const s = ms / 1000
  if (s < 60) return s.toFixed(1) + ' s'
  return Math.floor(s / 60) + ' 分 ' + Math.round(s % 60) + ' 秒'
}

function fmtAge(seconds: number): string {
  const s = Math.max(0, Math.round(Number(seconds) || 0))
  if (s < 60) return s + ' 秒'
  if (s < 3600) return Math.floor(s / 60) + ' 分钟'
  return (s / 3600).toFixed(1) + ' 小时'
}

function errText(e: unknown): string {
  return e instanceof Error ? e.message : String(e)
}

function isDisabledError(e: unknown): boolean {
  return typeof e === 'object' && e !== null && (e as { code?: unknown }).code === 'disabled'
}

export default function SessionTasksPage() {
  const [disabled, setDisabled] = useState(false)
  const [summary, setSummary] = useState<TaskSummary | null>(null)
  const [tasks, setTasks] = useState<TaskRow[]>([])
  const [total, setTotal] = useState(0)
  const [statusFilter, setStatusFilter] = useState('')
  const [sessionInput, setSessionInput] = useState('')
  const [sessionFilter, setSessionFilter] = useState('')
  const [loading, setLoading] = useState(false)
  const [err, setErr] = useState('')
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState('')
  const [selectedId, setSelectedId] = useState('')
  const [detail, setDetail] = useState<TaskDetail | null>(null)
  const [events, setEvents] = useState<TaskEvent[]>([])
  const [detailLoading, setDetailLoading] = useState(false)
  const [helpOpen, setHelpOpen] = useState(false)
  const [reconcileTarget, setReconcileTarget] = useState<ReconcileTarget | null>(null)
  const [reconcileNote, setReconcileNote] = useState('')
  const detailRef = useRevealOnChange<HTMLDivElement>(Boolean(detail))

  const load = useCallback(async () => {
    setLoading(true); setErr('')
    try {
      const q = new URLSearchParams()
      if (statusFilter) q.set('status', statusFilter)
      if (sessionFilter.trim()) q.set('session_id', sessionFilter.trim())
      q.set('limit', '50')
      const [s, l] = await Promise.all([
        hubGet<TaskSummary>(SESSION_TASKS_SUMMARY),
        hubGet<TaskListResp>(SESSION_TASKS + '?' + q.toString()),
      ])
      setDisabled(false)
      setSummary(s)
      setTasks(Array.isArray(l.tasks) ? l.tasks : [])
      setTotal(Number(l.total) || 0)
    } catch (e) {
      if (isDisabledError(e)) {
        setDisabled(true); setSummary(null); setTasks([]); setTotal(0)
      } else {
        setErr('加载会话任务失败：' + errText(e))
      }
    } finally {
      setLoading(false)
    }
  }, [statusFilter, sessionFilter])

  const loadDetail = useCallback(async (taskId: string) => {
    if (!taskId) return
    setDetailLoading(true)
    try {
      const [d, ev] = await Promise.all([
        hubGet<TaskDetail>(sessionTaskDetail(taskId)),
        hubGet<TaskEventsResp>(sessionTaskEvents(taskId) + '?limit=200'),
      ])
      setDetail(d)
      setEvents(Array.isArray(ev.events) ? ev.events : [])
    } catch (e) {
      if (isDisabledError(e)) setDisabled(true)
      else setErr('加载任务详情失败：' + errText(e))
    } finally {
      setDetailLoading(false)
    }
  }, [])

  useEffect(() => { void load() }, [load])
  useEffect(() => {
    if (selectedId) void loadDetail(selectedId)
    else { setDetail(null); setEvents([]) }
  }, [selectedId, loadDetail])

  const refreshAll = () => {
    void load()
    if (selectedId) void loadDetail(selectedId)
  }

  const doCancel = async (taskId: string) => {
    setBusy('cancel:' + taskId); setErr(''); setMsg('')
    try {
      const r = await hubPost<{ ok: boolean; status?: string; error?: string }>(sessionTaskCancel(taskId), { reason: 'user_cancel' })
      if (!r?.ok) throw new Error(r?.error || '取消失败')
      setMsg('已提交取消：' + taskId + '（' + statusLabel(String(r.status || '')) + '）')
      await load()
      if (selectedId === taskId) await loadDetail(taskId)
    } catch (e) {
      setErr('取消任务失败：' + errText(e))
    } finally {
      setBusy('')
    }
  }

  const doResume = async (taskId: string) => {
    setBusy('resume:' + taskId); setErr(''); setMsg('')
    try {
      const r = await hubPost<{ ok: boolean; status?: string; started?: boolean; error?: string }>(sessionTaskResume(taskId), {})
      if (!r?.ok) throw new Error(r?.error || '恢复失败')
      setMsg('已发起恢复：' + taskId + (r.started ? '（后台执行中）' : ''))
      await load()
      if (selectedId === taskId) await loadDetail(taskId)
    } catch (e) {
      setErr('恢复任务失败：' + errText(e))
    } finally {
      setBusy('')
    }
  }

  const doReconcile = async () => {
    if (!reconcileTarget || !selectedId) return
    const { step, resolution } = reconcileTarget
    setBusy('reconcile:' + step.step_id); setErr(''); setMsg('')
    try {
      const r = await hubPost<{ ok: boolean; error?: string }>(
        sessionTaskStepReconcile(selectedId, step.step_id),
        { resolution, note: reconcileNote.trim() },
      )
      if (!r?.ok) throw new Error(r?.error || '裁决失败')
      setMsg('已把步骤 ' + (step.name || step.step_id) + ' 标记为'
        + (resolution === 'succeeded' ? '成功' : '失败'))
      setReconcileTarget(null); setReconcileNote('')
      await load(); await loadDetail(selectedId)
    } catch (e) {
      setErr('人工裁决失败：' + errText(e))
    } finally {
      setBusy('')
    }
  }

  const task = detail?.task
  const blockedReasons = summary ? Object.entries(summary.blocked_by_reason || {}) : []

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="shrink-0 px-5 pt-4">
        <PageHeader
          icon={<ListChecks size={14} className="text-primary" />}
          title="会话任务台账"
          description="查看会话任务的排队、运行、阻塞与失败原因；可对卡住的任务取消、恢复或人工裁决不确定步骤。"
          actions={(
            <>
              <Button type="button" variant="default" size="xs" onClick={() => setHelpOpen(true)} aria-label="帮助">
                <BookOpen size={12} /> 帮助
              </Button>
              <Button type="button" variant="default" size="xs" onClick={refreshAll} disabled={loading || detailLoading} aria-label="刷新会话任务">
                <RefreshCw size={12} className={loading ? 'animate-spin' : ''} /> 刷新
              </Button>
            </>
          )}
        />
      </div>

      <div className="min-h-0 flex-1 overflow-auto px-5 pb-4">
        {err && <div className="mb-3"><ErrorBox message={err} /></div>}
        {msg && <div className="mb-3"><Notice tone="success" size="sm">{msg}</Notice></div>}

        {disabled ? (
          <Notice tone="warning" size="sm">
            任务台账未启用（CP_TASK_LEDGER_ENABLED=0）。开启开关并重启后端后，本页会显示排队 / 运行 / 阻塞 / 失败任务与处置入口；当前不会产生任务库写入。
          </Notice>
        ) : (
          <>
            {summary && (
              <>
                <div className="mb-3 grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-7">
                  <StatCard label="排队中" value={summary.counts.queued ?? 0} color="text-slate-300" />
                  <StatCard label="运行中" value={summary.counts.running ?? 0} color="text-cyan-300" />
                  <StatCard label="已阻塞" value={summary.counts.blocked ?? 0} color="text-amber-300" />
                  <StatCard label="取消中" value={summary.counts.cancelling ?? 0} color="text-amber-300" />
                  <StatCard label="未结束" value={summary.open_tasks} color="text-slate-300" />
                  <StatCard label="24h 失败 / 部分" value={summary.failed_or_partial_24h} color="text-red-400" />
                  <StatCard label="心跳超时" value={summary.stale_running} color={summary.stale_running > 0 ? 'text-red-400' : 'text-emerald-400'} />
                </div>
                <p className="mb-4 text-caption text-muted-foreground">
                  最老运行 {fmtAge(summary.oldest_running_age_s)}
                  {blockedReasons.length > 0 ? ' · 阻塞原因：' + blockedReasons.map(([k, n]) => (BLOCK_LABEL[k] ?? k) + '×' + n).join('、') : ''}
                  {' '}· 服务器时间 {fmtTime(summary.server_time)}
                </p>
              </>
            )}

            <Card title={'任务列表（' + tasks.length + ' / ' + total + '）'} className="mb-4">
              <div className="mb-3 flex flex-wrap items-end gap-2">
                <Select
                  size="sm" className="w-40" value={statusFilter} onChange={setStatusFilter}
                  options={STATUS_OPTIONS} aria-label="按状态筛选"
                />
                <Input
                  size="sm" className="w-64" value={sessionInput}
                  onChange={(e) => setSessionInput(e.target.value)}
                  onKeyDown={(e) => { if (e.key === 'Enter') setSessionFilter(sessionInput) }}
                  placeholder="会话 id（完整匹配）" aria-label="按会话筛选"
                />
                <Button type="button" variant="default" size="sm" onClick={() => setSessionFilter(sessionInput)} aria-label="按会话筛选">
                  查询
                </Button>
                <span className="ml-auto self-center text-caption text-muted-foreground">最多显示最近 50 条</span>
              </div>
              {loading && tasks.length === 0 ? <Loading /> : (
                <DataTable<TaskRow>
                  data={tasks}
                  keyField="task_id"
                  empty="暂无任务（开关开启后，工作台回合、收件箱投递与委派子任务会出现在这里）"
                  sortable
                  pageSize={50}
                  columns={[
                    { key: 'status', title: '状态', render: (r) => <Badge tone={toneOf(r.status)} size="sm">{statusLabel(r.status)}</Badge> },
                    { key: 'title', title: '任务', render: (r) => (
                      <div className="min-w-0 max-w-md">
                        <div className="truncate text-body text-foreground">{r.title || r.prompt_preview || r.task_id}</div>
                        <div className="truncate text-micro text-muted-foreground">{r.task_id} · {kindLabel(r.kind)}</div>
                      </div>
                    ) },
                    { key: 'session_id', title: '会话', render: (r) => <span className="font-mono text-caption">{r.session_id}</span> },
                    { key: 'created_at', title: '创建', render: (r) => fmtTime(r.created_at) },
                    { key: 'updated_at', title: '最近更新', render: (r) => fmtTime(r.updated_at) },
                    { key: 'actions', title: '操作', sortable: false, render: (r) => (
                      <Button type="button" variant="default" size="xs" onClick={() => setSelectedId(r.task_id)}>
                        <Eye size={11} /> 详情
                      </Button>
                    ) },
                  ] }
                />
              )}
            </Card>

            <div ref={detailRef}>
              {detailLoading && !detail ? <Loading text="加载任务详情…" /> : null}
              {detail && task && (
                <>
                  <SectionTitle
                    title={'任务详情 · ' + task.task_id}
                    description={(blockedReasons.length > 0 || detail.failed_steps.length > 0)
                      ? '有阻塞或未解除的失败步骤，先看下面的原因再决定取消 / 恢复 / 裁决'
                      : '步骤与事件来自任务台账；人工裁决与恢复会写事件和审计'}
                    dot={false}
                    actions={(
                      <>
                        <Button
                          type="button" variant="default" size="sm"
                          disabled={busy !== '' || ['cancelled', 'succeeded', 'partial', 'failed'].includes(task.status)}
                          onClick={() => void doCancel(task.task_id)}
                        >
                          取消任务
                        </Button>
                        <Button
                          type="button" variant="primary" size="sm"
                          disabled={busy !== '' || task.status !== 'blocked'}
                          onClick={() => void doResume(task.task_id)}
                        >
                          <RotateCcw size={12} /> 恢复任务
                        </Button>
                      </>
                    )}
                  />

                  {task.status === 'blocked' && detail.blocked && (
                    <div className="mb-3">
                      <Notice tone="warning" size="sm">
                        已阻塞：{BLOCK_LABEL[detail.blocked.reason] ?? detail.blocked.reason}
                        {detail.blocked.detail ? ' · ' + detail.blocked.detail : ''}
                        {detail.blocked.waiting_on.length > 0 ? ' · 等待对象：' + detail.blocked.waiting_on.join('、') : ''}
                        {detail.blocked.ttl_at ? ' · 到期 ' + fmtTime(detail.blocked.ttl_at) : ''}
                      </Notice>
                    </div>
                  )}
                  {task.status === 'blocked' && task.block_reason === 'needs_reconcile' && detail.failed_steps.some((s) => s.status === 'uncertain' && !s.resolved_by) && (
                    <div className="mb-3">
                      <Notice tone="warning" size="sm">
                        存在 uncertain 步骤：请先在下方步骤表里逐条人工裁决（标记成功 / 标记失败），再点「恢复任务」。
                      </Notice>
                    </div>
                  )}
                  {(task.error_code || task.error_message) && (
                    <div className="mb-3">
                      <ErrorBox message={'错误 ' + (task.error_code || '—') + '：' + (task.error_message || '—')} />
                    </div>
                  )}

                  <Card title="任务字段" className="mb-4">
                    <div className="grid grid-cols-2 gap-x-6 gap-y-2 text-caption md:grid-cols-4">
                      <div><span className="text-muted-foreground">状态：</span><Badge tone={toneOf(task.status)} size="sm">{statusLabel(task.status)}</Badge></div>
                      <div><span className="text-muted-foreground">类型：</span>{kindLabel(task.kind)}</div>
                      <div><span className="text-muted-foreground">会话：</span><span className="font-mono">{task.session_id}</span></div>
                      <div><span className="text-muted-foreground">版本：</span><span className="font-mono">v{task.version}</span></div>
                      <div><span className="text-muted-foreground">创建：</span>{fmtTime(task.created_at)}</div>
                      <div><span className="text-muted-foreground">开始：</span>{fmtTime(task.started_at)}</div>
                      <div><span className="text-muted-foreground">结束：</span>{fmtTime(task.ended_at)}</div>
                      <div><span className="text-muted-foreground">最近心跳：</span>{fmtTime(task.heartbeat_at)}</div>
                      <div><span className="text-muted-foreground">恢复次数：</span>{task.resume_count}</div>
                      <div><span className="text-muted-foreground">未解除失败：</span>{task.unresolved_failures}</div>
                      <div><span className="text-muted-foreground">告警数：</span>{task.warnings}</div>
                      <div><span className="text-muted-foreground">trace：</span><span className="font-mono">{task.trace_id || '—'}</span></div>
                    </div>
                    {task.prompt_preview && (
                      <p className="mt-3 whitespace-pre-wrap break-words text-caption text-muted-foreground">提示词预览：{task.prompt_preview}</p>
                    )}
                    {task.result_summary && (
                      <p className="mt-2 whitespace-pre-wrap break-words text-caption text-muted-foreground">结果摘要：{task.result_summary}</p>
                    )}
                  </Card>

                  <Card title={'步骤（最近 ' + detail.steps.length + ' / 共 ' + detail.steps_total + '）'} className="mb-4">
                    <DataTable<TaskStep>
                      data={detail.steps}
                      keyField="step_id"
                      empty="还没有步骤记录"
                      sortable
                      columns={[
                        { key: 'seq', title: '序号', render: (s) => <span className="font-mono">{s.seq}</span> },
                        { key: 'name', title: '步骤', render: (s) => (
                          <div className="min-w-0">
                            <div className="truncate text-body text-foreground">{s.name || s.step_id}</div>
                            <div className="text-micro text-muted-foreground">{s.kind} · 尝试 {s.attempt}</div>
                          </div>
                        ) },
                        { key: 'status', title: '状态', render: (s) => (
                          <Badge tone={s.status === 'succeeded' ? 'success' : s.status === 'failed' ? 'danger' : s.status === 'uncertain' ? 'warning' : 'neutral'} size="sm">
                            {stepLabel(s.status)}
                          </Badge>
                        ) },
                        { key: 'duration_ms', title: '耗时', render: (s) => fmtDuration(s.duration_ms) },
                        { key: 'preview', title: '输入 / 输出预览', sortable: false, render: (s) => (
                          <div className="max-w-sm text-caption text-muted-foreground">
                            {s.input_preview ? <div className="truncate">入：{s.input_preview}</div> : null}
                            {s.output_preview ? <div className="truncate">出：{s.output_preview}</div> : null}
                            {s.error_code ? <div className="truncate text-red-300">错：{s.error_code}{s.error_message ? ' · ' + s.error_message : ''}</div> : null}
                            {s.resolved_by ? <div className="truncate text-emerald-300">已由 {s.resolved_by} 解除</div> : null}
                          </div>
                        ) },
                        { key: 'actions', title: '人工裁决', sortable: false, render: (s) => (
                          s.status === 'uncertain' && !s.resolved_by ? (
                            <div className="flex items-center gap-1">
                              <Button type="button" variant="default" size="xs" disabled={busy !== ''}
                                onClick={() => { setReconcileTarget({ step: s, resolution: 'succeeded' }); setReconcileNote('') }}>
                                标记成功
                              </Button>
                              <Button type="button" variant="danger-outline" size="xs" disabled={busy !== ''}
                                onClick={() => { setReconcileTarget({ step: s, resolution: 'failed' }); setReconcileNote('') }}>
                                标记失败
                              </Button>
                            </div>
                          ) : (
                            <span className="text-caption text-muted-foreground">—</span>
                          )
                        ) },
                      ] }
                    />
                  </Card>

                  <Card title={'事件时间线（最近 ' + events.length + ' 条）'}>
                    <DataTable<TaskEvent>
                      data={events}
                      keyField="global_seq"
                      empty="暂无事件"
                      sortable
                      columns={[
                        { key: 'seq', title: '序号', render: (e) => <span className="font-mono">{e.seq}</span> },
                        { key: 'at', title: '时间', render: (e) => fmtTime(e.at) },
                        { key: 'type', title: '事件', render: (e) => <span className="font-mono text-caption">{e.type}</span> },
                        { key: 'actor', title: '主体', render: (e) => e.actor || '—' },
                        { key: 'transition', title: '状态迁移', sortable: false, render: (e) => (e.from_status || e.to_status) ? (statusLabel(e.from_status || '—') + ' → ' + statusLabel(e.to_status || '—')) : '—' },
                        { key: 'payload', title: '负载摘要', sortable: false, render: (e) => <span className="font-mono text-micro text-muted-foreground">{JSON.stringify(e.payload ?? {}).slice(0, 160)}</span> },
                      ] }
                    />
                  </Card>
                </>
              )}
            </div>
          </>
        )}
      </div>

      <SessionTasksHelp open={helpOpen} onClose={() => setHelpOpen(false)} />

      <ModalBase
        open={Boolean(reconcileTarget)}
        onClose={() => { if (!busy.startsWith('reconcile:')) { setReconcileTarget(null); setReconcileNote('') } }}
        title="人工裁决步骤"
        header={(
          <span className="flex items-center gap-2">
            <BookOpen size={14} className="text-primary" /> 人工裁决步骤
            <span className="text-caption font-normal text-muted-foreground">只对 uncertain 步骤生效，会写事件与审计</span>
          </span>
        )}
        width="max-w-xl"
        closeButton
        testId="session-tasks-reconcile-modal"
        footer={(
          <>
            <Button type="button" variant="default" size="xs"
              disabled={busy.startsWith('reconcile:')}
              onClick={() => { setReconcileTarget(null); setReconcileNote('') }}>取消</Button>
            <Button type="button" variant="primary" size="xs"
              disabled={busy.startsWith('reconcile:')} onClick={() => void doReconcile()}>确认裁决</Button>
          </>
        )}
      >
        {reconcileTarget && (
          <div className="space-y-2 text-caption text-slate-300">
            <p>步骤：<span className="font-mono text-slate-100">{reconcileTarget.step.name || reconcileTarget.step.step_id}</span>（{stepLabel(reconcileTarget.step.status)}）</p>
            <p>
              {reconcileTarget.resolution === 'succeeded'
                ? '标记为成功：人工确认该步骤实际已成功，解除它的失败计数；任务之后可继续恢复。'
                : '标记为失败：人工确认该步骤确实失败，它仍计入未解决失败；任务恢复前需要重试或显式处理。'}
            </p>
            <Input label="裁决备注（可选）" size="sm" value={reconcileNote}
              onChange={(e) => setReconcileNote(e.target.value)} placeholder="例如：已核对文件已写入" />
            <p className="text-amber-300">裁决会写事件与审计；当前不提供撤销，请先核对工作区 / 工具结果。</p>
          </div>
        )}
      </ModalBase>
    </div>
  )
}
