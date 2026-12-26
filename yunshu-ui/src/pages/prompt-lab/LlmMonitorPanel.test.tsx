/**
 * LlmMonitorPanel 需求回归测试 —— 需求③（LLM 通信监控）的行内行为锁定
 * ------------------------------------------------------------------
 * 该组件此前**没有任何单元测试**（既有 promptLab.test.tsx 只覆盖叶子控件），故新增本文件，把需求③
 * 的四项行为钉成回归：
 *
 *   1. 折叠面板：每次通信一行，点击行头展开当次详细收发内容，再点收起；
 *   2. 时间 + token 数量：行头显示时间戳（悬浮给完整日期时间）与本次通信 Token
 *      （▲发送 ▾接收）。【2026-10-13 需求更新】此前只显示 Token、刻意隐藏时间；
 *   3. 会话持久化：后端在服务关闭时落盘的最后一条通信回填后标注「上次会话」，
 *      并在说明文案中给出快照时间（数据源 /api/llm-monitor/stats.persisted）；
 *   4. 统计条：发送/接收 Tokens 汇总可见。
 */
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest'
import { render, screen, waitFor, cleanup, fireEvent, within } from '@testing-library/react'
import LlmMonitorPanel from './LlmMonitorPanel'

const h = vi.hoisted(() => ({
  records: [] as any[],
  stats: {} as any,
}))

vi.mock('../hub/components/ui', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>()
  return {
    ...actual,
    hubGet: vi.fn(async (url: string) => {
      if (url.startsWith('/api/llm-monitor/stats')) return h.stats
      if (url.startsWith('/api/llm-monitor/records')) return { records: h.records, total: h.records.length }
      return {}
    }),
    hubPost: vi.fn(async () => ({ ok: true })),
  }
})

const RECORD = {
  id: 'r1',
  model: 'deepseek-v4-flash',
  provider: 'deepseek',
  source: 'chat',
  duration_ms: 812,
  request_tokens: 1200,
  response_tokens: 340,
  total_tokens: 1540,
  // 记录带着时间戳：用于断言行头**要显示**它（需求 2026-10-13：每条标上时间）
  timestamp: 1789773504,
  timestamp_str: '23:00:00',
  timestamp_full: '2026-09-19 23:00:00',
  system_prompt: 'SYSTEM-PROMPT-MARKER',
  messages: [{ role: 'user', content: 'USER-MSG-MARKER' }],
  response_text: 'RESP-MARKER',
  restored: true,
}

beforeEach(() => {
  h.records = [RECORD]
  h.stats = {
    enabled: true,
    total: 1,
    avg_duration_ms: 812,
    total_request_tokens: 1200,
    total_response_tokens: 340,
    total_tokens: 1540,
    estimated_cost_usd: 0.00042,
    // 2026-12-12：面板改用真实账单口径（币种随模型价目）；USD 模型仍显示 $ 与（USD）
    estimated_cost: 0.00042,
    cost_cents: 0.042,
    cost_currency: 'USD',
    max_records: 500,
    buffer_usage: '1/500',
    persisted: { file: 'llm_monitor_last.json', persisted_at: '2026-09-19 23:05:00' },
  }
})

afterEach(cleanup)

/** 行头按钮（折叠面板的 clickable header） */
const rowHead = () => document.querySelector('.lm-record-head') as HTMLElement

