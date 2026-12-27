/**
 * ChatPanel 工作模式开关（2026-12-27 Owner QuickNote #149）
 * ------------------------------------------------------------------
 * 钉住：按钮与「计划」并列；点击切换 manual/auto（走 workModeApi）；
 * 计划模式开启时按钮禁用（互斥）；自动模式显示轮次徽标。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

const wm = vi.hoisted(() => ({
  getWorkMode: vi.fn(),
  setWorkMode: vi.fn(),
}))
vi.mock('../../../lib/workModeApi', () => wm)
vi.mock('../../../lib/sse', () => ({ createChatStream: vi.fn() }))

vi.stubGlobal('localStorage', {
  getItem: vi.fn(() => null),
  setItem: vi.fn(),
  removeItem: vi.fn(),
  clear: vi.fn(),
  key: vi.fn(() => null),
  length: 0,
})

const [{ ChatPanel }, { useLayoutStore }] = await Promise.all([
  import('./ChatPanel'),
  import('../../../stores/useLayoutStore'),
])

Element.prototype.scrollIntoView = Element.prototype.scrollIntoView ?? (() => {})

const MANUAL = { session_id: 's1', mode: 'manual', round: 0, max_rounds: 32, stop_reason: '' }
const AUTO = { session_id: 's1', mode: 'auto', is_auto: true, round: 2, max_rounds: 32, stop_reason: '' }

beforeEach(() => {
  wm.getWorkMode.mockResolvedValue(MANUAL)
  wm.setWorkMode.mockResolvedValue(AUTO)
  useLayoutStore.setState({
    messages: [], thinking: [], streaming: false, activeStreamId: null,
    activeSessionId: 's1', plan: null, goal: null, workMode: null,
  })
})

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

describe('ChatPanel · 工作模式自动开关', () => {
  it('与「计划」并列，默认关；点击后切换为自动', async () => {
    render(<ChatPanel />)
    const btn = (await screen.findByTestId('work-mode-toggle')) as HTMLButtonElement
    await waitFor(() => expect(wm.getWorkMode).toHaveBeenCalledWith('s1'))
    expect(btn.getAttribute('aria-pressed')).toBe('false')
    expect(btn.textContent).toContain('自动')
    // 与计划按钮同在输入区工具条
    const tools = document.querySelector('[data-testid="input-tools"]')
    expect(tools?.querySelector('[data-testid="plan-mode-toggle"]')).toBeTruthy()
    expect(tools?.querySelector('[data-testid="work-mode-toggle"]')).toBeTruthy()

    fireEvent.click(btn)
    await waitFor(() => expect(wm.setWorkMode).toHaveBeenCalledWith('s1', 'auto'))
    await waitFor(() => expect(screen.getByTestId('work-mode-toggle').getAttribute('aria-pressed')).toBe('true'))
  })

  it('自动模式下显示轮次徽标，再点关闭', async () => {
    wm.getWorkMode.mockResolvedValue(AUTO)
    wm.setWorkMode.mockResolvedValue(MANUAL)
    render(<ChatPanel />)
    const btn = await screen.findByTestId('work-mode-toggle')
    await waitFor(() => expect(screen.getByTestId('work-mode-round').textContent).toBe('2/32'))
    expect(btn.getAttribute('aria-pressed')).toBe('true')
    fireEvent.click(btn)
    await waitFor(() => expect(wm.setWorkMode).toHaveBeenCalledWith('s1', 'manual'))
  })

  it('计划模式开启时自动开关禁用并说明互斥', async () => {
    useLayoutStore.setState({
      plan: { session_id: 's1', plan_mode: true, status: 'planning', version: 0, plan: '', revisions: [] },
    })
    render(<ChatPanel />)
    const btn = (await screen.findByTestId('work-mode-toggle')) as HTMLButtonElement
    expect(btn.disabled).toBe(true)
    expect(btn.title).toContain('互斥')
  })
})
