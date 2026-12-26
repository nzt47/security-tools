/**
 * ContextManagerBar · 会话级读数回归测试
 * ------------------------------------------------------------------
 * 2026-10-13 首版：轮数 / 调用频数 / tok·s⁻¹ / 缓存命中。
 * 2026-10-14 改为 **DeepSeek Harness 同构的三组读数**：
 *   会话统计（模型用时 / 工具调用用时 / 首 token 平均 / 输出速度）、
 *   Token 用量（缓存命中 / 未缓存输入 / 缓存读取 / 输出）、
 *   上下文已用（系统提示词 / 工具定义 / 对话消息）；
 * 并把「压缩次数」从**全局累计**改为**当前窗口**（compress_rounds_window）。
 * 数据源：/api/context/status（session_stats / context_breakdown / compress_rounds_window）
 *        + /api/llm-monitor/stats。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { existsSync } from 'node:fs'
import { resolve } from 'node:path'
import { CONTEXT_DESIGN_DOCS } from './contextDesignDocs'

const envMock = vi.hoisted(() => vi.fn())
const postMock = vi.hoisted(() => vi.fn(async (): Promise<Record<string, unknown>> => ({ ok: true })))
vi.mock('@/api/envelope', () => ({
  getEnvelope: envMock,
  postEnvelope: postMock,
}))

const hubGetMock = vi.hoisted(() => vi.fn())
vi.mock('../../../pages/hub/components/ui', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>()
  return { ...actual, hubGet: hubGetMock }
})

import { ContextManagerBar } from './ContextManagerBar'
import { CONTEXT_SUMMARY_VERSIONS_RESTORE } from '@/api/endpoints'
import { useLayoutStore } from '../../../stores/useLayoutStore'
import { useDockStore } from '../../../stores/useDockStore'

beforeEach(() => {
  // 展开状态持久化在 LocalStorage（见组件 STORAGE_KEY）⇒ 用例间必须隔离，
  // 否则第 2 个用例会带着"已展开"启动，expand() 反而把它折叠回去。
  localStorage.clear()
  // 当前选中会话也是全局 store：不重置会把上一个用例的会话漏给下一个
  useLayoutStore.setState({ activeSessionId: null } as never)
  useDockStore.setState({ docPath: null, docRequestId: 0 })
  envMock.mockResolvedValue({
    // 【2026-11-09】current_tokens 的语义改成「最近 200 条正文」（与压缩触发同源），
    // 会话累计单列 session_total_tokens。
    current_tokens: 800,
    session_total_tokens: 12000,
    percentage_note: '分子 = 本会话最近 200 条正文 token（与压缩触发同一口径；工具结果不计入）；会话累计见 session_total_tokens。',
    percentage_window_messages: 200,
    percentage_semantics: 'compress_trigger_window',
    token_limit: 131072,
    percentage: 9.2,
    per_message_send_limit: 131072,
    per_message_recv_limit: 393216,
    compress_threshold: 0.8,
    compress_rounds: 7,
    compress_rounds_window: 2,
    session_stats: {
      turns: 3,
      model_ms: 12345,
      tool_ms: 4567,
      ttft_ms: 820,
      ttft_samples: 3,
    },
    context_breakdown: {
      window_tokens: 131072,
      system_tokens: 1234,
      tools_tokens: 6700,
      history_tokens: 12000,
      // 【2026-11-29】「本轮装配」摘要的四个事实（装配点实测，面板只查表）
      tool_count: 26,
      dropped_messages: 3,
      skill_layer_mode: 'l1',
      skill_layer_canary: 5,
    },
    // 【2026-11-26 · E0-2④】实测口径：最近一轮真实装配量 + 最近一次触发的判据
    // 【2026-11-29】最近压缩：一条成功（手动）+ 一条失败（空摘要），失败必须显示原因
    compactions_recent: [
      { ts: Math.floor(Date.now() / 1000) - 120, ok: true, reason: 'ok',
        version_before: 101, version_after: 102, messages: 120, scope: 'session',
        used_prefix: true, trigger: 'manual' },
      { ts: Math.floor(Date.now() / 1000) - 7200, ok: false, reason: 'empty_summary',
        version_before: 100, version_after: null, messages: 80, scope: 'session',
        used_prefix: false, trigger: 'auto' },
    ],
    metered: {
      prompt_tokens: 22234,
      window_tokens: 131072,
      limit_tokens: 131072,
      percentage: 17.0,
      source: 'chat',
      sampled_at: '2026-11-26T23:00:00+0800',
      samples: 2,
      watermark_tokens: 0,
      compactions: 0,
    },
    metered_percentage: 17.0,
    compression_trigger: {
      source: 'token_meter',
      prompt_tokens: 22234,
      limit_tokens: 131072,
      percentage: 17.0,
      watermark_tokens: 0,
    },
    // 【2026-12-15 会话任务管理重构】窗口策略 / shadow 判定 / 压缩事件落盘汇总
    context_policy: {
      valid: true, window: 131072, mode: 'shadow',
      output_reserve: 16384, compress_budget: 19661, safety: 8192,
      l1: 86835, l2: 96496, l3: 114688, hard: 130048,
      turn_trigger: 30, toolcall_trigger: 60,
    },
    context_policy_shadow: {
      total: 5, would_trigger: 2, sessions: 3,
      by_action: { none: 3, l1_light: 2 },
      by_reason: { 'usage>=l1': 2 },
      by_day: { '2026-12-15': 5 },
      first_at: '2026-12-15T00:00:00+0800', last_at: '2026-12-15T01:00:00+0800',
    },
    compaction_metrics: {
      total: 4, ok: 2, failed: 2,
      failed_by_reason: { empty_summary: 1, merge_empty: 1 },
      token_savings: {
        samples: 2, avg_saved_ratio: -3.88,
        before_tokens_sum: 548, summary_tokens_sum: 2676, saved_tokens_sum: 0,
      },
      last_at: '2026-12-15T00:00:00+0800',
    },
    steps_total: 45,
    status_level: 'ok',
    send_tokens: 5000,
    recv_tokens: 7000,
    messages_count: 20,
    turns: 10,
    // 【2026-11-10】未分会话历史池：冻结口径（不参与压缩/摘要/最近消息）
    legacy_pool: {
      available: true,
      policy: 'frozen',
      legacy_messages: 305,
      legacy_chars: 436675,
      messages_total: 415,
      note: '未分会话历史池：会话分家前写入、没有 session_id 的消息。已冻结——不参与任何会话的压缩触发、摘要与最近消息窗口，也不再写入。',
    },
  })
  hubGetMock.mockResolvedValue({
    total: 7,
    total_tokens: 34800,
    total_response_tokens: 9000,
    tok_per_s: 42.5,
    cache_hit_tokens: 3000,
    cache_miss_tokens: 1000,
    cache_reported_calls: 5,
    cache_hit_ratio: 0.75,
  })
})

afterEach(() => {
  cleanup()
  envMock.mockReset()
  hubGetMock.mockReset()
})

const expand = () => {
  const toggle = document.querySelector('button[aria-label="点击展开/折叠上下文监视器"]')
  expect(toggle).toBeTruthy()
  fireEvent.click(toggle as HTMLElement)
}

describe('ContextManagerBar · DSH 三组读数', () => {
  it('展开后显示 会话统计 / Token 用量 / 上下文已用 三组', async () => {
    render(<ContextManagerBar />)
    expand()

    await screen.findByText('会话统计')
    // 条上也有一处「缓存命中 75%」⇒ 这里是卡片标签，用 getAllByText（两处都算合法）
    await waitFor(() => expect(screen.getAllByText('缓存命中').length).toBeGreaterThan(0))

    expect(screen.getByText('Token 用量')).toBeTruthy()
    expect(screen.getByText('上下文已用')).toBeTruthy()

    // 会话统计：模型用时 12.3s / 工具 4.6s / TTFT 820ms / TPS 42.5
    expect(screen.getByText('模型用时')).toBeTruthy()
    expect(screen.getByText('12.3 s')).toBeTruthy()
    expect(screen.getByText('工具调用用时')).toBeTruthy()
    expect(screen.getByText('4.6 s')).toBeTruthy()
    expect(screen.getByText('首 token 平均（TTFT）')).toBeTruthy()
    expect(screen.getByText('820 ms')).toBeTruthy()
    expect(screen.getByText('输出速度（TPS）')).toBeTruthy()
    // 条上也有「42.5 tok/s」⇒ 卡片这里同样用 getAllByText
    expect(screen.getAllByText('42.5 tok/s').length).toBeGreaterThan(0)

    // Token 用量：命中 75% / 未缓存 1000 / 缓存读取 3000 / 输出 9000
    // 条上「缓存命中 75%」与卡片里的 75% 各一处
    expect(screen.getAllByText('75%').length).toBeGreaterThan(0)
    expect(screen.getByText('未缓存输入')).toBeTruthy()
    expect(screen.getByText('1,000')).toBeTruthy()
    expect(screen.getByText('缓存读取')).toBeTruthy()
    expect(screen.getByText('3,000')).toBeTruthy()
    expect(screen.getByText('输出')).toBeTruthy()
    expect(screen.getByText('9,000')).toBeTruthy()

    // 上下文已用：系统提示词 / 工具定义 / 对话消息（2026-12-12 起装配明细只在这里出现一次）
    expect(screen.getByText('系统提示词')).toBeTruthy()
    expect(screen.getByText('1,234 tok')).toBeTruthy()
    expect(screen.getByText('工具定义')).toBeTruthy()
    expect(screen.getByText(/26 个 · 6,700 tok/)).toBeTruthy()
    expect(screen.getByText('对话消息')).toBeTruthy()
    expect(screen.getByText(/12,000 tok（预算丢弃 3 条）/)).toBeTruthy()
    // 技能层也在本卡（原来在「本轮装配」摘要行里）
    expect(screen.getByText('技能层')).toBeTruthy()
    expect(screen.getByText('l1（5）')).toBeTruthy()
    // 【2026-11-26 · E0-2④】实测装配量（压缩触发的第二个判据）与最近触发口径必须可见
    expect(screen.getByText('实测装配')).toBeTruthy()
    expect(screen.getByText('22,234 tok（17%）')).toBeTruthy()
    expect(screen.getByText('实测（token-meter）')).toBeTruthy()

    // 【2026-11-29】四项读数已上移到折叠条，展开面板不再有「窗口概览」四张卡片
    expect(screen.queryByText('窗口已用')).toBeNull()
    expect(screen.queryByText('窗口 Token')).toBeNull()
    expect(screen.queryByText('当前窗口压缩')).toBeNull()
  })

  it('状态条显示三组读数：会话 / Token / 上下文（明细仍在悬浮说明）', async () => {
    render(<ContextManagerBar />)
    const strip = document.querySelector(
      'button[aria-label="点击展开/折叠上下文监视器"]',
    ) as HTMLElement
    expect(strip).toBeTruthy()
    // ① 会话：10 轮 45 步 · 42.5 tok/s（TPS 来自按会话取数的 llm-monitor）
    await waitFor(() => expect(strip.textContent).toContain('10 轮 45 步'))
    expect(strip.textContent).toContain('42.5 tok/s')
    // ② Token：34.8k tok · 缓存命中 75%
    expect(strip.textContent).toContain('34.8k tok')
    expect(strip.textContent).toContain('缓存命中 75%')
    // ③ 上下文：22.2k/131.1k · 17%（实测装配口径）
    expect(strip.textContent).toContain('22.2k/131.1k')
    expect(strip.textContent).toContain('17%')

    // 明细仍在悬浮说明（DSH 的三段式：系统 / 工具 / 对话消息 + 实测装配）
    const pctSpan = strip.querySelector('[aria-label="上下文已用 17%"]') as HTMLElement
    expect(pctSpan).toBeTruthy()
    const tip = pctSpan.getAttribute('title') ?? ''
    expect(tip).toContain('上下文已用 17%')
    expect(tip).toContain('系统提示词 1,234 tok')
    expect(tip).toContain('工具定义 6,700 tok')
    expect(tip).toContain('对话消息 12,000 tok')
    expect(tip).toContain('实测装配 22,234 tok')

    // 压缩次数同时上状态条（本窗口口径，不是累计 7）
    expect(strip.textContent).toContain('压缩 2 次')
    expect(strip.textContent).not.toContain('7 次')

    // 展开后轮数只在「会话统计」卡的摘要里（2026-12-12 去掉重复的「轮数」行）
    expand()
    await screen.findByText('会话统计')
    expect(screen.queryByText('轮数')).toBeNull()
    expect(screen.getByTestId('card-summary-会话统计').textContent).toContain('10 轮 · 45 步')
  })

  it('状态条没有 LLM 读数时如实显示 — 与「未上报」，不折算成 0', async () => {
    hubGetMock.mockResolvedValue({ total: 0 })
    render(<ContextManagerBar />)
    const strip = document.querySelector(
      'button[aria-label="点击展开/折叠上下文监视器"]',
    ) as HTMLElement
    await waitFor(() => expect(strip.textContent).toContain('10 轮 45 步'))
    expect(strip.textContent).toContain('— tok/s')
    expect(strip.textContent).toContain('— tok')
    expect(strip.textContent).toContain('缓存命中 —')
  })

  it('按当前选中会话取数：?session_id= 跟着 activeSessionId 走', async () => {
    useLayoutStore.setState({ activeSessionId: 'sess-A' } as never)
    render(<ContextManagerBar />)
    await waitFor(() => expect(envMock).toHaveBeenCalled())
    expect(String(envMock.mock.calls[0][0])).toContain('session_id=sess-A')

    // 切会话 ⇒ 重新取数（不是等 5s 轮询才换）。组件已挂载 ⇒ 必须包 act，否则是新的 act 噪声
    await act(async () => {
      useLayoutStore.setState({ activeSessionId: 'sess-B' } as never)
    })
    await waitFor(() =>
      expect(envMock.mock.calls.some((c: unknown[]) => String(c[0]).includes('session_id=sess-B'))).toBe(true),
    )
  })

  it('后端回显的会话与本会话不符时，宁可提示也不显示别人的读数', async () => {
    useLayoutStore.setState({ activeSessionId: 'sess-A' } as never)
    envMock.mockResolvedValue({
      session_id: 'sess-OTHER',
      current_tokens: 800,
      token_limit: 131072,
      percentage: 9.2,
      per_message_send_limit: 131072,
      per_message_recv_limit: 393216,
      compress_threshold: 0.8,
      compress_rounds: 0,
      status_level: 'ok',
      send_tokens: 0,
      recv_tokens: 0,
      messages_count: 0,
    })
    render(<ContextManagerBar />)
    // 收起时状态条只显示 —（不给别人的数）；展开后才看得到具体原因
    const strip = document.querySelector('button[aria-label="点击展开/折叠上下文监视器"]') as HTMLElement
    await waitFor(() => expect(strip.textContent).toContain('—%'))
    expand()
    expect(await screen.findByText(/该会话在后端还不存在/)).toBeTruthy()
  })

  it('Token 用量 / 输出速度按选中会话取数（LLM 监控不再全局）', async () => {
    useLayoutStore.setState({ activeSessionId: 'sess-A' } as never)
    render(<ContextManagerBar />)
    await waitFor(() => expect(hubGetMock).toHaveBeenCalled())

    const urls = hubGetMock.mock.calls.map((c: unknown[]) => String(c[0]))
    expect(
      urls.some((u) => u.includes('/api/llm-monitor/stats') && u.includes('session_id=sess-A')),
    ).toBe(true)
  })

  it('手动压缩带当前选中会话（否则会压到"最近触发压缩"的别的会话）', async () => {
    useLayoutStore.setState({ activeSessionId: 'sess-A' } as never)
    render(<ContextManagerBar />)
    expand()
    await screen.findByText('会话统计')

    fireEvent.click(screen.getByRole('button', { name: /手动压缩/ }))
    await waitFor(() => expect(postMock).toHaveBeenCalled())

    const [url, body] = postMock.mock.calls[0] as unknown as [string, Record<string, unknown>]
    expect(String(url)).toContain('/api/context/compress')
    expect(body).toEqual({ session_id: 'sess-A' })
  })

  it('没有选中会话时不硬造会话 id（不带 body，交给后端缺省行为）', async () => {
    useLayoutStore.setState({ activeSessionId: null } as never)
    render(<ContextManagerBar />)
    expand()
    await screen.findByText('会话统计')

    fireEvent.click(screen.getByRole('button', { name: /手动压缩/ }))
    await waitFor(() => expect(postMock).toHaveBeenCalled())
    const [, body] = postMock.mock.calls[0] as unknown as [string, unknown]
    expect(body).toBeUndefined()
  })

  it('三张卡片头照 DSH 显示右侧摘要：轮/步、tok、%·~量/上限', async () => {
    render(<ContextManagerBar />)
    expand()
    await screen.findByText('会话统计')

    expect(screen.getByTestId('card-summary-会话统计').textContent).toBe('10 轮 · 45 步')
    expect(screen.getByTestId('card-summary-Token 用量').textContent).toBe('34,800 tok')
    // 22,234 → ~22.2k；131,072 → 131.1k（DSH 的千位缩写风格）
    expect(screen.getByTestId('card-summary-上下文已用').textContent).toBe('17% · ~22.2k / 131.1k')
  })

  it('最近压缩：成功与失败原因都要看得见（不是只给一个次数）', async () => {
    render(<ContextManagerBar />)
    expand()

    const box = await screen.findByTestId('compaction-recent')
    expect(box.textContent).toContain('最近压缩')
    // 成功那条：时间 + 触发来源 + 版本 + 条数 + 复用前缀
    expect(box.textContent).toContain('手动')
    expect(box.textContent).toContain('101→102')
    expect(box.textContent).toContain('120 条')
    expect(box.textContent).toContain('复用前缀')
    expect(box.textContent).toContain('成功')
    // 失败那条：必须说清"为什么没压成"，不能显示成"压了 0 条"
    expect(box.textContent).toContain('自动')
    expect(box.textContent).toContain('摘要为空，已拒绝落盘')
    expect(box.textContent).toContain('80 条')
  })

  it('没有压缩记录时如实说没有，且落在首行最右（不伪造历史、不占正文）', async () => {
    const base = await envMock()
    envMock.mockResolvedValue({ ...(base as Record<string, unknown>), compactions_recent: [] })
    render(<ContextManagerBar />)
    expand()

    const box = await screen.findByTestId('compaction-recent')
    const note = await screen.findByTestId('compaction-empty')
    expect(note.textContent).toContain('还没有压缩记录')
    // 【2026-12-12 Owner】它属于卡头状态：必须在**第一行**里（不是卡片主体那一段）
    const firstRow = box.firstElementChild as HTMLElement
    expect(firstRow.contains(note)).toBe(true)
    // 首行最右：空态用 flex-1 + text-right（真机 556px 宽下 ml-auto 会被挤到第二行），
    // 且不再与 token 提示争位置
    expect(note.className).toContain('flex-1')
    expect(note.className).toContain('text-right')
    expect(firstRow.textContent).not.toContain('需 FLASK_API_TOKEN')
  })

  it('上下文已用卡片合并了本轮装配的事实（工具条数 / 预算丢弃 / 技能层 / 实测装配）', async () => {
    render(<ContextManagerBar />)
    expand()

    const card = await screen.findByTestId('card-上下文已用')
    // 工具条数 = 本轮裁剪后**真的下发**的个数（不是注册表总数 114）
    expect(card.textContent).toContain('26 个')
    // 历史预算真实截断：丢了几条要说出来，而不是只给一个 token 数
    expect(card.textContent).toContain('预算丢弃 3 条')
    // 技能层模式 = 装配时那一档（含灰名单条数），不是面板另行猜测
    expect(card.textContent).toContain('l1（5）')
    expect(card.textContent).toContain('22,234 tok（17%）')

    // 【2026-12-12 Owner】同一份装配读数不再并排两份：独立摘要条已删
    expect(screen.queryByTestId('assembly-summary')).toBeNull()
    expect(screen.queryByText('本轮装配')).toBeNull()
  })

  it('「查看完整请求」在底部与「刷新」同一行，并带上当前会话（跳到监控后能定位）', async () => {
    useLayoutStore.setState({ activeSessionId: 'sess-42' } as never)
    render(<ContextManagerBar />)
    expand()

    const link = await screen.findByTestId('full-request-link')
    expect(link.getAttribute('href')).toContain('panel=prompt-lab')
    expect(link.getAttribute('href')).toContain('tab=llm-monitor')
    expect(link.getAttribute('href')).toContain('session=sess-42')
    // 与「刷新」同一个操作行（同在最后一行）
    // 2026-12-12：链接与「无实测样本」提示包在同一个右对齐小组里，所以「刷新」在上一层操作行
    expect((link.parentElement?.parentElement as HTMLElement).textContent).toContain('刷新')
  })

  it('压缩次数上屏：卡片头与状态条同一口径（本窗口 2 次，不是累计 7）', async () => {
    render(<ContextManagerBar />)
    const strip = document.querySelector(
      'button[aria-label="点击展开/折叠上下文监视器"]',
    ) as HTMLElement
    await waitFor(() => expect(strip.textContent).toContain('压缩 2 次'))
    expect(strip.textContent).not.toContain('7 次')

    expand()
    const count = await screen.findByTestId('compaction-window-count')
    expect(count.textContent).toContain('本窗口 2 次')
  })

  it('无装配样本时如实显示 — 与提示（不冒充 0）', async () => {
    envMock.mockResolvedValue({
      current_tokens: 0,
      token_limit: 131072,
      percentage: null,
      per_message_send_limit: 131072,
      per_message_recv_limit: 393216,
      compress_threshold: 0.8,
      compress_rounds: 0,
      status_level: 'ok',
      send_tokens: 0,
      recv_tokens: 0,
      messages_count: 0,
    })
    render(<ContextManagerBar />)
    expand()

    const card = await screen.findByTestId('card-上下文已用')
    // 三行恒在（取不到显示 —，不把行也删了）；卡底如实说明没有样本
    expect(card.textContent).toContain('系统提示词')
    expect(card.textContent).toContain('工具定义')
    expect(card.textContent).toContain('对话消息')
    // 【2026-12-12 Owner】这句从卡底挪到「查看完整请求 →」前面 ⇒ 卡片里不该再有它
    expect(card.textContent).not.toContain('还没有实测样本')
    const note = await screen.findByTestId('assembly-sample-empty')
    expect(note.textContent).toContain('还没有实测样本')
    const link = screen.getByTestId('full-request-link')
    expect(note.parentElement).toBe(link.parentElement)
    // 水位未知时不画进度条（不假装 0%）
    expect(screen.queryByTestId('strip-context-bar')).toBeNull()
    // 一个数字都不该冒出来（宁可显示 —）
    expect(card.textContent).not.toContain('0 个')
  })

  it('状态条上下文带进度条：宽度 = 已用比例（与展开区水位条同一套 pct）', async () => {
    render(<ContextManagerBar />)
    const bar = await screen.findByTestId('strip-context-bar')
    expect(bar.getAttribute('role')).toBe('progressbar')
    expect(bar.getAttribute('aria-valuenow')).toBe('17')
    const fill = bar.firstElementChild as HTMLElement
    expect(fill.style.width).toBe('17%')
  })

  it('占用率与压缩触发同源：口径说明 + 会话累计同屏', async () => {
    render(<ContextManagerBar />)
    expand()
    await screen.findByText('会话统计')
    // 后端给的 percentage_note 原样上屏（不前端另造一句）
    expect(screen.getByText(/与压缩触发同一口径/)).toBeTruthy()
    // 会话累计单列，避免把「累计」误读成「这一窗用了多少」
    expect(screen.getByText(/会话累计/)).toBeTruthy()
    expect(screen.getByText('12,000')).toBeTruthy()
  })

  it('手动压缩回报「这次走的是哪条路」：复用前缀 / 独立前缀', async () => {
    postMock.mockResolvedValueOnce({
      ok: true, summary_version: 95, messages_compressed: 100,
      used_prefix: true, prefix_messages: 188,
    })
    render(<ContextManagerBar />)
    expand()
    await screen.findByText('会话统计')
    fireEvent.click(screen.getByRole('button', { name: /手动压缩/ }))
    expect(await screen.findByText(/复用对话前缀（188 条同前缀消息，命中价）/)).toBeTruthy()
  })

  it('未分会话历史池：按「冻结」披露条数，不折算成 0', async () => {
    render(<ContextManagerBar />)
    expand()
    await screen.findByText('会话统计')
    expect(screen.getByText(/未分会话历史池/)).toBeTruthy()
    expect(screen.getByText(/已冻结（不参与压缩\/摘要\/最近消息）/)).toBeTruthy()
    expect(screen.getByText('305')).toBeTruthy()
  })

  it('上下文管理说明：收进「看」类操作条（与「窗口取值参考」同一行），默认不占版面', async () => {
    render(<ContextManagerBar />)
    expand()
    await screen.findByText('会话统计')
    // 【2026-11-15 Owner】正文不再常驻：默认整段不渲染，只在按钮上留一个入口
    expect(screen.queryByText(/上下文管理机制/)).toBeNull()
    expect(screen.queryByText(/异步后台压缩/)).toBeNull()
    const btn = screen.getByRole('button', { name: /上下文管理说明/ })
    // 【2026-12-10】「手动压缩」上移进「压缩」卡片 ⇒ 说明/窗口/刷新留在下面这条操作条；
    // 判据改成与「窗口取值参考」同行，且不再与「手动压缩」同行（防止两处各留一份入口）。
    const row = screen.getByRole('button', { name: '窗口取值参考' }).parentElement
    expect(row?.contains(btn)).toBe(true)
    expect(row?.contains(screen.getByRole('button', { name: /手动压缩/ }))).toBe(false)
    // 2026-12-15 Owner：这一行移到展开区最上面，紧接「窗口来源」与三个滑块
    const actionRow = row?.parentElement
    expect(actionRow?.parentElement?.firstElementChild).toBe(actionRow)
    expect(actionRow?.nextElementSibling?.getAttribute('data-testid')).toBe('window-source-row')
    expect(actionRow?.nextElementSibling?.nextElementSibling?.getAttribute('data-testid')).toBe('window-sliders')
    fireEvent.click(btn)
    expect(await screen.findByText(/上下文管理机制/)).toBeTruthy()
    expect(screen.getByText(/异步后台压缩/)).toBeTruthy()
    // 文案与实现对齐（2026-12-15 复核）：水位四档按占用 60/80/95，摘要退化看当前窗口压缩次数
    expect(screen.getByText(/水位与告警档位/)).toBeTruthy()
    expect(screen.getByText(/≥95% critical/)).toBeTruthy()
    expect(screen.getByText(/当前窗口的压缩次数/)).toBeTruthy()
    expect(document.body.textContent).not.toContain("累计压缩 ≥3 次")
    // 再点一次收起（正文回到不渲染）
    fireEvent.click(btn)
    await waitFor(() => expect(screen.queryByText(/上下文管理机制/)).toBeNull())
  })

  it('展开面板按顶部工具条底边限高：放到最高但不遮住「思考」按钮', async () => {
    render(<ContextManagerBar />)
    const toggle = document.querySelector('button[aria-label="点击展开/折叠上下文监视器"]') as HTMLElement
    const root = toggle.parentElement as HTMLElement
    const fakeBar = document.createElement('div')
    const fakeThink = document.createElement('button')
    fakeThink.setAttribute('data-testid', 'display-toggle')
    fakeBar.appendChild(fakeThink)
    document.body.appendChild(fakeBar)
    const rect = (top: number, bottom: number) => ({
      top, bottom, left: 0, right: 0, width: 0, height: bottom - top, x: 0, y: top,
      toJSON: () => ({}),
    }) as DOMRect
    root.getBoundingClientRect = () => rect(600, 624)
    fakeBar.getBoundingClientRect = () => rect(100, 160)
    fireEvent.click(toggle)
    const panel = await screen.findByTestId('context-expanded-panel')
    expect(panel.style.maxHeight).toBe('432px') // 600 - 160 - 8
    expect(panel.style.height).toBe('432px') // 撑满到工具条下方（内容不足也放到最高）
    document.body.removeChild(fakeBar)
  })

  it('压缩类三件事在同一张卡片：手动压缩 + 复用前缀开关 + 最近压缩', async () => {
    render(<ContextManagerBar />)
    expand()
    const card = await screen.findByTestId('compaction-recent')
    // ① 一键入口与 ② 计费开关与 ③ 上次结果，必须在**同一个容器**里
    expect(card.contains(screen.getByRole('button', { name: /手动压缩/ }))).toBe(true)
    expect(card.contains(screen.getByRole('switch', { name: '压缩复用对话前缀' }))).toBe(true)
    expect(card.textContent).toContain('最近压缩')
    // 反过来钉住：这三件事不许散落在页面别处（否则又会回到"压完往上翻才看到结果"）
    const outside = screen.getAllByRole('button', { name: /手动压缩/ })
    expect(outside).toHaveLength(1)
    const switches = screen.getAllByRole('switch', { name: '压缩复用对话前缀' })
    expect(switches).toHaveLength(1)
  })

  it('窗口取值参考：本机真实约束 + 建议表 + 按主线分窗（文案不过时）', async () => {
    render(<ContextManagerBar />)
    expand()
    await screen.findByText('会话统计')
    expect(screen.queryByText(/窗口该开多大/)).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '窗口取值参考' }))
    expect(await screen.findByText(/窗口该开多大/)).toBeTruthy()
    // ① 真实读数来自后端（fixture：131,072 / 80% / 单次 131,072 / 393,216）
    expect(screen.getByText(/现在生效的窗口/)).toBeTruthy()
    expect(screen.getAllByText(/131,072/).length).toBeGreaterThan(0)
    // ② 建议表按任务类型给起点，且写明「不是本机配置」
    expect(screen.getByText(/日常对话/)).toBeTruthy()
    expect(screen.getByText('8K–16K')).toBeTruthy()
    expect(screen.getByText(/不是本机配置/)).toBeTruthy()
    // ③ 工程要点读当前装配/LLM 监控（fixture：工具段 6,700 tok / 最近缓存命中 75%），不再硬编码旧数
    expect(document.body.textContent).toContain("工具段 6,700 tok")
    expect(document.body.textContent).toContain("缓存命中 75%")
    expect(document.body.textContent).not.toContain("8.8k tok")
    expect(document.body.textContent).not.toContain("96.7%")
    // ④ 主线分窗（2026-11-15 已支持；文案按主线而非「分身不各带窗口」）
    expect(screen.getByText(/按主线（智能体装配档）分窗（已支持）/)).toBeTruthy()
    expect(screen.getAllByText(/context_window_tokens/).length).toBeGreaterThan(0)
    expect(screen.getByText(/不会覆盖你手调过的值/)).toBeTruthy()
    expect(screen.getByText(/分身与带走 → 组装台 → 主线模板/)).toBeTruthy()
    expect(screen.queryByText(/目前做不到/)).toBeNull()
    // 收起
    fireEvent.click(screen.getByRole('button', { name: '关闭' }))
  })

  it('窗口取值参考：会列出各分身声明的窗口（读 /api/agent-lines，不手抄）', async () => {
    hubGetMock.mockImplementation((url: string) => Promise.resolve(
      String(url).includes('/api/agent-lines')
        ? {
            active: 'engineering',
            lines: [
              { id: 'engineering', name: '自主编码与工程交付', context_window_tokens: 65536 },
              { id: 'knowledge', name: '知识与过程蒸馏闭环', context_window_tokens: 131072 },
              { id: 'assistant', name: '通用助手 / 研究检索', context_window_tokens: 0 },
            ],
          }
        : { total: 1, tok_per_s: 10, cache_hit_ratio: 0.9 },
    ))
    render(<ContextManagerBar />)
    expand()
    await screen.findByText('会话统计')
    fireEvent.click(screen.getByRole('button', { name: '窗口取值参考' }))
    expect(await screen.findByText('自主编码与工程交付')).toBeTruthy()
    // 64K / 128K 显示为整数 K；未声明(0) 必须显示「未声明」而不是 0
    expect(screen.getByText('64K')).toBeTruthy()
    expect(screen.getByText('128K')).toBeTruthy()
    expect(screen.getByText('未声明')).toBeTruthy()
  })

  it('窗口取值参考：收起后面板消失', async () => {
    render(<ContextManagerBar />)
    expand()
    await screen.findByText('会话统计')
    fireEvent.click(screen.getByRole('button', { name: '窗口取值参考' }))
    expect(await screen.findByText(/窗口该开多大/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '关闭' }))
    await waitFor(() => expect(screen.queryByText(/窗口该开多大/)).toBeNull())
  })

  /* 【2026-11-17 Owner 反馈「浮层无法关闭」】浮层必须三条路都能关，缺一条就等于关不掉：
     Esc / 点暗底 / 面板上的「关闭」按钮。下面三条各守一条。 */
  it('窗口取值参考是浮层，且 Esc 能关', async () => {
    render(<ContextManagerBar />)
    expand()
    await screen.findByText('会话统计')
    fireEvent.click(screen.getByRole('button', { name: '窗口取值参考' }))
    const dlg = await screen.findByRole('dialog', { name: '窗口取值参考' })
    // 【2026-11-18】外壳改为 ui/ModalBase：限高不再是 max-h-full，而是 scrollable 档的 85vh，
    // 滚动落在正文区（标题/底部按钮不跟着滚）。
    expect(dlg.className).toContain('max-h-[85vh]')
    expect(dlg.querySelector('.overflow-y-auto')).not.toBeNull()
    fireEvent.keyDown(window, { key: 'Escape' })
    await waitFor(() => expect(screen.queryByRole('dialog', { name: '窗口取值参考' })).toBeNull())
  })

  it('窗口取值参考：点浮层外的暗底能关（点面板内部不关）', async () => {
    render(<ContextManagerBar />)
    expand()
    await screen.findByText('会话统计')
    fireEvent.click(screen.getByRole('button', { name: '窗口取值参考' }))
    const dlg = await screen.findByRole('dialog', { name: '窗口取值参考' })
    // 点面板内部：不该关
    fireEvent.click(dlg)
    expect(screen.queryByRole('dialog', { name: '窗口取值参考' })).toBeTruthy()
    // 点暗底：ModalBase 的遮罩是 dialog 的**兄弟节点**（aria-hidden），不是父节点
    const mask = dlg.parentElement!.querySelector('[aria-hidden="true"]')
    expect(mask).not.toBeNull()
    fireEvent.click(mask as HTMLElement)
    await waitFor(() => expect(screen.queryByRole('dialog', { name: '窗口取值参考' })).toBeNull())
  })
})

