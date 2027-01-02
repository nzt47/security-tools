/**
 * 会话任务页（2027-01-01 任务管理重构 Phase 3）
 * 锁：开关关闭时只显示未启用提示；列表/详情/步骤上屏；取消、恢复、人工裁决调用正确端点。
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

const api = vi.hoisted(() => ({ hubGet: vi.fn(), hubPost: vi.fn() }))
vi.mock('../components/ui', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  hubGet: api.hubGet,
  hubPost: api.hubPost,
}))

import SessionTasksPage from './session-tasks'

afterEach(() => {
  cleanup()
  api.hubGet.mockReset()
  api.hubPost.mockReset()
})

const SUMMARY = {
  ok: true,
  counts: { queued: 0, running: 0, blocked: 1, cancelling: 0, succeeded: 0, partial: 0, failed: 0, cancelled: 0 },
  open_tasks: 1, oldest_running_age_s: 0, stale_running: 0,
  blocked_by_reason: { needs_reconcile: 1 }, failed_or_partial_24h: 0,
  server_time: '2027-01-01T10:00:00+08:00',
}

const TASK = {
  task_id: 't_abc123', session_id: 'sess-1', turn_id: '', parent_task_id: '', root_task_id: 't_abc123',
  goal_id: '', kind: 'inbox', title: '日报', prompt_preview: '今晚总结', status: 'blocked',
  block_reason: 'needs_reconcile', block_detail: '存在不确定步骤', waiting_on: ['step-9'],
  resume_count: 0, unresolved_failures: 1, warnings: 0, result_summary: '', error_code: '', error_message: '',
  trace_id: 'trace-1', created_at: '2027-01-01T09:00:00+08:00', started_at: '2027-01-01T09:00:01+08:00',
  ended_at: '', updated_at: '2027-01-01T09:00:02+08:00', heartbeat_at: '2027-01-01T09:00:02+08:00', stale: false,
}

const STEP = {
  step_id: 'step-9', seq: 9, kind: 'tool', name: 'write_file', status: 'uncertain', attempt: 1,
  input_preview: '{"path":"a.md"}', output_preview: '', error_code: 'timeout', error_message: '工具超时',
  error_class: 'fatal', duration_ms: 1200, started_at: '', ended_at: '', resolved_by: '',
}

const DETAIL = {
  ok: true, task: TASK, steps: [STEP], steps_total: 1,
  blocked: { reason: 'needs_reconcile', detail: '存在不确定步骤', waiting_on: ['step-9'], since: '', ttl_at: '' },
  stale: false, heartbeat_age_s: 2, failed_steps: [STEP],
  links: { trace_id: 'trace-1', goal_id: '', parent_task_id: '' },
}

const EVENTS = { ok: true, events: [
  { global_seq: 7, seq: 3, type: 'step.uncertain', at: '2027-01-01T09:00:02+08:00', actor: 'system', from_status: '', to_status: '', payload: { step_id: 'step-9' } },
] }

function gets() {
  api.hubGet.mockImplementation(async (url: string) => {
    if (url.startsWith('/api/session-tasks/summary')) return SUMMARY
    if (url.includes('/events')) return EVENTS
    if (url.startsWith('/api/session-tasks?')) return { ok: true, tasks: [TASK], total: 1, count: 1 }
    if (url.startsWith('/api/session-tasks/t_abc123')) return DETAIL
    return { ok: false }
  })
}

async function openDetail() {
  render(<SessionTasksPage />)
  // 【2027-01-02】页面标题在 a169704dc 已改为「会话任务台账」（导航叶子同名），断言跟上，别再拿旧名卡 CI。
  expect(await screen.findByRole('heading', { level: 1, name: '会话任务台账' })).toBeTruthy()
  expect(await screen.findByText('日报')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: '详情' }))
  expect(await screen.findByText(/任务详情 · t_abc123/)).toBeTruthy()
}

describe('会话任务页', () => {
  it('开关关闭（404 disabled）：显示未启用提示而不是红错', async () => {
    api.hubGet.mockRejectedValue(Object.assign(new Error('会话任务台账未启用（CP_TASK_LEDGER_ENABLED=0）（HTTP 404）'), { code: 'disabled', status: 404 }))
    render(<SessionTasksPage />)
    expect(await screen.findByText(/任务台账未启用/)).toBeTruthy()
    expect(screen.queryByText('任务列表')).toBeNull()
  })

  it('列表与详情：标题/阻塞原因/步骤上屏，uncertain 步骤出现人工裁决按钮', async () => {
    gets()
    await openDetail()
    expect(screen.getByText('write_file')).toBeTruthy()
    expect(screen.getByRole('button', { name: '标记成功' })).toBeTruthy()
    expect(screen.getByRole('button', { name: '标记失败' })).toBeTruthy()
    expect(await screen.findByText('step.uncertain')).toBeTruthy()
  })

  it('取消任务：POST /<id>/cancel（reason=user_cancel）并提示已提交取消', async () => {
    gets()
    api.hubPost.mockResolvedValue({ ok: true, status: 'cancelled' })
    await openDetail()
    fireEvent.click(screen.getByRole('button', { name: '取消任务' }))
    await waitFor(() => expect(api.hubPost).toHaveBeenCalledWith('/api/session-tasks/t_abc123/cancel', { reason: 'user_cancel' }))
    expect(await screen.findByText(/已提交取消：t_abc123/)).toBeTruthy()
  })

  it('恢复任务：POST /<id>/resume，后端 started=true 时提示后台执行中', async () => {
    gets()
    api.hubPost.mockResolvedValue({ ok: true, status: 'running', started: true })
    await openDetail()
    fireEvent.click(screen.getByRole('button', { name: '恢复任务' }))
    await waitFor(() => expect(api.hubPost).toHaveBeenCalledWith('/api/session-tasks/t_abc123/resume', {}))
    expect(await screen.findByText(/已发起恢复：t_abc123（后台执行中）/)).toBeTruthy()
  })

  it('人工裁决：先弹窗确认，再把 resolution 与备注提交到步骤 reconcile 端点', async () => {
    gets()
    api.hubPost.mockResolvedValue({ ok: true, status: 'failed' })
    await openDetail()
    fireEvent.click(screen.getByRole('button', { name: '标记成功' }))
    expect(await screen.findByText('人工裁决步骤', { selector: 'span' })).toBeTruthy()
    fireEvent.change(screen.getByLabelText('裁决备注（可选）'), { target: { value: '已核对文件' } })
    fireEvent.click(screen.getByRole('button', { name: '确认裁决' }))
    await waitFor(() => expect(api.hubPost).toHaveBeenCalledWith(
      '/api/session-tasks/t_abc123/steps/step-9/reconcile',
      { resolution: 'succeeded', note: '已核对文件' },
    ))
  })
})
