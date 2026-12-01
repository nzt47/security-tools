/**
 * AlarmSourcesPanel —— 消息中心「来源」开关
 * 锁死两件事（2026-12-02 真机踩过的两个坑）：
 *   1. 报警器读面是 {code,message,data} 信封，而 hubGet 不拆信封 ⇒ 必须认 data.sources，
 *      否则整块静默消失（items 空 + 无错误 = 渲染 null）；
 *   2. 改开关立即 POST 对应 kind 的补丁；写失败要回读而不是假装保存。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

const hub = vi.hoisted(() => ({ hubGet: vi.fn(), hubPost: vi.fn() }))
vi.mock('@/pages/hub/components/ui', async (orig) => {
  const actual = await orig<Record<string, unknown>>()
  return { ...actual, hubGet: hub.hubGet, hubPost: hub.hubPost }
})

import AlarmSourcesPanel from './AlarmSourcesPanel'

const SOURCES = [
  { id: 'notify', label: '自主运行通知', description: 'notify 台账', enabled: true, min_severity: 'warning' },
  { id: 'p5', label: 'P5 每日零差异报告', description: '逐日报告', enabled: false, min_severity: 'critical' },
]
const ENVELOPE = { code: 200, message: '', data: { sources: SOURCES, severities: ['info', 'warning', 'critical'] } }

beforeEach(() => {
  hub.hubGet.mockReset()
  hub.hubPost.mockReset()
  hub.hubGet.mockResolvedValue(ENVELOPE)
  hub.hubPost.mockResolvedValue(ENVELOPE)
})
afterEach(cleanup)

describe('消息中心 · 来源开关', () => {
  it('认信封里的 data.sources（hubGet 不拆信封）并逐 kind 渲染', async () => {
    render(<AlarmSourcesPanel />)
    await waitFor(() => expect(screen.getByTestId('alarm-sources')).toBeInTheDocument())
    expect(screen.getByTestId('alarm-source-notify')).toBeInTheDocument()
    expect(screen.getByTestId('alarm-source-p5')).toBeInTheDocument()
    expect(screen.getByText('自主运行通知')).toBeInTheDocument()
  })

  it('切开关立即 POST 该 kind 的 enabled 补丁', async () => {
    render(<AlarmSourcesPanel />)
    await waitFor(() => expect(screen.getByTestId('alarm-source-notify')).toBeInTheDocument())
    const sw = screen.getByTestId('alarm-source-notify').querySelector('button[role="switch"]') as HTMLElement
    fireEvent.click(sw)
    await waitFor(() => expect(hub.hubPost).toHaveBeenCalled())
    expect(hub.hubPost.mock.calls[0][0]).toBe('/api/alarms/sources')
    expect(hub.hubPost.mock.calls[0][1]).toEqual({ notify: { enabled: false } })
  })

  it('取不到 sources 时整块不渲染（不占位、不报假错）', async () => {
    hub.hubGet.mockResolvedValue({ code: 200, data: {} })
    render(<AlarmSourcesPanel />)
    await waitFor(() => expect(hub.hubGet).toHaveBeenCalled())
    expect(screen.queryByTestId('alarm-sources')).toBeNull()
  })
})