/* ── 2026-11-29 摘要版本历史 ────────────────────────────────────────────────
   Owner 问「摘要有没有版本历史」：面板现在能从 /api/context/summary-versions 回看每一版。
   这里钉四件事：打开才取数且带选中会话、列表/正文分开取、没留存如实说"没有"、
   未分家时如实标"全局摘要"。 */
describe('ContextManagerBar · 摘要版本历史', () => {
  const now = Math.floor(Date.now() / 1000)
  const statusPayload = () => ({
    session_id: 'sess-A',
    current_tokens: 800,
    token_limit: 131072,
    percentage: 9.2,
    per_message_send_limit: 131072,
    per_message_recv_limit: 393216,
    compress_threshold: 0.8,
    compress_rounds: 12,
    compress_rounds_window: 1,
    status_level: 'ok',
    send_tokens: 0,
    recv_tokens: 0,
    messages_count: 3,
    turns: 2,
    compactions_recent: [],
  })
  const versionsPayload = () => ({
    session_id: 'sess-A',
    summary_scope: 'session',
    summary_token: 'abcabcabcabcabca',
    current_version: 12,
    stored: 2,
    max_versions: 20,
    note: '每个版本一份快照（最多保留 20 个）；列表只回前 200 字预览，正文按 ?version=N 单独读。',
    versions: [
      { version: 12, ts: now - 60, chars: 2341, delta_chars: 412, messages: 7,
        trigger: 'manual', source: 'compression', preview: '第十二版的预览' },
      { version: 11, ts: now - 7200, chars: 1929, delta_chars: null, messages: 3,
        trigger: 'auto', source: 'compression', preview: '第十一版的预览' },
    ],
    version_detail: null,
  })

  const routeByUrl = (impl: (url: string) => unknown) => {
    envMock.mockImplementation((url: string) => {
      const u = String(url)
      if (u.includes('/api/context/summary-versions')) return Promise.resolve(impl(u))
      return Promise.resolve(statusPayload())
    })
  }

  it('打开才取数：列表带选中会话，正文按 version 单独取', async () => {
    useLayoutStore.setState({ activeSessionId: 'sess-A' } as never)
    routeByUrl((u) => {
      if (u.includes('version=12')) {
        return { ...versionsPayload(), version_detail: {
          version: 12, text: '第十二版全文', chars: 6, ts: now, messages: 7,
          trigger: 'manual', source: 'compression', truncated: false } }
      }
      return versionsPayload()
    })
    render(<ContextManagerBar />)
    expand()
    await screen.findByText('会话统计')

    // 打开前不请求版本历史（不打开 = 不读盘）
    await waitFor(() => expect(envMock).toHaveBeenCalled())
    expect(envMock.mock.calls.every((c: unknown[]) => !String(c[0]).includes('summary-versions'))).toBe(true)

    fireEvent.click(screen.getByTestId('summary-versions-open'))
    const dlg = await screen.findByRole('dialog', { name: '摘要版本历史' })
    expect(await screen.findByText('第十二版全文')).toBeTruthy()
    expect(dlg.textContent).toContain('当前摘要')
    expect(dlg.textContent).toContain('v12')
    expect(dlg.textContent).toContain('留存')
    expect(dlg.textContent).toContain('2')
    expect(dlg.textContent).toContain('20')
    // 两行版本都在（新→旧）
    expect(screen.getByTestId('summary-version-12')).toBeTruthy()
    expect(screen.getByTestId('summary-version-11')).toBeTruthy()
    // 增量如实显示（+412 / 最早一版没有增量）
    expect(dlg.textContent).toContain('+412')

    const urls = envMock.mock.calls.map((c: unknown[]) => String(c[0]))
    expect(urls.some((u) => u.includes('/api/context/summary-versions?session_id=sess-A'))).toBe(true)
    expect(urls.some((u) => u.includes('version=12'))).toBe(true)
  })

  it('点另一版：正文换成那一版（不拿当前摘要冒充）', async () => {
    useLayoutStore.setState({ activeSessionId: 'sess-A' } as never)
    routeByUrl((u) => {
      if (u.includes('version=11')) {
        return { ...versionsPayload(), version_detail: {
          version: 11, text: '第十一版全文', chars: 6, ts: now, messages: 3,
          trigger: 'auto', source: 'compression', truncated: false } }
      }
      if (u.includes('version=12')) {
        return { ...versionsPayload(), version_detail: {
          version: 12, text: '第十二版全文', chars: 6, ts: now, messages: 7,
          trigger: 'manual', source: 'compression', truncated: false } }
      }
      return versionsPayload()
    })
    render(<ContextManagerBar />)
    expand()
    await screen.findByText('会话统计')
    fireEvent.click(screen.getByTestId('summary-versions-open'))
    expect(await screen.findByText('第十二版全文')).toBeTruthy()

    fireEvent.click(screen.getByTestId('summary-version-11'))
    expect(await screen.findByText('第十一版全文')).toBeTruthy()
    expect(screen.queryByText('第十二版全文')).toBeNull()
  })

  it('请求的那一版没留存：如实说"没有留存正文"', async () => {
    useLayoutStore.setState({ activeSessionId: 'sess-A' } as never)
    routeByUrl(() => versionsPayload())   // version_detail 恒 null
    render(<ContextManagerBar />)
    expand()
    await screen.findByText('会话统计')
    fireEvent.click(screen.getByTestId('summary-versions-open'))
    const missing = await screen.findByTestId('summary-version-missing')
    expect(missing.textContent).toContain('v12 没有留存正文')
  })

  it('没有留存版本时如实写"还没有留存版本"（不伪造一条）', async () => {
    useLayoutStore.setState({ activeSessionId: 'sess-A' } as never)
    routeByUrl(() => ({
      ...versionsPayload(),
      current_version: 0,
      stored: 0,
      versions: [],
    }))
    render(<ContextManagerBar />)
    expand()
    await screen.findByText('会话统计')
    fireEvent.click(screen.getByTestId('summary-versions-open'))
    expect(await screen.findByTestId('summary-versions-empty')).toBeTruthy()
    expect(screen.queryByTestId('summary-version-12')).toBeNull()
  })

  it('摘要未按会话分家时：如实标"全局摘要"并说明开关', async () => {
    useLayoutStore.setState({ activeSessionId: 'sess-A' } as never)
    routeByUrl(() => ({
      ...versionsPayload(),
      summary_scope: 'global',
      summary_token: 'global',
    }))
    render(<ContextManagerBar />)
    expand()
    await screen.findByText('会话统计')
    fireEvent.click(screen.getByTestId('summary-versions-open'))
    const dlg = await screen.findByRole('dialog', { name: '摘要版本历史' })
    expect(dlg.textContent).toContain('全局摘要（未按会话分家）')
    expect(dlg.textContent).toContain('CP_SESSION_SUMMARY_SCOPED')
  })
})

