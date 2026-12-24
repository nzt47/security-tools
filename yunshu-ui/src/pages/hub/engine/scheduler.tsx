/**
 * 定时任务 —— 调度任务管理
 * 数据源：/api/schedules（列表/创建/暂停/恢复/删除）
 */
import { useEffect, useState } from 'react'
import { Plus, Trash2, Pause, Play, Zap, Loader2, History as HistoryIcon, Pencil } from 'lucide-react'
import { Badge, Button, Card, DataTable, ErrorBox, hubDelete, hubGet, hubPost, Input, Loading, ModalBase, SectionTitle, Select, Switch, Textarea } from '../components/ui'

import {
  SCHEDULES,
  scheduleById,
  schedulePause,
  scheduleResume,
  SCHEDULER_OVERVIEW,
  SCHEDULER_CONFIGURE,
  SCHEDULER_EXECUTE_NOW,
  SCHEDULER_CREATE,
  SCHEDULER_UPDATE,
  SCHEDULER_DELETE,
  schedulerAgentPromptDetail,
  SCHEDULER_HISTORY,
  SCHEDULES_HISTORY,
} from '@/api/endpoints';
// 【P1-front 第三批】后端 GET /api/schedules 已带 X-Envelope: v2，改用显式信封解析。
// 同路径的 POST（创建任务）是另一个端点，仍是普通 JSON。
import { getEnvelope } from '@/api/envelope';

interface Task {
  id: string
  name: string
  action?: string
  interval_minutes?: number
  cron_expr?: string
  enabled?: boolean
  next_run?: string
  [k: string]: unknown
}

/** `GET /api/schedules` 的业务载荷（后端：`{ok, tasks, total}`）。 */
interface ScheduleList {
  ok?: boolean
  tasks?: Task[]
  total?: number
}

/** `GET /api/scheduler/overview` 的单条任务（调度器运行态）。 */
interface SchedTask {
  name: string
  task_id?: string
  type: string
  enabled: boolean
  last_run?: string | null
  schedule_text: string
  kind: 'cron' | 'interval' | 'rrule' | 'command'
  hour?: number | null
  minute?: number | null
  zero_token?: boolean | null
  /** 零 token 判据（后端声明时写，悬浮展示；空 = 没声明判据） */
  zero_token_note?: string
  /** 这条任务做什么（后端注册时声明，或按名字回落；空 = 没写说明） */
  description?: string
  /** true = 是否零 token 取决于运行时开关（如 dry_run），此时零 token 表示"当前配置下的实际行为" */
  zero_token_conditional?: boolean
  owner?: string
  editable_time?: boolean
  /** 计划任务（agent_prompt）：执行模式 / prompt 摘要 / 最近投递会话（完整 prompt 走详情接口） */
  mode?: string
  prompt_preview?: string
  session_id?: string
  target?: string
  target_session_id?: string
  rrule?: string
  timezone?: string
}

/** 计划任务「指令投递」（agent_prompt）完整配置（编辑预填来自详情接口）。 */
interface PromptTaskConfig {
  id: string
  version?: number
  name: string
  prompt: string
  mode?: string
  interval_sec?: number
  cron?: { hour?: number; minute?: number; day_of_week?: number | null } | null
  rrule?: string
  timezone?: string
  timeout_sec?: number
  permission_mode?: string
  agent?: string
  line?: string
  enabled?: boolean
  target?: string
  target_session_id?: string
}

/** GET /api/scheduler/history 的单条执行记录（投递记录按 task_id 过滤后展示）。 */
interface DeliveryRecord {
  task_id?: string
  name?: string
  type?: string
  status?: string
  start_time?: string
  end_time?: string
  duration_ms?: number
  session_id?: string
  output?: string
  error?: string
  [k: string]: unknown
}

type PromptSchedule = 'interval' | 'daily' | 'weekly' | 'rrule'

interface PromptFormState {
  name: string
  prompt: string
  schedule: PromptSchedule
  intervalSec: string
  hour: string
  minute: string
  dayOfWeek: string
  rrule: string
  timezone: string
  mode: string
  permissionMode: string
  timeoutSec: string
  agent: string
  line: string
  enabled: boolean
  target: 'new_session' | 'this_session'
  targetSessionId: string
}

const MODE_OPTIONS = [
  { label: 'auto（自动）', value: 'auto' },
  { label: 'plain', value: 'plain' },
  { label: 'retrieval', value: 'retrieval' },
  { label: 'full', value: 'full' },
  { label: 'full_stream', value: 'full_stream' },
]