describe('需求③：LLM 通信监控（折叠面板 / Token 替代时间 / 会话持久化）', () => {
  it('行头显示时间与本次通信 Token 数量', async () => {
    render(<LlmMonitorPanel />)
    const head = await waitFor(() => {
      const el = rowHead()
      expect(el).toBeTruthy()
      return el
    })

    // ▲发送 1.2k / ▾接收 340（Token 数量）
    const tokens = head.querySelector('.lm-tokens') as HTMLElement
    expect(tokens).toBeTruthy()
    expect(tokens.getAttribute('title')).toBe('本次通信 Token：发送 1200 / 接收 340')
    expect(head.textContent).toContain('1.2k')
    expect(head.textContent).toContain('340')

    // 需求（2026-10-13）：每条记录标上时间；2026-12-24 QuickNote 126：行头时间直接含日期
    const time = head.querySelector('.lm-time') as HTMLElement
    expect(time).toBeTruthy()
    expect(time.textContent).toBe('2026-09-19 23:00:00')
    expect(time.getAttribute('title')).toBe('2026-09-19 23:00:00')
  })

  it('每条记录显示 Session ID 与提问（QuickNote 126）', async () => {
    h.records = [{
      ...RECORD,
      session_id: 'sess-20261224-0001',
      question: '请只回复「S40OK」',
      timestamp_full: '2026-12-24 18:57:15',
    }]
    render(<LlmMonitorPanel />)
    await waitFor(() => expect(rowHead()).toBeTruthy())
    expect(screen.getByText('Session ID：sess-20261224-0001')).toBeTruthy()
    expect(screen.getByText('提问：请只回复「S40OK」')).toBeTruthy()
    expect((rowHead().querySelector('.lm-time') as HTMLElement).textContent)
      .toBe('2026-12-24 18:57:15')
  })

  it('旧记录没有 question 字段时退回最后一条 user 消息末段（不显示易变上下文块）', async () => {
    h.records = [{
      ...RECORD,
      messages: [{ role: 'user', content: '## 与 DSH 协作（易变上下文块）\n\n请只回复「S40OK」' }],
    }]
    render(<LlmMonitorPanel />)
    await waitFor(() => expect(rowHead()).toBeTruthy())
    expect(screen.getByText('提问：请只回复「S40OK」')).toBeTruthy()
  })

  it('Token 数优先取模型 API usage 真值（QuickNote 127）', async () => {
    h.records = [{
      ...RECORD,
      request_tokens: 1200,
      response_tokens: 0,
      usage_available: true,
      usage_prompt_tokens: 11564,
      usage_completion_tokens: 31,
    }]
    render(<LlmMonitorPanel />)
    await waitFor(() => expect(rowHead()).toBeTruthy())
    const tokens = rowHead().querySelector('.lm-tokens') as HTMLElement
    expect(tokens.getAttribute('title')).toBe('本次通信 Token：发送 11564 / 接收 31（模型 API usage 真值）')
    expect(tokens.textContent).toContain('11.6k')
    expect(tokens.textContent).toContain('31')
    fireEvent.click(rowHead())
    await waitFor(() => expect(screen.getByText(/📤 发送到 LLM（11\.6k tokens · API usage）/)).toBeTruthy())
    expect(screen.getByText(/📥 LLM 返回（31 tokens · API usage）/)).toBeTruthy()
  })

  it('长 system prompt 默认中段省略，可展开全文（QuickNote 125）', async () => {
    const longSys = 'HEAD-' + 'A'.repeat(1300) + '-TAIL'
    h.records = [{ ...RECORD, system_prompt: longSys }]
    render(<LlmMonitorPanel />)
    await waitFor(() => expect(rowHead()).toBeTruthy())
    fireEvent.click(rowHead())
    await waitFor(() => expect(screen.getByText(/中间省略/)).toBeTruthy())
    expect(screen.getByText(/省略仅为显示截断，不改变实际发送内容/)).toBeTruthy()
    const expandBtn = screen.getByRole('button', { name: /展开全文/ })
    // 【2026-12-24 Owner 追问「展开全文在哪」】按钮必须在 system 预览**上面**（原先在 1200 字
    // 预览下面，被挤到折叠面板视口外）。这里用 DOM 顺序钉住，避免以后又挪回底下。
    const sysPre = document.querySelector('.lm-msg.system pre.lm-content') as HTMLElement
    expect(sysPre).toBeTruthy()
    expect(expandBtn.compareDocumentPosition(sysPre) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    fireEvent.click(expandBtn)
    await waitFor(() => expect(screen.queryByText(/中间省略/)).toBeNull())
    // 2026-12-25 Owner QuickNote 1d5c181f：展开后说明文字必须同步改成「已展开完整原文」，
    // 不能仍写「当前省略 931 字符…点下面展开全文」——用户会误以为没展开。
    expect(screen.queryByText(/当前省略/)).toBeNull()
    expect(screen.getByText(/已展开完整原文/)).toBeTruthy()
    expect(screen.getByText(longSys)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /收起 system/ }))
    await waitFor(() => expect(screen.getByText(/中间省略/)).toBeTruthy())
    expect(screen.getByText(/当前省略/)).toBeTruthy()
  })

  it('短 system prompt 显示完整原文且不出展开按钮（避免误以为没展开）', async () => {
    h.records = [{ ...RECORD, system_prompt: 'SHORT-SYSTEM' }]
    render(<LlmMonitorPanel />)
    await waitFor(() => expect(rowHead()).toBeTruthy())
    fireEvent.click(rowHead())
    await waitFor(() => expect(screen.getByText('SHORT-SYSTEM')).toBeTruthy())
    expect(screen.getByText(/未省略/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: /展开全文/ })).toBeNull()
  })

  it('长 messages / reasoning / response 也可展开全文，不再只留给 system（QuickNote #146）', async () => {
    // 复现 Owner 报的 sess_20261225_233913_1fc578f3：user 消息 2346 字符，默认 1000 字截断显示省略 1346 字符，
    // 此前只有 system 有「展开全文」按钮，点 system 的展开后这行省略仍在。
    const longUser = 'HEAD-' + 'B'.repeat(2336) + '-TAIL'
    const longResp = 'RESP-' + 'R'.repeat(6100) + '-END'
    const longReason = 'THINK-' + 'T'.repeat(4100)
    h.records = [{
      ...RECORD,
      messages: [{ role: 'user', content: longUser }],
      response_text: longResp,
      reasoning: longReason,
    }]
    render(<LlmMonitorPanel />)
    await waitFor(() => expect(rowHead()).toBeTruthy())
    fireEvent.click(rowHead())

    const userMsg = await waitFor(() => {
      const el = document.querySelector('.lm-msg.user') as HTMLElement | null
      expect(el).toBeTruthy()
      return el as HTMLElement
    })
    expect(within(userMsg).getByText(/中间省略 1346 字符/)).toBeTruthy()
    fireEvent.click(within(userMsg).getByRole('button', { name: /展开全文/ }))
    await waitFor(() => expect(within(userMsg).queryByText(/中间省略/)).toBeNull())
    expect(within(userMsg).getByText(longUser)).toBeTruthy()
    expect(within(userMsg).getByRole('button', { name: /收起 user/ })).toBeTruthy()

    const respMsg = document.querySelector('.lm-msg.assistant') as HTMLElement
    expect(within(respMsg).getByText(/中间省略/)).toBeTruthy()
    fireEvent.click(within(respMsg).getByRole('button', { name: /展开全文/ }))
    await waitFor(() => expect(within(respMsg).queryByText(/中间省略/)).toBeNull())
    expect(within(respMsg).getByText(longResp)).toBeTruthy()

    const reasonMsg = document.querySelector('.lm-msg.reasoning') as HTMLElement
    expect(within(reasonMsg).getByText(/中间省略/)).toBeTruthy()
    fireEvent.click(within(reasonMsg).getByRole('button', { name: /展开全文/ }))
    await waitFor(() => expect(within(reasonMsg).queryByText(/中间省略/)).toBeNull())
    expect(within(reasonMsg).getByText(longReason)).toBeTruthy()
  })

  it('折叠面板：点击行头展开当次详细收发内容，再点收起', async () => {
    render(<LlmMonitorPanel />)
    await waitFor(() => expect(rowHead()).toBeTruthy())

    // 初始折叠：详情里的内容不在文档中
    expect(rowHead().getAttribute('aria-expanded')).toBe('false')
    expect(screen.queryByText('SYSTEM-PROMPT-MARKER')).toBeNull()
    expect(screen.queryByText('RESP-MARKER')).toBeNull()

    // 展开
    fireEvent.click(rowHead())
    await waitFor(() => expect(rowHead().getAttribute('aria-expanded')).toBe('true'))
    expect(screen.getByText('SYSTEM-PROMPT-MARKER')).toBeTruthy()
    expect(screen.getByText('USER-MSG-MARKER')).toBeTruthy()
    expect(screen.getByText('RESP-MARKER')).toBeTruthy()
    // 详情看板标题带上本次 token 数
    expect(screen.getByText(/📤 发送到 LLM（1\.2k tokens）/)).toBeTruthy()
    expect(screen.getByText(/📥 LLM 返回（340 tokens）/)).toBeTruthy()

    // 收起
    fireEvent.click(rowHead())
    await waitFor(() => expect(screen.queryByText('RESP-MARKER')).toBeNull())
  })

  it('会话持久化：回填的最后一条通信标注「上次会话」并给出快照时间', async () => {
    render(<LlmMonitorPanel />)
    await waitFor(() => expect(rowHead()).toBeTruthy())

    // 行内「上次会话」标记（restored 记录）
    expect(screen.getByText('上次会话')).toBeTruthy()
    // 工具条汇总提示
    expect(screen.getByText(/含 1 条上次会话遗留记录/)).toBeTruthy()
    // 说明文案：服务关闭时会自动保存会话最后一条通信（含快照时间）
    expect(screen.getByText(/会话最后一条通信/)).toBeTruthy()
    expect(screen.getByText(/2026-09-19 23:05:00/)).toBeTruthy()
  })

  it('统计条汇总发送/接收 Tokens', async () => {
    render(<LlmMonitorPanel />)
    expect(await screen.findByText('发送 Tokens')).toBeTruthy()
    expect(screen.getByText('接收 Tokens')).toBeTruthy()
    expect(screen.getByText('总调用')).toBeTruthy()
  })

  it('估算费用标币种（USD）：0.62 曾被当成 0.62 元读', async () => {
    render(<LlmMonitorPanel />)
    expect(await screen.findByText('估算费用（USD）')).toBeTruthy()
    expect(screen.getAllByText(/0\.00042/).length).toBeGreaterThan(0)
  })

  it('估算费用按真实币种显示：DeepSeek 走人民币官方价目时是 ¥ + （CNY）', async () => {
    h.stats = { ...h.stats, cost_currency: 'CNY', estimated_cost: 0.001592, cost_cents: 0.1592 }
    render(<LlmMonitorPanel />)
    expect(await screen.findByText('估算费用（CNY）')).toBeTruthy()
    expect(screen.getAllByText(/¥0\.001592/).length).toBeGreaterThan(0)
  })
})