/* ── 2026-11-30 摘要历史「完整版」：diff / 回滚 / 曲线 ────────────────────────
   Owner 拍板做完整版。这里钉三件事：趋势与对比都消费同一份列表数据、对比走
   ?diff_from&diff_to（不新增文案路由）、恢复必须**两步确认**且真的 POST 到恢复端点。 */
describe('ContextManagerBar · 摘要历史完整版（对比 / 恢复 / 趋势）', () => {
  const now = Math.floor(Date.now() / 1000)
  const status = () => ({
    session_id: 'sess-A',
    current_tokens: 800,
    session_total_tokens: 12000,
    token_limit: 131072,
    percentage: 9.2,
    per_message_send_limit: 131072,
    per_message_recv_limit: 393216,
    compress_threshold: 0.8,
    compress_rounds: 12,
    compress_rounds_window: 1,
    status_level: 'ok',
    send_tokens: 0,
    recv_tokens: 0,
    messages_count: 3,
    turns: 2,
    compactions_recent: [],
  })
  const versions = () => ({
    session_id: 'sess-A',
    summary_scope: 'session',
    summary_token: 'abcabcabcabcabca',
    current_version: 12,
    stored: 3,
    max_versions: 20,
    note: '每个版本一份快照',
    versions: [
      { version: 12, ts: now - 60, chars: 2400, delta_chars: 400, messages: 7, trigger: 'manual', source: 'compression', preview: 'v12' },
      { version: 11, ts: now - 3600, chars: 2000, delta_chars: 100, messages: 5, trigger: 'auto', source: 'compression', preview: 'v11' },
      { version: 10, ts: now - 7200, chars: 1900, delta_chars: null, messages: 3, trigger: 'auto', source: 'compression', preview: 'v10' },
    ],
    version_detail: null,
  })
  const route = (impl: (url: string) => unknown) => {
    envMock.mockImplementation((url: string) => {
      const u = String(url)
      if (u.includes('/api/context/summary-versions')) return Promise.resolve(impl(u))
      return Promise.resolve(status())
    })
  }

  beforeEach(() => {
    postMock.mockReset()
    postMock.mockResolvedValue({ ok: true })
  })

  const openVersions = async () => {
    useLayoutStore.setState({ activeSessionId: 'sess-A' } as never)
    route(() => versions())
    render(<ContextManagerBar />)
    expand()
    await screen.findByText('会话统计')
    fireEvent.click(screen.getByTestId('summary-versions-open'))
    await screen.findByRole('dialog', { name: '摘要版本历史' })
  }

  it('字数趋势按版本字数画出来（≥2 版才显示）', async () => {
    await openVersions()
    const trend = await screen.findByTestId('summary-chars-trend')
    const polyline = trend.querySelector('polyline')
    expect(polyline).toBeTruthy()
    expect((polyline?.getAttribute('points') ?? '').split(' ').length).toBe(3)
  })

  it('选两版点对比：请求带 diff_from/diff_to 并渲染增删行', async () => {
    await openVersions()
    route((u) => {
      if (u.includes('diff_from=11&diff_to=12')) {
        return { ...versions(), diff: {
          available: true, added: 1, removed: 1, truncated: false,
          lines: [
            { kind: 'ctx', text: '共同段落', a: 1, b: 1 },
            { kind: 'del', text: '删掉内容', a: 2, b: null },
            { kind: 'add', text: '新增内容', a: null, b: 2 },
          ] } }
      }
      return versions()
    })
    fireEvent.change(screen.getByLabelText('对比基准版本'), { target: { value: '11' } })
    fireEvent.change(screen.getByLabelText('对比目标版本'), { target: { value: '12' } })
    fireEvent.click(screen.getByTestId('summary-diff-run'))

    const diff = await screen.findByTestId('summary-diff')
    expect(diff.textContent).toContain('对比 v11 → v12')
    expect(diff.textContent).toContain('+1')
    expect(await screen.findByText(/新增内容/)).toBeTruthy()
    expect(await screen.findByText(/删掉内容/)).toBeTruthy()
    const urls = envMock.mock.calls.map((c: unknown[]) => String(c[0]))
    expect(urls.some((u) => u.includes('diff_from=11') && u.includes('diff_to=12'))).toBe(true)
  })

  it('对比缺正文时如实说不可比', async () => {
    await openVersions()
    route((u) => {
      if (u.includes('diff_from=10&diff_to=12')) {
        return { ...versions(), diff: { available: false, missing: [{ side: 'to', version: 12 }], lines: [] } }
      }
      return versions()
    })
    fireEvent.change(screen.getByLabelText('对比基准版本'), { target: { value: '10' } })
    fireEvent.change(screen.getByLabelText('对比目标版本'), { target: { value: '12' } })
    fireEvent.click(screen.getByTestId('summary-diff-run'))
    const missing = await screen.findByTestId('summary-diff-missing')
    expect(missing.textContent).toContain('v12')
  })

  it('恢复要两步确认：第一步不 POST，第二步才打到恢复端点', async () => {
    await openVersions()
    route((u) => (u.includes('version=11')
      ? { ...versions(), version_detail: { version: 11, text: '第十一版全文', chars: 6, trigger: 'auto', source: 'compression' } }
      : versions()))
    fireEvent.click(await screen.findByTestId('summary-version-11'))
    await screen.findByText('第十一版全文')

    fireEvent.click(screen.getByTestId('summary-restore-arm'))
    expect(postMock).not.toHaveBeenCalled()
    expect(screen.getByTestId('summary-restore-confirm').textContent).toContain('v11')

    fireEvent.click(screen.getByTestId('summary-restore-confirm'))
    await waitFor(() => expect(postMock).toHaveBeenCalled())
    const call = postMock.mock.calls[0] as unknown[]
    expect(String(call[0])).toBe(CONTEXT_SUMMARY_VERSIONS_RESTORE)
    expect((call[1] as Record<string, unknown>).version).toBe(11)
    expect((call[1] as Record<string, unknown>).session_id).toBe('sess-A')
  })

  it('恢复失败把后端原因显示出来', async () => {
    await openVersions()
    route((u) => (u.includes('version=10')
      ? { ...versions(), version_detail: { version: 10, text: '第十版全文', chars: 6, trigger: 'auto', source: 'compression' } }
      : versions()))
    postMock.mockRejectedValue(new Error('该版本没有留存正文'))
    fireEvent.click(await screen.findByTestId('summary-version-10'))
    await screen.findByText('第十版全文')
    fireEvent.click(screen.getByTestId('summary-restore-arm'))
    fireEvent.click(screen.getByTestId('summary-restore-confirm'))
    expect(await screen.findByText(/恢复失败：该版本没有留存正文/)).toBeTruthy()
  })
})