const PERMISSION_OPTIONS = [
  { label: '默认（按系统）', value: '' },
  { label: 'read_only', value: 'read_only' },
  { label: 'workspace', value: 'workspace' },
  { label: 'auto', value: 'auto' },
  { label: 'full', value: 'full' },
]
const TARGET_OPTIONS = [
  { label: '每次新建会话（new_session）', value: 'new_session' },
  { label: '投递回指定会话收件箱（this_session）', value: 'this_session' },
]

const WEEKDAY_OPTIONS = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']
  .map((label, i) => ({ label, value: String(i) }))

const PROMPT_SCHEDULE_OPTIONS = [
  { label: '按间隔（每隔 N 秒）', value: 'interval' },
  { label: '每天定时', value: 'daily' },
  { label: '每周定时', value: 'weekly' },
  { label: '自定义 RRULE（高级）', value: 'rrule' },
]

function emptyPromptForm(): PromptFormState {
  return {
    name: '', prompt: '', schedule: 'daily', intervalSec: '3600',
    hour: '09', minute: '00', dayOfWeek: '0', mode: 'auto',
    rrule: 'FREQ=DAILY;BYHOUR=9;BYMINUTE=0', timezone: '',
    permissionMode: '', timeoutSec: '900', agent: '', line: '', enabled: true,
    target: 'new_session', targetSessionId: '',
  }
}

function promptFormFromTask(task: PromptTaskConfig): PromptFormState {
  const cron = task.cron || null
  return {
    name: task.name || '',
    prompt: task.prompt || '',
    schedule: cron ? (cron.day_of_week == null ? 'daily' : 'weekly')
      : (task.rrule ? 'rrule' : 'interval'),
    intervalSec: String(task.interval_sec ?? 3600),
    hour: String(cron?.hour ?? 9),
    minute: String(cron?.minute ?? 0),
    dayOfWeek: String(cron?.day_of_week ?? 0),
    rrule: task.rrule || 'FREQ=DAILY;BYHOUR=9;BYMINUTE=0',
    timezone: task.timezone || '',
    mode: task.mode || 'auto',
    permissionMode: task.permission_mode || '',
    timeoutSec: String(task.timeout_sec ?? 900),
    agent: task.agent || '',
    line: task.line || '',
    enabled: task.enabled !== false,
    target: task.target === 'this_session' ? 'this_session' : 'new_session',
    targetSessionId: task.target_session_id || '',
  }
}

/** 表单 → create/update 的字段（排程二选一，与后端校验同口径）。 */
function promptPayload(form: PromptFormState): Record<string, unknown> {
  const out: Record<string, unknown> = {
    name: form.name.trim(),
    prompt: form.prompt,
    mode: form.mode,
    permission_mode: form.permissionMode,
    timeout_sec: Number(form.timeoutSec) || undefined,
    agent: form.agent.trim(),
    line: form.line.trim(),
    enabled: form.enabled,
    target: form.target,
  }
  if (form.target === 'this_session') out.target_session_id = form.targetSessionId.trim()
  if (form.schedule === 'interval') {
    out.interval_sec = Number(form.intervalSec)
  } else if (form.schedule === 'rrule') {
    out.rrule = form.rrule.trim()
    out.timezone = form.timezone.trim()
  } else {
    const cron: { hour: number; minute: number; day_of_week?: number | null } = {
      hour: Number(form.hour), minute: Number(form.minute),
    }
    if (form.schedule === 'weekly') cron.day_of_week = Number(form.dayOfWeek)
    out.cron = cron
  }
  return out
}

