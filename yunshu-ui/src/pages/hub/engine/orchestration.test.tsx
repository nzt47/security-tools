/**
 * 语义与规划 —— 2 条端点 + 页面说明
 * 锁：语义层 GET + 覆盖层提交（非法 JSON 不发请求）；规划开关需确认。
 * 过程蒸馏已移到「能力获取 · 过程蒸馏」，不在本页测试。
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

const api = vi.hoisted(() => ({ hubGet: vi.fn(), hubPost: vi.fn() }))
vi.mock('../components/ui', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  hubGet: api.hubGet,
  hubPost: api.hubPost,
}))

import EngineOrchestration from './orchestration'

afterEach(() => {
  cleanup()
  api.hubGet.mockReset()
  api.hubPost.mockReset()
})

function gets() {
  api.hubGet.mockImplementation(async (url: string) => {
    if (url === '/api/orchestrator/semantic-config') {
      return { ok: true, config: { enabled: true, min_score: 0.45, top_k: 5 }, api_override: { top_k: 3 } }
    }
    return {}
  })
}

describe('EngineOrchestration', () => {
  it('语义层配置读取并显示当前生效值', async () => {
    gets()
    render(<EngineOrchestration />)
    await waitFor(() => expect(api.hubGet).toHaveBeenCalledWith('/api/orchestrator/semantic-config'))
    expect(await screen.findByText(/"min_score": 0.45/)).toBeTruthy()
  })

  it('覆盖层非法 JSON 不发请求', async () => {
    gets()
    render(<EngineOrchestration />)
    await screen.findByLabelText('语义层覆盖层 JSON')
    fireEvent.change(screen.getByLabelText('语义层覆盖层 JSON'), { target: { value: '{oops' } })
    fireEvent.click(screen.getByRole('button', { name: '提交语义层配置' }))
    expect(await screen.findByText(/不是合法 JSON/)).toBeTruthy()
    expect(api.hubPost).not.toHaveBeenCalled()
  })

  it('规划开关需确认后才 POST {enabled}', async () => {
    gets()
    api.hubPost.mockResolvedValue({ ok: true, planning_enabled: false })
    render(<EngineOrchestration />)
    await screen.findByLabelText('语义层覆盖层 JSON')

    const off = screen.getByRole('button', { name: '停用规划引擎' }) as HTMLButtonElement
    expect(off.disabled).toBe(true)
    fireEvent.click(screen.getByLabelText('确认切换规划引擎'))
    fireEvent.click(off)
    await waitFor(() => expect(api.hubPost).toHaveBeenCalledWith('/api/planning/toggle', { enabled: false }))
  })

  it('顶部说明写明：过程蒸馏已移到能力获取', async () => {
    gets()
    render(<EngineOrchestration />)
    const guide = await screen.findByTestId('orchestration-guide')
    expect(guide).toHaveTextContent('为什么留在「调度与开关」')
    expect(guide).toHaveTextContent('过程蒸馏已移到「能力获取 → 过程蒸馏」')
    fireEvent.click(screen.getByTestId('orchestration-guide-toggle'))
    expect(screen.queryByText(/操作指南/)).toBeNull()
    fireEvent.click(screen.getByTestId('orchestration-guide-toggle'))
    expect(await screen.findByText(/操作指南/)).toBeInTheDocument()
  })
})