describe('ContextManagerBar · 本窗口费用（2026-12-13）', () => {
  it('窗口有费用时上状态条，并在悬浮说明里写清窗口起点与本会话累计', async () => {
    hubGetMock.mockResolvedValue({
      total: 7, total_tokens: 34800, tok_per_s: 42.5, cache_hit_ratio: 0.75,
      cost_cents: 123.456, cost_currency: 'CNY', cost_basis: 'usage',
      window: {
        since_ts: 1797000000, since_at: '2026-12-13T13:00:00', reason: 'compaction',
        calls: 3, cost_cents: 12.3, cost_currency: 'CNY', cost_basis: 'usage',
      },
    })
    render(<ContextManagerBar />)
    const strip = await screen.findByTestId('strip-cost')
    expect(strip.textContent).toContain('本窗口')
    expect(strip.textContent).toContain('¥0.1230')          // 小钱也要看得见（4 位）
    const tip = strip.getAttribute('title') || ''
    expect(tip).toContain('那次压缩以来')
    expect(tip).toContain('窗口内 LLM 调用 3 次')
    expect(tip).toContain('本会话累计 ¥1.23')                // ≥1 元保留 2 位
  })

  it('没有窗口读数时显示 —（不折算成 0）', async () => {
    hubGetMock.mockResolvedValue({ total: 0, cost_basis: 'none' })
    render(<ContextManagerBar />)
    const strip = await screen.findByTestId('strip-cost')
    expect(strip.textContent).toContain('—')
  })

  it('没有压缩记录时说清"本会话开始"，不冒充窗口', async () => {
    hubGetMock.mockResolvedValue({
      total: 2, cost_cents: 5, cost_currency: 'CNY', cost_basis: 'usage',
      window: { since_ts: 0, since_at: '', reason: 'session', calls: 2,
                cost_cents: 5, cost_currency: 'CNY', cost_basis: 'usage' },
    })
    render(<ContextManagerBar />)
    const strip = await screen.findByTestId('strip-cost')
    expect(strip.getAttribute('title')).toContain('本会话开始')
  })
})