export default function EngineScheduler() {
  const [tasks, setTasks] = useState<Task[]>([])
  const [sched, setSched] = useState<SchedTask[]>([])
  const [schedMsg, setSchedMsg] = useState('')
  /** 正在"立即执行"的任务 id（同一时刻只允许一个，避免重复触发同一条任务） */
  const [busyRun, setBusyRun] = useState('')
  /** 另一族调度器（agent.scheduling）的执行历史：不自动拉，点开才拉 */
  const [histOpen, setHistOpen] = useState(false)
  const [histRows, setHistRows] = useState<Record<string, unknown>[]>([])
  const [histBusy, setHistBusy] = useState(false)
  const [editName, setEditName] = useState('')
  const [editHour, setEditHour] = useState('')
  const [editMinute, setEditMinute] = useState('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [showForm, setShowForm] = useState(false)
  const [name, setName] = useState('')
  const [action, setAction] = useState('')
  const [interval, setInterval] = useState('30')
  const [cron, setCron] = useState('')
  /** 计划任务（agent_prompt）新建/编辑弹窗 */
  const [promptOpen, setPromptOpen] = useState(false)
  const [promptEditingId, setPromptEditingId] = useState('')
  const [promptVersion, setPromptVersion] = useState<number | undefined>(undefined)
  const [promptForm, setPromptForm] = useState<PromptFormState>(emptyPromptForm)
  const [promptBusy, setPromptBusy] = useState(false)
  const [promptError, setPromptError] = useState('')
  /** 每任务投递记录弹窗 */
  const [recordTask, setRecordTask] = useState<SchedTask | null>(null)
  const [recordRows, setRecordRows] = useState<DeliveryRecord[]>([])
  const [recordBusy, setRecordBusy] = useState(false)
  const [recordError, setRecordError] = useState('')

  const loadSched = () => {
    getEnvelope<{ tasks?: SchedTask[] }>(SCHEDULER_OVERVIEW).then((d) => {
      setSched(d?.tasks ?? [])
    }).catch((e) => { setSchedMsg(String(e)) })
  }

  const load = () => {
    setLoading(true)
    getEnvelope<ScheduleList>(SCHEDULES).then((d) => {
      setTasks(d?.tasks ?? [])
      setLoading(false)
    }).catch((e) => { setError(String(e)); setLoading(false) })
    loadSched()
  }

  useEffect(load, [])

  const create = async () => {
    try {
      await hubPost(SCHEDULES, {
        name, action, interval_minutes: Number(interval) || 0, cron_expr: cron,
      })
      setShowForm(false)
      setName(''); setAction(''); setCron('')
      load()
    } catch (e) { setError(String(e)) }
  }

  const pause = async (id: string) => {
    try { await hubPost(schedulePause(id)); load() } catch (e) { setError(String(e)) }
  }
  const resume = async (id: string) => {
    try { await hubPost(scheduleResume(id)); load() } catch (e) { setError(String(e)) }
  }
  const remove = async (id: string) => {
    try { await hubDelete(scheduleById(id)); load() } catch (e) { setError(String(e)) }
  }

  const toggleSched = async (t: SchedTask) => {
    try {
      await hubPost(SCHEDULER_CONFIGURE, { name: t.name, enabled: !t.enabled })
      setSchedMsg(`${t.name}：已${t.enabled ? '暂停' : '恢复'}`)
      loadSched()
    } catch (e) { setSchedMsg(String(e)) }
  }

  /** 立即执行（id 基，agent.task_scheduler）：只触发一次，不改调度计划。 */
  const runNow = async (t: SchedTask) => {
    if (!t.task_id) { setSchedMsg('该任务没有 task_id，无法立即执行'); return }
    setBusyRun(t.task_id)
    try {
      const r = await hubPost<{ ok?: boolean; error?: string; result?: unknown }>(SCHEDULER_EXECUTE_NOW, { id: t.task_id })
      setSchedMsg(r?.ok === false
        ? ('立即执行失败：' + (r.error || 'ok=false'))
        : (t.name + '：已立即执行一次（未改动调度计划）'))
      loadSched()
    } catch (e) { setSchedMsg(String(e)) } finally { setBusyRun('') }
  }

  const patchPrompt = (patch: Partial<PromptFormState>) => setPromptForm((f) => ({ ...f, ...patch }))

  const openPromptCreate = () => {
    setPromptEditingId('')
    setPromptVersion(undefined)
    setPromptForm(emptyPromptForm())
    setPromptError('')
    setPromptOpen(true)
  }

  /** 编辑预填要完整 prompt（总览只给 prompt_preview），所以先按 id 取详情。 */
  const openPromptEdit = async (t: SchedTask) => {
    if (!t.task_id) return
    try {
      const d = await getEnvelope<{ task?: PromptTaskConfig }>(schedulerAgentPromptDetail(t.task_id))
      const task = d?.task
      if (!task) throw new Error('任务不存在或已被删除')
      setPromptEditingId(t.task_id)
      setPromptVersion(typeof task.version === 'number' ? task.version : undefined)
      setPromptForm(promptFormFromTask(task))
      setPromptError('')
      setPromptOpen(true)
    } catch (e) { setSchedMsg(String(e)) }
  }

  const savePromptTask = async () => {
    const name = promptForm.name.trim()
    if (!name) { setPromptError('任务名称不能为空'); return }
    if (!promptForm.prompt.trim()) { setPromptError('提示词不能为空'); return }
    setPromptBusy(true)
    setPromptError('')
    try {
      const payload = promptPayload(promptForm)
      if (promptEditingId) {
        const r = await hubPost<{ ok?: boolean; error?: string }>(SCHEDULER_UPDATE, {
          id: promptEditingId, expected_version: promptVersion, ...payload,
        })
        if (r?.ok === false) throw new Error(r.error || '保存失败')
        setSchedMsg('计划任务「' + name + '」已保存')
      } else {
        const r = await hubPost<{ ok?: boolean; error?: string }>(SCHEDULER_CREATE, { type: 'agent_prompt', ...payload })
        if (r?.ok === false) throw new Error(r.error || '创建失败')
        setSchedMsg('计划任务「' + name + '」已创建')
      }
      setPromptOpen(false)
      loadSched()
    } catch (e) { setPromptError(String(e)) } finally { setPromptBusy(false) }
  }

  const removePromptTask = async (t: SchedTask) => {
    if (!t.task_id) return
    if (!window.confirm('删除计划任务「' + t.name + '」？删除后不可恢复。')) return
    try {
      const r = await hubPost<{ ok?: boolean; deleted?: boolean; error?: string }>(SCHEDULER_DELETE, { id: t.task_id })
      if (r?.deleted === false) throw new Error(r.error || '删除失败')
      setSchedMsg(t.name + '：已删除')
      loadSched()
    } catch (e) { setSchedMsg(String(e)) }
  }

  const openRecords = async (t: SchedTask) => {
    if (!t.task_id) return
    setRecordTask(t)
    setRecordRows([])
    setRecordError('')
    setRecordBusy(true)
    try {
      const qs = new URLSearchParams({ type: 'agent_prompt', task_id: t.task_id, limit: '20' })
      const r = await hubGet<{ history?: DeliveryRecord[] }>(SCHEDULER_HISTORY + '?' + qs.toString())
      setRecordRows(Array.isArray(r?.history) ? r.history : [])
    } catch (e) { setRecordError(String(e)) } finally { setRecordBusy(false) }
  }

  /** 另一族调度器（/api/schedules）的执行历史：点开才拉，避免每次进页面都打一遍。 */
  const loadHist = async () => {
    setHistBusy(true)
    try {
      const r = await hubGet<{ history?: Record<string, unknown>[] }>(SCHEDULES_HISTORY + '?limit=20')
      setHistRows(r?.history ?? [])
    } catch (e) { setSchedMsg(String(e)) } finally { setHistBusy(false) }
  }

  const pickTask = (name: string) => {
    setEditName(name)
    const t = sched.find((x) => x.name === name)
    setEditHour(t?.hour == null ? '' : String(t.hour))
    setEditMinute(t?.minute == null ? '' : String(t.minute))
  }

  const saveSchedule = async () => {
    if (!editName) { setSchedMsg('先选一个要改时刻的任务'); return }
    try {
      await hubPost(SCHEDULER_CONFIGURE, {
        name: editName, hour: Number(editHour), minute: Number(editMinute),
      })
      setSchedMsg(`${editName}：已改为每天 ${editHour.padStart(2, '0')}:${editMinute.padStart(2, '0')}`)
      loadSched()
    } catch (e) { setSchedMsg(String(e)) }
  }

  return (
    <div className="p-6">
      <SectionTitle
        title="定时任务"
        description="调度任务管理（间隔 / cron）"
        actions={<Button variant="primary" size="sm" onClick={() => setShowForm(!showForm)}><Plus size={12} /> 新建任务</Button>}
      />
      {error && <div className="mb-4"><ErrorBox message={error} /></div>}
      {showForm && (
        <Card className="mb-4">
          <div className="grid gap-2 md:grid-cols-5">
            <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="任务名称 *" size="md" />
            <Input value={action} onChange={(e) => setAction(e.target.value)} placeholder="动作 (action)" size="md" />
            <Input value={interval} onChange={(e) => setInterval(e.target.value)} placeholder="间隔(分钟)" size="md" />
            <Input value={cron} onChange={(e) => setCron(e.target.value)} placeholder="cron 表达式(可选)" size="md" />
            <Button onClick={create} variant="primary" size="sm">创建</Button>
          </div>
          <p className="mt-2 text-micro text-amber-400" data-testid="scheduler-action-unimplemented">
            action 调度尚未实现：填写「动作」会被后端拒绝（400 NOT_IMPLEMENTED），请留空创建占位任务，或改用系统命令调度。
          </p>
        </Card>
      )}
      {loading ? <Loading /> : (
        <Card>
          <DataTable
            data={tasks}
            keyField="id"
            sortable
            columns={[
              { key: 'name', title: '任务', render: (r) => <span className="text-slate-200">{String(r.name)}</span> },
              { key: 'action', title: '动作', render: (r) => (r.action ? <span className="font-mono text-xs text-cyan-400">{String(r.action)}</span> : '-') },
              {
                key: 'interval', title: '调度',
                render: (r) => (
                  <span className="font-mono text-xs text-slate-400">
                    {r.cron_expr ? String(r.cron_expr) : r.interval_minutes ? `每 ${r.interval_minutes} 分钟` : '-'}
                  </span>
                ),
              },
              { key: 'enabled', title: '状态', render: (r) => <Badge color={r.enabled ? 'green' : 'slate'}>{r.enabled ? '运行中' : '已暂停'}</Badge> },
              {
                key: 'actions', title: '操作', sortable: false,
                render: (r) => (
                  <div className="flex gap-2">
                    <Button onClick={() => (r.enabled ? pause(String(r.id)) : resume(String(r.id)))} variant="default" size="xs">
                      {r.enabled ? <Pause size={11} /> : <Play size={11} />} {r.enabled ? '暂停' : '恢复'}
                    </Button>
                    <Button onClick={() => remove(String(r.id))} variant="danger-outline" size="xs">
                      <Trash2 size={11} /> 删除
                    </Button>
                  </div>
                ),
              },
            ]}
          />
        </Card>
      )}
      <Card className="mt-4">
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <h3 className="text-body font-medium text-slate-200">调度器任务（真实执行）</h3>
          <span className="text-xs text-slate-500">
            「零 token」= 调用链不含 LLM（悬浮看判据）；带「条件」= 取决于运行时开关（如 dry_run）；改时刻即时生效并写入 data/scheduler_overrides.json。计划任务（含 LLM）可在此新建/编辑/删除。
          </span>
          <Button type="button" variant="primary" size="xs" className="ml-auto" onClick={openPromptCreate}>
            <Plus size={11} /> 新建计划任务
          </Button>
        </div>
        {schedMsg && <div className="mb-2 text-xs text-cyan-400">{schedMsg}</div>}
        {sched.length === 0 ? <div className="text-xs text-slate-500">调度器里还没有任务</div> : (
          <DataTable
            data={sched}
            keyField="name"
            sortable
            filterable
            filterPlaceholder="按任务 / 说明筛选"
            columns={[
              { key: 'name', title: '任务', render: (r) => <span className="text-slate-200">{r.name}</span> },
              {
                key: 'kind', title: '类型',
                render: (r) => <span className="font-mono text-xs text-slate-400">{r.kind === 'cron' ? '每日' : r.kind === 'interval' ? '间隔' : r.kind === 'rrule' ? 'RRULE' : '命令'}</span>,
              },
              { key: 'schedule_text', title: '排程', render: (r) => <span className="font-mono text-xs text-cyan-400">{r.schedule_text}</span> },
              {
                key: 'description', title: '说明',
                render: (r) => r.description
                  ? <span className="block max-w-[26rem] text-xs leading-snug text-slate-400" title={r.description} data-testid={'task-desc-' + r.name}>{r.description}</span>
                  : <span className="text-xs text-slate-600" title="这条任务还没写说明（后端可显式传 description=，或补 DEFAULT_TASK_DESCRIPTIONS）">—</span>,
              },
              {
                key: 'zero_token', title: '零 token',
                render: (r) => {
                  // 三态必须都有明确落点：未声明就如实标「未声明」，不猜成"零 token"
                  const note = r.zero_token_note || (r.owner ? '来源：' + r.owner : '')
                  if (r.zero_token === true) {
                    return r.zero_token_conditional
                      ? <span title={note}><Badge color="amber">零 token（条件）</Badge></span>
                      : <span title={note}><Badge color="green">零 token</Badge></span>
                  }
                  if (r.zero_token === false) {
                    return <span title={note}><Badge color="slate">含 LLM</Badge></span>
                  }
                  return <span title="该任务未声明调用链是否含 LLM"><Badge color="slate">未声明</Badge></span>
                },
              },
              { key: 'enabled', title: '状态', render: (r) => <Badge color={r.enabled ? 'green' : 'slate'}>{r.enabled ? '运行中' : '已暂停'}</Badge> },
              {
                key: 'actions', title: '操作', sortable: false,
                render: (r) => (
                  <div className="flex flex-wrap items-center gap-1.5">
                    <Button onClick={() => toggleSched(r)} variant="default" size="xs">
                      {r.enabled ? <Pause size={11} /> : <Play size={11} />} {r.enabled ? '暂停' : '恢复'}
                    </Button>
                    {/* id 基的两条（agent.task_scheduler 同族）：立即执行 / 启停 */}
                    <Button onClick={() => void runNow(r)} disabled={!r.task_id || busyRun !== ''} aria-label={'立即执行 ' + r.name} variant="accent" size="xs">
                      {busyRun === r.task_id ? <Loader2 size={11} className="animate-spin" /> : <Zap size={11} />} 立即执行
                    </Button>
                    {r.type === 'agent_prompt' && (
                      <>
                        <Button type="button" onClick={() => void openRecords(r)} variant="default" size="xs">
                          <HistoryIcon size={11} /> 记录
                        </Button>
                        <Button type="button" onClick={() => void openPromptEdit(r)} variant="default" size="xs">
                          <Pencil size={11} /> 编辑
                        </Button>
                        <Button type="button" onClick={() => void removePromptTask(r)} variant="danger-outline" size="xs">
                          <Trash2 size={11} /> 删除
                        </Button>
                      </>
                    )}
                    {/* 不做「按 id 启停」：SCHEDULER_CONFIGURE 已能按名翻转 enabled，
                        同一调度器再给一条 id 基的同效通道，只会让人以为两者行为不同。 */}
                  </div>
                ),
              },
            ]}
          />
        )}
        <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
          <Select
            size="sm"
            className="w-64"
            value={editName}
            onChange={(v) => pickTask(v)}
            aria-label="选择要改时刻的任务"
            placeholder="选择要改时刻的任务…"
            placeholderOptionDisabled={false}
            options={sched.filter((t) => t.editable_time).map((t) => ({
              label: t.name + '（' + t.schedule_text + '）',
              value: t.name,
            }))}
          />
          <Input value={editHour} onChange={(e) => setEditHour(e.target.value)} placeholder="时 0-23" size="xs" className="w-24" />
          <Input value={editMinute} onChange={(e) => setEditMinute(e.target.value)} placeholder="分 0-59" size="xs" className="w-24" />
          <Button onClick={saveSchedule} variant="primary" size="xs">保存时刻</Button>
        </div>
      </Card>

      {/* 另一族调度器（agent.scheduling）的执行历史。
          为什么单独一块：上面这张表来自 agent.task_scheduler（cron/interval python 任务），
          而本页的「删除/暂停」走的是 /api/schedules/<id>（agent.scheduling）。两个调度器，
          两块数据；合成一张表会让人分不清"这条记录是哪族跑出来的"。 */}
      <Card className="mt-4" title="执行记录（/api/schedules 那一族调度器）">
        <div className="mb-2 flex flex-wrap items-center gap-2 text-caption text-slate-500">
          <HistoryIcon size={11} className="text-cyan-400" />
          <span>与上方任务表<strong>不是同一个调度器</strong> —— 这里只列通过 /api/schedules 登记的调度器跑出的记录。</span>
          <Button type="button" onClick={() => { setHistOpen((v) => !v); if (!histOpen) void loadHist() }} className="ml-auto" aria-label="展开执行记录" variant="default" size="xs">
            {histBusy ? <Loader2 size={10} className="animate-spin" /> : <HistoryIcon size={10} />} {histOpen ? '收起' : '查看最近 20 条'}
          </Button>
        </div>
        {histOpen && (
          <div className="flex flex-col gap-1">
            {histRows.map((h, i) => (
              <div key={String(h.id ?? h.task_id ?? i)} className="flex flex-wrap items-center gap-2 rounded-sm border border-slate-800 bg-slate-950/60 px-2 py-1 text-caption">
                <span className="font-mono text-micro text-slate-500">{String(h.finished_at ?? h.timestamp ?? h.started_at ?? '')}</span>
                <span className="text-slate-300">{String(h.name ?? h.task_name ?? h.task_id ?? '')}</span>
                <Badge color={h.ok === false || h.success === false ? 'red' : 'green'}>
                  {h.ok === false || h.success === false ? '失败' : '成功'}
                </Badge>
                <span className="truncate text-micro text-slate-600">{String(h.error ?? h.result ?? '')}</span>
              </div>
            ))}
            {histRows.length === 0 && <div className="text-caption text-slate-500">没有记录。</div>}
          </div>
        )}
      </Card>

      {promptOpen && (
        <ModalBase
          open
          onClose={() => { if (!promptBusy) setPromptOpen(false) }}
          title={promptEditingId ? '编辑计划任务' : '新建计划任务'}
          closeButton
          width="max-w-2xl"
          scrollable
          bodyClassName="space-y-3"
          footer={(
            <>
              <Button type="button" variant="default" size="sm" onClick={() => setPromptOpen(false)} disabled={promptBusy}>取消</Button>
              <Button type="button" variant="primary" size="sm" onClick={() => void savePromptTask()} disabled={promptBusy}>
                {promptBusy ? <Loader2 size={11} className="animate-spin" /> : <Plus size={11} />} {promptEditingId ? '保存' : '创建'}
              </Button>
            </>
          )}
        >
          <div className="text-micro text-slate-500">
            到点默认新建一个工作台会话并执行下面的提示词（会调用模型，记「含 LLM」）；
            投递目标选 this_session 时改为投进指定会话的收件箱（会话空闲后执行，不新建会话）。
            任务名称需唯一；投放目标留空 = 默认主线与母体。
          </div>
          {promptError && <ErrorBox message={promptError} />}
          <div className="grid gap-3 md:grid-cols-2">
            <label className="flex flex-col gap-1 text-caption text-slate-400">
              任务名称 *
              <Input
                value={promptForm.name}
                onChange={(e) => patchPrompt({ name: e.target.value })}
                placeholder="如：每日巡检"
                size="md"
                aria-label="计划任务名称"
              />
            </label>
            <label className="flex flex-col gap-1 text-caption text-slate-400">
              调度方式
              <Select
                size="md"
                hidePlaceholder
                value={promptForm.schedule}
                onChange={(v) => patchPrompt({ schedule: v as PromptSchedule })}
                aria-label="计划任务调度方式"
                options={PROMPT_SCHEDULE_OPTIONS}
              />
            </label>
          </div>
          <div>
            <div className="mb-1 text-caption text-slate-400">提示词 *（到点作为首条消息投递）</div>
            <Textarea
              size="md"
              rows={6}
              spellCheck={false}
              value={promptForm.prompt}
              onChange={(e) => patchPrompt({ prompt: e.target.value })}
              placeholder="例如：检查服务健康并汇总异常项"
              aria-label="计划任务提示词"
            />
          </div>
          <div className="grid gap-3 md:grid-cols-2">
            <label className="flex flex-col gap-1 text-caption text-slate-400">
              投递目标
              <Select
                size="md"
                hidePlaceholder
                value={promptForm.target}
                onChange={(v) => patchPrompt({ target: v as 'new_session' | 'this_session' })}
                aria-label="计划任务投递目标"
                options={TARGET_OPTIONS}
              />
              <span className="text-micro text-slate-500">this_session = 投回指定会话收件箱；模型工具 schedule_create 会自动用当前会话</span>
            </label>
            {promptForm.target === 'this_session' && (
              <label className="flex flex-col gap-1 text-caption text-slate-400">
                目标会话 ID *
                <Input
                  value={promptForm.targetSessionId}
                  onChange={(e) => patchPrompt({ targetSessionId: e.target.value })}
                  placeholder="sess_…"
                  size="md"
                  aria-label="计划任务目标会话 ID"
                />
              </label>
            )}
          </div>
          {promptForm.schedule === 'interval' ? (
            <label className="flex max-w-xs flex-col gap-1 text-caption text-slate-400">
              间隔秒数 *
              <Input
                type="number"
                min={1}
                max={2592000}
                value={promptForm.intervalSec}
                onChange={(e) => patchPrompt({ intervalSec: e.target.value })}
                size="md"
                aria-label="计划任务间隔秒数"
              />
              <span className="text-micro text-slate-500">1..2592000 秒；86400 = 每天一次（注册后先等一个间隔再首跑）</span>
            </label>
          ) : promptForm.schedule === 'rrule' ? (
            <div className="grid gap-3 md:grid-cols-2">
              <label className="flex flex-col gap-1 text-caption text-slate-400">
                RRULE（RFC5545 子集）*
                <Input
                  value={promptForm.rrule}
                  onChange={(e) => patchPrompt({ rrule: e.target.value })}
                  placeholder="FREQ=DAILY;BYHOUR=9;BYMINUTE=30"
                  size="md"
                  aria-label="计划任务 RRULE"
                />
              </label>
              <label className="flex flex-col gap-1 text-caption text-slate-400">
                时区（IANA，可选）
                <Input
                  value={promptForm.timezone}
                  onChange={(e) => patchPrompt({ timezone: e.target.value })}
                  placeholder="Asia/Shanghai；留空=本机时区"
                  size="md"
                  aria-label="计划任务时区"
                />
              </label>
              <div className="text-micro text-slate-500 md:col-span-2">
                支持 FREQ=DAILY/WEEKLY/MONTHLY/YEARLY，可配 INTERVAL、BYHOUR、BYMINUTE、BYDAY 等；不支持 HOURLY/MINUTELY/SECONDLY 与 BYSECOND。
              </div>
            </div>
          ) : (
            <div className="grid gap-3 md:grid-cols-3">
              <label className="flex flex-col gap-1 text-caption text-slate-400">
                时（0-23）*
                <Input
                  type="number"
                  min={0}
                  max={23}
                  value={promptForm.hour}
                  onChange={(e) => patchPrompt({ hour: e.target.value })}
                  size="md"
                  aria-label="计划任务小时"
                />
              </label>
              <label className="flex flex-col gap-1 text-caption text-slate-400">
                分（0-59）*
                <Input
                  type="number"
                  min={0}
                  max={59}
                  value={promptForm.minute}
                  onChange={(e) => patchPrompt({ minute: e.target.value })}
                  size="md"
                  aria-label="计划任务分钟"
                />
              </label>
              {promptForm.schedule === 'weekly' && (
                <label className="flex flex-col gap-1 text-caption text-slate-400">
                  星期
                  <Select
                    size="md"
                    hidePlaceholder
                    value={promptForm.dayOfWeek}
                    onChange={(v) => patchPrompt({ dayOfWeek: v })}
                    aria-label="计划任务星期"
                    options={WEEKDAY_OPTIONS}
                  />
                </label>
              )}
            </div>
          )}
          <div className="grid gap-3 md:grid-cols-3">
            <label className="flex flex-col gap-1 text-caption text-slate-400">
              执行模式
              <Select
                size="md"
                hidePlaceholder
                value={promptForm.mode}
                onChange={(v) => patchPrompt({ mode: v })}
                aria-label="计划任务执行模式"
                options={MODE_OPTIONS}
              />
            </label>
            <label className="flex flex-col gap-1 text-caption text-slate-400">
              权限档
              <Select
                size="md"
                hidePlaceholder
                value={promptForm.permissionMode}
                onChange={(v) => patchPrompt({ permissionMode: v })}
                aria-label="计划任务权限档"
                options={PERMISSION_OPTIONS}
              />
            </label>
            <label className="flex flex-col gap-1 text-caption text-slate-400">
              单次回合超时（秒）
              <Input
                type="number"
                min={30}
                max={7200}
                value={promptForm.timeoutSec}
                onChange={(e) => patchPrompt({ timeoutSec: e.target.value })}
                size="md"
                aria-label="计划任务超时秒数"
              />
            </label>
          </div>
          <div className="grid gap-3 md:grid-cols-2">
            <label className="flex flex-col gap-1 text-caption text-slate-400">
              分身（可选）
              <Input
                value={promptForm.agent}
                onChange={(e) => patchPrompt({ agent: e.target.value })}
                placeholder="留空 = 母体"
                size="md"
                aria-label="计划任务分身"
              />
            </label>
            <label className="flex flex-col gap-1 text-caption text-slate-400">
              主线（可选）
              <Input
                value={promptForm.line}
                onChange={(e) => patchPrompt({ line: e.target.value })}
                placeholder="留空 = 全局主线"
                size="md"
                aria-label="计划任务主线"
              />
            </label>
          </div>
          <div className="flex items-center gap-2">
            <Switch
              checked={promptForm.enabled}
              onCheckedChange={(v) => patchPrompt({ enabled: v })}
              label="启用计划任务"
              hint="关闭后任务保留，但到点不会投递"
            />
            <span className="text-caption text-slate-400">启用（关闭则只保存配置，不执行）</span>
          </div>
        </ModalBase>
      )}

      {recordTask && (
        <ModalBase
          open
          onClose={() => setRecordTask(null)}
          title={'投递记录 · ' + recordTask.name}
          closeButton
          width="max-w-3xl"
          scrollable
          bodyClassName="space-y-2"
        >
          <div className="text-micro text-slate-500">
            每次投递先写一条 running 回执（新建会话），完成后追加一条 success / failed 记录；这里显示该任务最近的 20 条。
          </div>
          {recordError && <ErrorBox message={recordError} />}
          {recordBusy ? <Loading text="读取中…" /> : (
            recordRows.length === 0 ? (
              <div className="text-caption text-slate-500">还没有投递记录（任务只创建未执行、或历史已裁剪）。</div>
            ) : (
              <div className="flex flex-col gap-1">
                {recordRows.map((h, i) => {
                  const st = String(h.status || '')
                  const ok = st === 'success'
                  const fail = st === 'failed'
                  const text = String(h.error || h.output || '')
                  return (
                    <div key={String(h.start_time ?? i) + ':' + i} className="rounded-sm border border-slate-800 bg-slate-950/60 px-2 py-1.5 text-caption">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-mono text-micro text-slate-500">{String(h.end_time ?? h.start_time ?? '')}</span>
                        <Badge color={ok ? 'green' : fail ? 'red' : st === 'running' ? 'cyan' : 'slate'}>
                          {st === 'running' ? '投递中/运行中' : st === 'success' ? '成功' : st === 'failed' ? '失败' : st === 'skipped' ? '跳过' : (st || '未知')}
                        </Badge>
                        <span className="font-mono text-micro text-slate-600">{String(h.duration_ms ?? 0)}ms</span>
                        {h.session_id && <span className="font-mono text-micro text-cyan-400">会话 {String(h.session_id)}</span>}
                      </div>
                      {text ? (
                        <div className="mt-0.5 line-clamp-2 text-slate-400" title={text}>{text}</div>
                      ) : null}
                    </div>
                  )
                })}
              </div>
            )
          )}
        </ModalBase>
      )}
    </div>
  )
}
