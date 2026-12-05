/**
 * 分身行操作 —— 详情 / 热更新 / 编辑角色（3 条）
 * 锁：详情 GET 到 /api/subagent/<name>；热更新需确认后才 POST。
 * 另：**行内不再有离线包/构建**（2026-12-06 搬到带走包的「离线依赖与运行时」块，
 * 见 components/TakeawayOfflineDeps.test.tsx），也**不提供"执行"按钮**（真执行走 delegate）。
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

const api = vi.hoisted(() => ({ hubGet: vi.fn(), hubPost: vi.fn() }))
vi.mock('../components/ui', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  hubGet: api.hubGet,
  hubPost: api.hubPost,
}))

import SubagentRowActions from './SubagentRowActions'

afterEach(() => {
  cleanup()
  api.hubGet.mockReset()
  api.hubPost.mockReset()
})

describe('SubagentRowActions', () => {
  it('详情 GET /api/subagent/<name> 并上屏', async () => {
    api.hubGet.mockResolvedValue({ name: 'alice', status: 'running' })
    render(<SubagentRowActions name="alice" />)
    fireEvent.click(screen.getByRole('button', { name: '分身详情 alice' }))
    await waitFor(() => expect(api.hubGet).toHaveBeenCalledWith('/api/subagent/alice'))
    expect(await screen.findByText(/"name": "alice"/)).toBeTruthy()
  })

  it('热更新是两步：展开确认时不发请求', async () => {
    api.hubPost.mockResolvedValue({ ok: true })
    render(<SubagentRowActions name="alice" />)
    fireEvent.click(screen.getByRole('button', { name: '热更新 alice' }))
    expect(await screen.findByText(/热更新会重载该分身的配置/)).toBeTruthy()
    expect(api.hubPost).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: '确认热更新 alice' }))
    await waitFor(() => expect(api.hubPost).toHaveBeenCalledWith('/api/subagent/alice/reload', {}))
  })

  it('行内不再有离线包/构建（能力已搬进带走包，避免两处都能打）', () => {
    render(<SubagentRowActions name="alice" />)
    expect(screen.queryByRole('button', { name: '下载离线包 alice' })).toBeNull()
    expect(screen.queryByRole('button', { name: '构建离线包 alice' })).toBeNull()
    expect(screen.queryByLabelText('随包带运行时 alice')).toBeNull()
  })

  it('没有"执行"按钮（后端是占位骨架，真执行走 delegate）', () => {
    render(<SubagentRowActions name="alice" />)
    expect(screen.queryByRole('button', { name: /执行/ })).toBeNull()
  })
})