describe('ContextManagerBar · 窗口策略与观察（2026-12-15 重构）', () => {
  it('窗口策略卡读新字段：模式 / 减法阈值 / shadow 判定 / 压缩事件汇总', async () => {
    render(<ContextManagerBar />)
    expand()
    const box = await screen.findByTestId('context-policy')
    expect(screen.getByTestId('policy-mode').textContent).toBe('shadow（只记录判定，不改行为）')
    const text = box.textContent ?? ''
    expect(text).toContain('阈值 = W − O − C − S')
    // 减法阈值与预留（来自 context_policy；取不到时不伪造）
    expect(text).toContain('L1 86.8k · L2 96.5k · L3 114.7k · hard 130k')
    expect(text).toContain('16.4k / 19.7k / 8.2k')
    expect(text).toContain('≥30 轮 · ≥60 次工具')
    // shadow 判定分布（全局累计）
    expect(text).toContain('5 次 · 会触发 2 次')
    expect(text).toContain('none×3 · L1 轻压缩×2')
    // 落盘压缩事件汇总（成功/失败/原因/平均节省率；负值要看得见）
    expect(text).toContain('4 次 · 成功 2 / 失败 2')
    expect(text).toContain('摘要为空，已拒绝落盘×1 · 与旧摘要合并为空，已保留旧摘要×1')
    expect(text).toContain('-388%（2 次样本）')
    expect(screen.getByTestId('policy-note').textContent).toContain('不改行为')
  })

  it('新字段缺失时如实显示 —，不伪造 0 或阈值', async () => {
    const base = await envMock()
    const stripped = { ...(base as Record<string, unknown>) }
    delete stripped.context_policy
    delete stripped.context_policy_shadow
    delete stripped.compaction_metrics
    envMock.mockResolvedValue(stripped)
    render(<ContextManagerBar />)
    expand()
    const box = await screen.findByTestId('context-policy')
    expect(screen.getByTestId('policy-mode').textContent).toBe('—')
    const text = box.textContent ?? ''
    expect(text).not.toContain('L1 0')
    expect(text).not.toContain('0 次 · 成功')
    expect(screen.getByTestId('policy-note').textContent).toContain('不可用')
  })

  // 【2026-12-22 Owner 问：能自动换会话后「交接文档」按钮还有什么用】
  // 面板必须把两条路径说清：自动换会话（L3 结构化交接，CP_CONTEXT_ROLLOVER=on）
  // vs 手动交接（LLM 摘要，入口在「更多 → 交接文档」；旧文案「会话头」是错的）。
  it('65% 提示：自动换会话开时说明 L3 会自动换，并给出手动交接入口', async () => {
    const base = await envMock()
    envMock.mockResolvedValue({
      ...(base as Record<string, unknown>),
      percentage: 70,
      metered: null,
      context_policy: {
        ...((base as { context_policy?: Record<string, unknown> }).context_policy ?? {}),
        mode: 'on',
      },
      rollover_mode: 'on',
    })
    render(<ContextManagerBar />)
    expand()
    await screen.findByTestId('context-policy')
    const text = document.body.textContent ?? ''
    expect(text).toContain('会自动换会话（结构化交接')
    expect(text).toContain('更多 → 交接文档')
    expect(text).not.toContain('会话头「交接文档」')
    expect(text).toContain('开：命中 L3 自动换会话')
  })

  it('65% 提示：自动换会话关时明说只出判定，不误导成会自动换', async () => {
    const base = await envMock()
    envMock.mockResolvedValue({
      ...(base as Record<string, unknown>),
      percentage: 70,
      metered: null,
      context_policy: {
        ...((base as { context_policy?: Record<string, unknown> }).context_policy ?? {}),
        mode: 'on',
      },
      rollover_mode: 'off',
    })
    render(<ContextManagerBar />)
    expand()
    await screen.findByTestId('context-policy')
    const text = document.body.textContent ?? ''
    expect(text).toContain('不自动换会话')
    expect(text).toContain('关：只出判定')
    expect(text).not.toContain('会自动换会话（结构化交接')
  })

  it('上下文管理说明补上新重构口径（窗口策略 / 摘要 v2 / ctx-keep）', async () => {
    render(<ContextManagerBar />)
    expand()
    await screen.findByTestId('context-policy')
    fireEvent.click(screen.getByRole('button', { name: /上下文管理说明/ }))
    const dialog = await screen.findByText(/⑥ 窗口策略/)
    const body = dialog.parentElement?.parentElement?.textContent ?? document.body.textContent ?? ''
    expect(body).toContain('W 减去输出预留 O')
    expect(body).toContain('L3 换会话')
    expect(body).toContain('shadow')
    expect(body).toContain('⑦ 摘要保留（v2）')
    expect(body).toContain('ctx-keep')
  })

  it('上下文管理说明写入压缩 vs 换新会话决策逻辑（QuickNote #145 / 2026-12-26 已落地）', async () => {
    render(<ContextManagerBar />)
    expand()
    await screen.findByTestId('context-policy')
    fireEvent.click(screen.getByRole('button', { name: /上下文管理说明/ }))
    const dialog = await screen.findByText(/⑥ 窗口策略/)
    const body = dialog.parentElement?.parentElement?.textContent ?? document.body.textContent ?? ''
    expect(body).toContain('⑧ 压缩 vs 换新会话')
    expect(body).toContain('压缩看容量，新会话看连续性质量')
    expect(body).toContain('污染度')
    expect(body).toContain('任务边界')
    expect(body).toContain('defer')
    expect(body).toContain('summary_density')
    expect(body).toContain('Rollover Handoff')
  })

  it('设计文档卡：可折叠、默认收起、放在最下面；展开后列出多篇设计文档（板面不透明）', async () => {
    render(<ContextManagerBar />)
    expand()
    const box = await screen.findByTestId('context-design-docs')
    // 默认收起：文档卡片不渲染；标题带篇数与「展开」
    expect(box.textContent).toContain('10 篇 · 展开')
    expect(screen.queryByRole('button', { name: /在右坞打开文档/ })).toBeNull()
    // 放在展开区最下面（最后一个子节点）
    expect((box.parentElement as HTMLElement).lastElementChild).toBe(box)
    fireEvent.click(screen.getByTestId('context-design-docs-toggle'))
    await waitFor(() => expect(screen.getByTestId('context-design-docs-toggle').getAttribute('aria-expanded')).toBe('true'))
    expect(box.textContent).toContain('10 篇 · 收起')
    expect(box.textContent).toContain('Phase 0 · 现状事实清单')
    expect(box.textContent).toContain('Phase 2 · 会话任务管理机制设计')
    expect(box.textContent).toContain('E0-2 · 大输出 Spill / read_spill 设计')
    expect(box.textContent).toContain('压缩 vs 换新会话：决策逻辑与云枢落地（2026-12-26）')
    expect(screen.getAllByRole('button', { name: /在右坞打开文档/ }).length).toBeGreaterThanOrEqual(8)
    // 板面不透明：根容器与卡片不带 /xx 透明底
    const toggle = document.querySelector('button[aria-label="点击展开/折叠上下文监视器"]') as HTMLElement
    const root = toggle.parentElement as HTMLElement
    expect(root.className).toContain('bg-slate-900')
    expect(root.className).not.toMatch(/bg-slate-[0-9]+\//)
    expect(box.className).toContain('bg-slate-900')
    // 展开区可独立滚动（新增文档后内容超过视口，不能把底部控制行裁掉）
    expect((box.parentElement as HTMLElement).className).toContain('overflow-y-auto')
  })

  it('点「在右坞打开」：写入右坞文档请求并确保右坞面板在布局里', async () => {
    render(<ContextManagerBar />)
    expand()
    await screen.findByTestId('context-design-docs')
    fireEvent.click(screen.getByTestId('context-design-docs-toggle'))
    fireEvent.click(screen.getByRole('button', { name: '在右坞打开文档：Phase 0 · 现状事实清单' }))
    expect(useDockStore.getState().docPath).toBe('docs/context_engineering/00_phase0_现状事实清单.md')
    expect(useDockStore.getState().docRequestId).toBe(1)
    expect(JSON.stringify(useLayoutStore.getState().layout)).toContain('"code"')
  })

  it('设计文档索引里的路径都真实存在（链接不指向不存在的文档）', () => {
    expect(CONTEXT_DESIGN_DOCS.length).toBeGreaterThanOrEqual(8)
    for (const doc of CONTEXT_DESIGN_DOCS) {
      expect(existsSync(resolve(process.cwd(), '..', doc.path)), doc.path).toBe(true)
    }
  })
})
