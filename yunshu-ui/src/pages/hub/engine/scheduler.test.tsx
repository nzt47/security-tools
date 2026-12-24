/**
 * 引擎 · 定时任务 —— 「零 token」三态徽章（2026-10-29）
 * ------------------------------------------------------------------
 * 用户要求：**不允许有「未标注」**。口径：
 *   零 token（绿）      调用链不含 LLM
 *   零 token（条件，琥珀）是否零 token 取决于运行时开关（如 dry_run），当前配置下为零
 *   含 LLM（灰）        调用链含 LLM
 *   未声明（灰）        后端没声明 —— 后端已全部补齐，这里锁"未声明"只在缺声明时出现
 * 判据说明走 title 悬浮，不塞进表格正文（列宽固定）。
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'

const mocks = vi.hoisted(() => ({
  getEnvelope: vi.fn(),
  hubGet: vi.fn(),
  hubPost: vi.fn(),
  hubDelete: vi.fn(),
}))

vi.mock('@/api/envelope', () => ({ getEnvelope: mocks.getEnvelope }))
vi.mock('../components/ui', async (importOriginal) => {
  const orig = await importOriginal<typeof import('../components/ui')>()
  return { ...orig, hubGet: mocks.hubGet, hubPost: mocks.hubPost, hubDelete: mocks.hubDelete }
})

const { default: EngineScheduler } = await import('./scheduler')

const TASKS = [
  { name: '维护·健康快照', task_id: 't1', type: 'python_func', enabled: true, schedule_text: '每日 17:00', kind: 'cron', zero_token: true, zero_token_note: '只读巡检', zero_token_conditional: false, owner: 'agent/maintenance/zero_token_jobs.py', description: '采集健康端点五层分数与六域拓扑节点状态计数，留一行结果' },
  { name: '周期进化', task_id: 't2', type: 'python_func', enabled: true, schedule_text: '每 604800 秒', kind: 'interval', zero_token: true, zero_token_note: 'dry_run=true 时只筛候选（只读），不生成变异体', zero_token_conditional: true, owner: 'agent/skills_mgmt/evolution_scheduler.py' },
  { name: '生成周报', task_id: 't3', type: 'python_func', enabled: true, schedule_text: '每日 09:00', kind: 'cron', zero_token: false, zero_token_note: '含 LLM 汇总', zero_token_conditional: false, owner: 'x' },
  { name: '未声明任务', task_id: 't4', type: 'python_func', enabled: false, schedule_text: '每 60 秒', kind: 'interval', zero_token: null, owner: '' },
]

describe('引擎 · 定时任务「零 token」三态', () => {
  it('表头可排序：状态升序把已暂停排在前面，aria-sort 同步', async () => {
    mocks.getEnvelope.mockImplementation(async (url: string) => {
      if (String(url).includes('scheduler/overview')) return { tasks: TASKS }
      return { tasks: [], total: 0 }
    })
    render(<EngineScheduler />)
    await screen.findByText('维护·健康快照')
    // 页面上有两张带「状态」列的表 ⇒ 按包含目标任务的那张表作用域点击/断言
    const table = screen.getByText('维护·健康快照').closest('table') as HTMLElement
    fireEvent.click(within(table).getByRole('button', { name: /状态/ }))
    expect(table.querySelector('th[aria-sort="ascending"]')).not.toBeNull()
    expect(within(table).getAllByRole('row')[1].textContent).toContain('未声明任务')
  })

  afterEach(cleanup)

  it('四种状态都有明确落点，且不再出现「未标注」字样', async () => {
    mocks.getEnvelope.mockImplementation(async (url: string) => {
      if (String(url).includes('scheduler/overview')) return { tasks: TASKS }
      return { tasks: [], total: 0 }
    })
    render(<EngineScheduler />)

    await waitFor(() => expect(screen.getByText('维护·健康快照')).toBeInTheDocument())
    // 按行断言：列头本身就叫「零 token」，全局查询会撞上表头
    const rowOf = (name: string) => screen.getByText(name).closest('tr') as HTMLElement
    expect(within(rowOf('维护·健康快照')).getByText('零 token')).toBeInTheDocument()
    expect(within(rowOf('周期进化')).getByText('零 token（条件）')).toBeInTheDocument()
    expect(within(rowOf('生成周报')).getByText('含 LLM')).toBeInTheDocument()
    expect(within(rowOf('未声明任务')).getByText('未声明')).toBeInTheDocument()
    expect(screen.queryByText('未标注')).toBeNull()

    // 条件性的判据说明挂在 title 上（悬浮可见），不是凭空一个「零 token」
    const badge = within(rowOf('周期进化')).getByText('零 token（条件）').closest('span[title]')
    expect(badge?.getAttribute('title')).toContain('dry_run')

    // 2026-11-13：每行有「说明」列，讲清这条任务做什么；没写说明的显示「—」而不是空
    expect(within(rowOf('维护·健康快照')).getByTestId('task-desc-维护·健康快照').textContent)
      .toContain('健康端点')
    expect(within(rowOf('未声明任务')).getByText('—')).toBeInTheDocument()
  })

  it('计划任务：可新建（每天定时 → cron 载荷）', async () => {
    mocks.hubPost.mockReset()
    mocks.hubPost.mockResolvedValue({ ok: true, task: { id: 'p-new' } })
    mocks.getEnvelope.mockImplementation(async (url: string) => {
      if (String(url).includes('scheduler/overview')) return { tasks: [] }
      return { tasks: [], total: 0 }
    })
    render(<EngineScheduler />)
    await screen.findByText('调度器里还没有任务')
    fireEvent.click(screen.getByRole('button', { name: /新建计划任务/ }))
    fireEvent.change(screen.getByLabelText('计划任务名称'), { target: { value: '周报巡检' } })
    fireEvent.change(screen.getByLabelText('计划任务提示词'), { target: { value: '汇总本周异常' } })
    // 默认「每天定时」09:00：载荷应是 cron，而不是 interval_sec
    fireEvent.click(screen.getByRole('button', { name: '创建' }))
    await waitFor(() => expect(mocks.hubPost).toHaveBeenCalled())
    const createCall = mocks.hubPost.mock.calls.find((c) => String(c[0]).includes('/api/scheduler/create'))
    expect(createCall).toBeTruthy()
    expect(createCall![0]).toBe('/api/scheduler/create')
    expect(createCall![1]).toMatchObject({
      type: 'agent_prompt', name: '周报巡检', prompt: '汇总本周异常',
      cron: { hour: 9, minute: 0 },
    })
    expect((createCall![1] as Record<string, unknown>).interval_sec).toBeUndefined()
  })

  it('计划任务：投递目标 this_session 时载荷带 target_session_id（B3，2026-12-25）', async () => {
    mocks.hubPost.mockReset()
    mocks.hubPost.mockResolvedValue({ ok: true, task: { id: 'p-sess' } })
    mocks.getEnvelope.mockImplementation(async (url: string) => {
      if (String(url).includes('scheduler/overview')) return { tasks: [] }
      return { tasks: [], total: 0 }
    })
    render(<EngineScheduler />)
    await screen.findByText('调度器里还没有任务')
    fireEvent.click(screen.getByRole('button', { name: /新建计划任务/ }))
    fireEvent.change(screen.getByLabelText('计划任务名称'), { target: { value: '当前会话巡检' } })
    fireEvent.change(screen.getByLabelText('计划任务提示词'), { target: { value: '继续检查' } })
    fireEvent.change(screen.getByRole('combobox', { name: '计划任务投递目标' }), { target: { value: 'this_session' } })
    fireEvent.change(screen.getByLabelText('计划任务目标会话 ID'), { target: { value: 'sess-abc' } })
    fireEvent.click(screen.getByRole('button', { name: '创建' }))
    await waitFor(() => expect(mocks.hubPost).toHaveBeenCalled())
    const call = mocks.hubPost.mock.calls.find((c) => String(c[0]).includes('/api/scheduler/create'))
    expect(call).toBeTruthy()
    expect(call![1]).toMatchObject({ target: 'this_session', target_session_id: 'sess-abc' })
  })

  it('计划任务：行内编辑取详情预填完整 prompt，保存走 /api/scheduler/update', async () => {
    mocks.hubPost.mockReset()
    const AP = {
      name: '每日巡检', task_id: 'p1', type: 'agent_prompt', enabled: true,
      schedule_text: '每天 09:00', kind: 'cron' as const, hour: 9, minute: 0,
      day_of_week: null, mode: 'auto', prompt_preview: '检查健康', session_id: '',
      zero_token: false, zero_token_note: '含 LLM', zero_token_conditional: false,
      owner: 'agent_prompt', description: '计划任务指令投递：到点新建会话并执行：检查健康',
    }
    mocks.getEnvelope.mockImplementation(async (url: string) => {
      if (String(url).includes('/api/scheduler/agent-prompt/p1')) {
        return {
          task: {
            id: 'p1', version: 3, name: '每日巡检', prompt: '检查健康（完整提示词）', mode: 'auto',
            cron: { hour: 9, minute: 0, day_of_week: null }, timeout_sec: 900,
            permission_mode: '', enabled: true,
          },
        }
      }
      if (String(url).includes('scheduler/overview')) return { tasks: [AP] }
      return { tasks: [], total: 0 }
    })
    mocks.hubPost.mockResolvedValue({ ok: true, task: { id: 'p1' } })
    render(<EngineScheduler />)
    await screen.findByText('每日巡检')
    const row = screen.getByText('每日巡检').closest('tr') as HTMLElement
    fireEvent.click(within(row).getByRole('button', { name: /编辑/ }))
    const ta = await screen.findByLabelText('计划任务提示词') as HTMLTextAreaElement
    expect(ta.value).toBe('检查健康（完整提示词）')
    fireEvent.change(ta, { target: { value: '新的巡检指令' } })
    fireEvent.click(screen.getByRole('button', { name: '保存' }))
    await waitFor(() => expect(mocks.hubPost).toHaveBeenCalled())
    const updateCall = mocks.hubPost.mock.calls.find((c) => String(c[0]).includes('/api/scheduler/update'))
    expect(updateCall).toBeTruthy()
    expect(updateCall![0]).toBe('/api/scheduler/update')
    expect(updateCall![1]).toMatchObject({
      id: 'p1', expected_version: 3, name: '每日巡检', prompt: '新的巡检指令',
      cron: { hour: 9, minute: 0 },
    })
  })

  it('计划任务：行内「记录」按 task_id 拉投递记录并展示', async () => {
    mocks.hubGet.mockReset()
    mocks.hubGet.mockResolvedValue({
      history: [
        { task_id: 'p1', type: 'agent_prompt', status: 'success', start_time: '2026-12-24T02:00:00', end_time: '2026-12-24T02:00:05', duration_ms: 5000, session_id: 'sess-1', output: '收到' },
        { task_id: 'p1', type: 'agent_prompt', status: 'failed', start_time: '2026-12-23T02:00:00', duration_ms: 100, error: 'boom' },
      ],
    })
    const AP = {
      name: '每日巡检', task_id: 'p1', type: 'agent_prompt', enabled: true,
      schedule_text: '每天 09:00', kind: 'cron' as const, hour: 9, minute: 0,
      day_of_week: null, mode: 'auto', prompt_preview: '检查健康', session_id: '',
      zero_token: false, zero_token_note: '含 LLM', zero_token_conditional: false,
      owner: 'agent_prompt', description: '计划任务指令投递：到点新建会话并执行：检查健康',
    }
    mocks.getEnvelope.mockImplementation(async (url: string) => {
      if (String(url).includes('scheduler/overview')) return { tasks: [AP] }
      return { tasks: [], total: 0 }
    })
    render(<EngineScheduler />)
    await screen.findByText('每日巡检')
    const row = screen.getByText('每日巡检').closest('tr') as HTMLElement
    fireEvent.click(within(row).getByRole('button', { name: /记录/ }))
    await screen.findByText('投递记录 · 每日巡检')
    await waitFor(() => expect(mocks.hubGet).toHaveBeenCalled())
    const call = mocks.hubGet.mock.calls.find((c) => String(c[0]).includes('/api/scheduler/history'))
    expect(call).toBeTruthy()
    expect(String(call![0])).toContain('type=agent_prompt')
    expect(String(call![0])).toContain('task_id=p1')
    expect(await screen.findByText('会话 sess-1')).toBeInTheDocument()
    expect(screen.getByText('收到')).toBeInTheDocument()
    expect(screen.getByText('boom')).toBeInTheDocument()
  })

  it('计划任务：可新建 RRULE + 时区（载荷带 rrule/timezone）', async () => {
    mocks.hubPost.mockReset()
    mocks.hubPost.mockResolvedValue({ ok: true, task: { id: 'p-rrule' } })
    mocks.getEnvelope.mockImplementation(async (url: string) => {
      if (String(url).includes('scheduler/overview')) return { tasks: [] }
      return { tasks: [], total: 0 }
    })
    render(<EngineScheduler />)
    await screen.findByText('调度器里还没有任务')
    fireEvent.click(screen.getByRole('button', { name: /新建计划任务/ }))
    fireEvent.change(screen.getByLabelText('计划任务名称'), { target: { value: 'RRULE巡检' } })
    fireEvent.change(screen.getByLabelText('计划任务提示词'), { target: { value: 'p' } })
    fireEvent.change(screen.getByLabelText('计划任务调度方式'), { target: { value: 'rrule' } })
    fireEvent.change(screen.getByLabelText('计划任务 RRULE'), {
      target: { value: 'FREQ=WEEKLY;BYDAY=MO;BYHOUR=8;BYMINUTE=0' },
    })
    fireEvent.change(screen.getByLabelText('计划任务时区'), { target: { value: 'Asia/Shanghai' } })
    fireEvent.click(screen.getByRole('button', { name: /^创建$/ }))
    await waitFor(() => expect(mocks.hubPost).toHaveBeenCalled())
    const call = mocks.hubPost.mock.calls.find((c) => String(c[0]).includes('/api/scheduler/create'))
    expect(call).toBeTruthy()
    expect(call![0]).toBe('/api/scheduler/create')
    expect(call![1]).toMatchObject({
      type: 'agent_prompt', name: 'RRULE巡检', prompt: 'p',
      rrule: 'FREQ=WEEKLY;BYDAY=MO;BYHOUR=8;BYMINUTE=0', timezone: 'Asia/Shanghai',
    })
    expect((call![1] as Record<string, unknown>).cron).toBeUndefined()
  })
})
