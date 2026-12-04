/**
 * 分身行操作 —— 详情 / 热更新 / 离线包（3 条）
 * 锁：详情 GET 到 /api/subagent/<name>；热更新需确认后才 POST；离线包是下载链接。
 * 另：**不提供"执行"按钮**（后端是占位骨架，真执行走 delegate）。
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

const api = vi.hoisted(() => ({ hubGet: vi.fn(), hubPost: vi.fn(), hubDownload: vi.fn() }))
vi.mock('../components/ui', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  hubGet: api.hubGet,
  hubPost: api.hubPost,
  hubDownload: api.hubDownload,
}))

import SubagentRowActions from './SubagentRowActions'

afterEach(() => {
  cleanup()
  api.hubGet.mockReset()
  api.hubPost.mockReset()
  api.hubDownload.mockReset()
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

  it('离线包下载走带鉴权的 hubDownload（不是 <a href>：浏览器不带 Authorization 会 401）', async () => {
    api.hubDownload.mockResolvedValue(undefined)
    render(<SubagentRowActions name="alice" />)
    // 不许再出现裸链接（那种点法在受保护路由上必然 401「需要权限」）
    expect(screen.queryByRole('link', { name: '下载离线包 alice' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '下载离线包 alice' }))
    await waitFor(() => expect(api.hubDownload).toHaveBeenCalledWith(
      '/api/subagent/alice/offline_pack', 'alice.tar.gz'))
    expect(api.hubGet).not.toHaveBeenCalled()
  })

  it('没有"执行"按钮（后端是占位骨架，真执行走 delegate）', () => {
    render(<SubagentRowActions name="alice" />)
    expect(screen.queryByRole('button', { name: /执行/ })).toBeNull()
  })
  it('一键构建：POST 提交，再点一次只查状态不重复提交', async () => {
    api.hubPost.mockResolvedValue({ ok: true, started: true, pid: 1 })
    api.hubGet.mockResolvedValue({ build: { status: 'running', detail: 'pip 下载中' }, pack: { available: false } })
    render(<SubagentRowActions name="alice" />)
    fireEvent.click(screen.getByRole('button', { name: '构建离线包 alice' }))
    await waitFor(() => expect(api.hubPost).toHaveBeenCalledWith(
      '/api/subagent/alice/offline_pack/build', { bundle_python: false }))
    expect((await screen.findByTestId('offline-pack-build-msg')).textContent).toContain('已提交')

    api.hubPost.mockClear()
    fireEvent.click(screen.getByRole('button', { name: '构建离线包 alice' }))
    await waitFor(() => expect(api.hubGet).toHaveBeenCalledWith('/api/subagent/alice/offline_pack/build'))
    expect(api.hubPost).not.toHaveBeenCalled()
    await waitFor(() => expect(screen.getByTestId('offline-pack-build-msg').textContent).toContain('构建中'))
  })

  it('构建前勾选「随包带运行时」⇒ bundle_python=true（不再固定 false）', async () => {
    api.hubPost.mockResolvedValue({ ok: true, started: true, pid: 2 })
    render(<SubagentRowActions name="alice" />)
    fireEvent.click(screen.getByLabelText('随包带运行时 alice'))
    fireEvent.click(screen.getByRole('button', { name: '构建离线包 alice' }))
    await waitFor(() => expect(api.hubPost).toHaveBeenCalledWith(
      '/api/subagent/alice/offline_pack/build', { bundle_python: true }))
  })

  it('「随包带运行时」：标签自带说明，悬停气泡给出代价与适用平台', () => {
    vi.useFakeTimers()
    render(<SubagentRowActions name="alice" />)
    expect(screen.getByText('随包带运行时（目标机免装 Python）')).toBeTruthy()
    fireEvent.mouseEnter(screen.getByText('随包带运行时（目标机免装 Python）').closest('label') as HTMLElement)
    act(() => { vi.advanceTimersByTime(250) })
    const tip = screen.getByRole('tooltip').textContent ?? ''
    expect(tip).toContain('12 MB')
    expect(tip).toContain('Windows x64')
    vi.useRealTimers()
  })

  it('构建中显示阶段；取消走 cancel 端点并回到可重提', async () => {
    api.hubPost.mockResolvedValueOnce({ ok: true, started: true, pid: 3 })
    api.hubGet.mockResolvedValue({ build: { status: 'running', stage: '打包' }, pack: { available: false } })
    render(<SubagentRowActions name="alice" />)
    fireEvent.click(screen.getByRole('button', { name: '构建离线包 alice' }))
    await waitFor(() => expect(api.hubPost).toHaveBeenCalled())
    // 再点一次「构建中」只想查状态，不重复提交
    fireEvent.click(screen.getByRole('button', { name: '构建离线包 alice' }))
    await waitFor(() => expect(screen.getByTestId('offline-pack-build-msg').textContent).toContain('打包'))

    api.hubPost.mockResolvedValueOnce({ ok: true, build: { status: 'cancelled' } })
    fireEvent.click(screen.getByRole('button', { name: '取消构建 alice' }))
    await waitFor(() => expect(api.hubPost).toHaveBeenLastCalledWith(
      '/api/subagent/alice/offline_pack/build/cancel', {}))
    expect((await screen.findByTestId('offline-pack-build-msg')).textContent).toContain('已取消')
    expect(screen.queryByRole('button', { name: '取消构建 alice' })).toBeNull()
  })

  it('完成后把包清单摘要（版本/wheels/自检）上屏', async () => {
    api.hubPost.mockResolvedValueOnce({ ok: true, started: true, pid: 4 })
    api.hubGet.mockResolvedValue({
      build: { status: 'done', manifest: { version: '1', wheels: 7, verify_status: 'ok', missing: [] } },
      pack: { available: true },
    })
    render(<SubagentRowActions name="alice" />)
    fireEvent.click(screen.getByRole('button', { name: '构建离线包 alice' }))
    await waitFor(() => expect(api.hubPost).toHaveBeenCalled())
    fireEvent.click(screen.getByRole('button', { name: '构建离线包 alice' }))
    await waitFor(() => expect(screen.getByTestId('offline-pack-build-msg').textContent).toContain('已生成'))
    expect(screen.getByTestId('offline-pack-version').textContent).toContain('v1')
    expect(screen.getByTestId('offline-pack-version').textContent).toContain('7 wheels')
  })
})
