/** 工作流技能列表 —— 说明/步骤/类型/执行统计 + 「查看」详情弹窗 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'

const env = vi.hoisted(() => ({ getEnvelope: vi.fn() }))
vi.mock('@/api/envelope', () => ({ getEnvelope: env.getEnvelope }))
const uiPost = vi.hoisted(() => vi.fn())
vi.mock('../components/ui', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  hubPost: uiPost,
}))

import { MemoryWorkflowTable, workflowChain, workflowSummary } from './workflow'
// 三张表共用的按钮常量：用例断言页面真的用了这一份（不各写一套）

const WF = {
  id: 'weekly-report',
  name: '周报生成',
  description: '每周汇总 git 提交并生成 markdown 周报',
  workflow_type: 'toolchain',
  status: 'active',
  enabled: true,
  confidence: 0.82,
  success_count: 6,
  failure_count: 1,
  observed_count: 3,
  trigger_patterns: ['周报', '汇总提交'],
  source_user_input: '帮我生成本周周报',
  steps: [
    { step_id: 'step_1', tool_name: 'search_files', params_template: { query: '*.py' }, need_llm: false, condition: null },
    { step_id: 'step_2', tool_name: 'write_file', params_template: { path: 'report.md' }, need_llm: false, condition: null },
  ],
}

afterEach(() => { cleanup(); env.getEnvelope.mockReset() })

describe('MemoryWorkflowTable（工作流技能）', () => {
  it('列表展示说明、步骤链、类型与执行统计（不再只有名称/匹配数）', async () => {
    env.getEnvelope.mockResolvedValue({ ok: true, total: 1, items: [WF] })
    render(<MemoryWorkflowTable />)
    expect(await screen.findByText('周报生成')).toBeTruthy()
    expect(screen.getByText('每周汇总 git 提交并生成 markdown 周报')).toBeTruthy()
    expect(screen.getByText('2 步')).toBeTruthy()
    expect(screen.getByText('search_files → write_file')).toBeTruthy()
    expect(screen.getByText('免 LLM 工具链')).toBeTruthy()
    expect(screen.getByText(/成功 6 · 失败 1/)).toBeTruthy()
    expect(env.getEnvelope).toHaveBeenCalledWith('/api/workflow-learning/workflows')
  })

  it('点「查看」打开详情：说明、类型、触发词、步骤工具与参数都可读', async () => {
    env.getEnvelope.mockResolvedValue({ ok: true, total: 1, items: [WF] })
    render(<MemoryWorkflowTable />)
    await screen.findByText('周报生成')
    fireEvent.click(screen.getByRole('button', { name: /查看/ }))
    const dialog = await screen.findByRole('dialog')
    const q = within(dialog)
    expect(q.getByText('step_1')).toBeTruthy()
    expect(q.getByText('step_2')).toBeTruthy()
    expect(q.getByText('search_files')).toBeTruthy()
    expect(q.getByText('write_file')).toBeTruthy()
    expect(q.getByText(/触发模式/)).toBeTruthy()
    expect(q.getByText('周报')).toBeTruthy()
    expect(q.getByText(/"path":"report.md"/)).toBeTruthy()
    // 关闭后弹窗消失
    fireEvent.click(q.getByRole('button', { name: '关闭' }))
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('同名工作流标「同名重复」（不自动合并，交给人工删）', async () => {
    env.getEnvelope.mockResolvedValue({
      ok: true,
      total: 2,
      items: [WF, { ...WF, id: 'weekly-report-2', success_count: 1 }],
    })
    render(<MemoryWorkflowTable />)
    await screen.findAllByText('周报生成')
    expect(screen.getAllByText('同名重复')).toHaveLength(2)
  })

  it('没有 description 时用来源任务兜底，不留空列', async () => {
    env.getEnvelope.mockResolvedValue({ ok: true, total: 1, items: [{ ...WF, description: '' }] })
    render(<MemoryWorkflowTable />)
    expect(await screen.findByText('帮我生成本周周报')).toBeTruthy()
  })

  it('workflowSummary/workflowChain 纯函数兜底规则', () => {
    expect(workflowSummary({ id: 'a' } as never)).toBe('（无说明）')
    expect(workflowSummary({ id: 'a', source_user_input: '原始任务' } as never)).toBe('原始任务')
    expect(workflowChain([{ step_id: 's1', tool_name: 't1' }, { step_id: 's2', need_llm: true }])).toBe('t1 → LLM')
    expect(workflowChain([])).toBe('—')
  })
it('说明列最多 3 行自动换行（不再是 truncate 的单行截断）', async () => {
    const long = '这是一段很长的工作流说明，'.repeat(12)
    env.getEnvelope.mockResolvedValue({ ok: true, total: 1, items: [{ ...WF, description: long }] })
    render(<MemoryWorkflowTable />)
    const cell = await screen.findByTitle(long)
    // 与技能中心说明列同一口径：line-clamp-3 + wrap-break-word；绝不能是 truncate
    expect(cell.className).toContain('line-clamp-3')
    expect(cell.className).toContain('wrap-break-word')
    expect(cell.className).not.toContain('truncate')
    // 文本仍在 DOM 里（CSS 截断只影响视觉），悬浮/详情能拿到全文
    expect(cell.textContent).toBe(long)
  })
})

describe('工作流表 · 列宽可拖 + 按钮与技能中心同口径（2026-11-08）', () => {
  it('表头 7 列都有拖动手柄，表是 table-fixed + colgroup（与技能中心同一实现）', async () => {
    env.getEnvelope.mockResolvedValue({ ok: true, total: 1, items: [WF] })
    const { container } = render(<MemoryWorkflowTable />)
    await screen.findByText('周报生成')

    expect(screen.getAllByRole('separator', { name: '拖动调整列宽' })).toHaveLength(7)
    const table = container.querySelector('table')!
    expect(table.className).toContain('table-fixed')
    const cols = table.querySelectorAll('colgroup > col')
    expect(cols.length).toBe(7)
    // 默认宽度来自模块常量（WORKFLOW_COL_WIDTHS.name = 240）
    expect((cols[0] as HTMLElement).style.width).toBe('240px')
  })

  // 【2026-11-17】行内按钮迁到 ui/Button：类字符串由原语接管，断言改成"变体特征类"而不是整串相等
  //   （查看=default / 执行=primary / 删除=danger-outline / 导出=accent，语义与旧常量一一对应）。
  it('行内按钮走 ui/Button 的语义变体：查看中性 / 执行主动作 / 删除破坏性 / 导出信息', async () => {
    env.getEnvelope.mockResolvedValue({ ok: true, total: 1, items: [WF] })
    render(<MemoryWorkflowTable />)
    await screen.findByText('周报生成')

    expect(screen.getByRole('button', { name: /查看/ }).className).toContain('border-border')
    expect(screen.getByRole('button', { name: /执行/ }).className).toContain('bg-primary')
    expect(screen.getByRole('button', { name: /删除/ }).className).toContain('text-danger')
    expect(screen.getByRole('button', { name: /导出为 LLM 参考/ }).className).toContain('text-primary')
    // 形状仍然统一（原语的一档尺寸：24px 高 + 10px 字），这才是那条用例原本要守的东西
    for (const name of [/查看/, /执行/, /删除/, /导出为 LLM 参考/]) {
      const cls = screen.getByRole('button', { name }).className
      expect(cls).toContain('h-6')
      expect(cls).toContain('text-micro')
    }
    // 【2026-11-16 Owner 口径】启停不再是文字按钮：状态由 role=switch 表示（开关本身就是状态列）
    expect(screen.getByRole('switch').getAttribute('aria-checked')).toBe('true')
    expect(screen.queryByRole('button', { name: /^(启用|停用)$/ })).toBeNull()
  })
})

describe('工作流 · 刷新不卸载表格（2026-11-30 点开关跳回顶部）', () => {
  afterEach(() => { cleanup(); env.getEnvelope.mockReset(); uiPost.mockReset() })

  it('点开关后刷新中：表格节点不重建，只挂小徽条', async () => {
    let release: (v: unknown) => void = () => {}
    const pending = new Promise((resolve) => { release = resolve })
    env.getEnvelope.mockResolvedValueOnce({ ok: true, total: 1, items: [WF] })
      .mockImplementationOnce(async () => { await pending; return { ok: true, total: 1, items: [WF] } })
    uiPost.mockResolvedValue({ ok: true })

    render(<MemoryWorkflowTable />)
    const row = await screen.findByText('周报生成')
    fireEvent.click(screen.getByRole('switch', { name: /停用工作流 周报生成/ }))

    await waitFor(() => expect(screen.getByTestId('refresh-hint')).toBeInTheDocument())
    expect(screen.getByText('周报生成')).toBe(row)          // 同一节点 ⇒ 没被卸载
    expect(screen.queryByText('加载中…')).toBeNull()

    release({ ok: true, total: 1, items: [WF] })
    await waitFor(() => expect(screen.queryByTestId('refresh-hint')).toBeNull())
    expect(screen.getByText('周报生成')).toBe(row)
  })
})