describe('深链定位：按会话过滤并高亮最近一条（2026-12-02）', () => {
  const rowEl = (id: string) => document.querySelector(`[data-lm-record="${id}"]`) as HTMLElement | null

  it('带 focusSession ⇒ 请求带 session_id，展开并高亮该会话最近一条', async () => {
    h.records = [
      { ...RECORD, id: 'other-newest', session_id: 'other', timestamp_str: '23:10:00' },
      { ...RECORD, id: 'mine-newest', session_id: 'sess-1', timestamp_str: '23:05:00' },
      { ...RECORD, id: 'mine-older', session_id: 'sess-1', timestamp_str: '23:00:00' },
    ]
    render(<LlmMonitorPanel focusSession="sess-1" />)

    // 过滤横幅（说清"按哪个会话、几条、已定位"）
    const banner = await screen.findByTestId('lm-session-filter')
    expect(banner.textContent).toContain('sess-1')
    await waitFor(() => expect(banner.textContent).toContain('已定位到最近一次调用'))

    // 读面按会话取数（不是前端从全部会话里硬筛）
    const { hubGet } = await import('../hub/components/ui')
    expect(vi.mocked(hubGet)).toHaveBeenCalledWith(expect.stringContaining('session_id=sess-1'))

    // 目标行：高亮 + 自动展开（最近一条 = mine-newest，不是 other-newest）
    const row = await waitFor(() => {
      const el = rowEl('mine-newest')
      expect(el).toBeTruthy()
      expect(el?.className).toContain('focus')
      expect(el?.querySelector('.lm-record-head')?.getAttribute('aria-expanded')).toBe('true')
      return el as HTMLElement
    })
    expect(row.className).toContain('focus')
    expect(rowEl('other-newest')?.className).not.toContain('focus')
    expect(rowEl('mine-older')?.querySelector('.lm-record-head')?.getAttribute('aria-expanded')).toBe('false')

    // 清掉过滤回到全部会话
    fireEvent.click(screen.getByRole('button', { name: '查看全部会话' }))
    await waitFor(() => expect(screen.queryByTestId('lm-session-filter')).toBeNull())
  })

  it('该会话没有记录时如实说（不冒充"暂无记录"）', async () => {
    h.records = []
    render(<LlmMonitorPanel focusSession="sess-empty" />)
    expect(await screen.findByText(/该会话（sess-empty）还没有 LLM 调用记录/)).toBeTruthy()
    const banner = screen.getByTestId('lm-session-filter')
    expect(banner.textContent).toContain('sess-empty')
  })
})
