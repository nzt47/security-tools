/**
 * 带走包的「离线依赖与运行时」块（2026-12-06 从分身行操作搬进来）
 * 锁：① 选离线包回调父组件（带走包构建时用它）；② 构建是 POST + 状态查 GET；
 * ③ 下载走 hubDownload（受保护路由，<a href> 会 401）；④ 勾「随包带运行时」透传 bundle_python。
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useState } from 'react'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

const api = vi.hoisted(() => ({ hubGet: vi.fn(), hubPost: vi.fn(), hubDownload: vi.fn() }))
vi.mock('@/pages/hub/components/ui', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  hubGet: api.hubGet,
  hubPost: api.hubPost,
  hubDownload: api.hubDownload,
}))

import TakeawayOfflineDeps from './TakeawayOfflineDeps'

afterEach(() => {
  cleanup()
  api.hubGet.mockReset()
  api.hubPost.mockReset()
  api.hubDownload.mockReset()
})

function renderDeps(props: Partial<Parameters<typeof TakeawayOfflineDeps>[0]> = {}) {
  const onChanged = vi.fn()
  render(
    <TakeawayOfflineDeps
      bundles={['alice', 'bob']}
      packs={[{ name: 'alice', bytes: 12 * 1024 * 1024, version: '1', runtime_embedded: true, wheelhouse_ready: true }]}
      onChanged={onChanged}
      {...props}
    />,
  )
  return { onChanged }
}

describe('TakeawayOfflineDeps', () => {
  it('父组件重渲染不会重新查状态（onChanged 身份变化不触发自激振荡）', async () => {
    api.hubGet.mockResolvedValue({ build: { status: 'done' } })
    function Wrapper() {
      const [, force] = useState(0)
      // 故意每次渲染都传**新的**函数：真实父组件早期就是这么写的（行内箭头）
      return (
        <div>
          <button type="button" onClick={() => force((n) => n + 1)}>重渲染</button>
          <TakeawayOfflineDeps bundles={['alice']} packs={[]} onChanged={() => {}} />
        </div>
      )
    }
    render(<Wrapper />)
    await waitFor(() => expect(api.hubGet).toHaveBeenCalledTimes(1))
    const btn = screen.getByRole('button', { name: '重渲染' })
    fireEvent.click(btn)
    fireEvent.click(btn)
    fireEvent.click(btn)
    await new Promise((r) => setTimeout(r, 30))
    expect(api.hubGet).toHaveBeenCalledTimes(1)
  })

  it('状态是 done 时只通知父组件一次（不随每次刷新重复）', async () => {
    api.hubGet.mockResolvedValue({ build: { status: 'done' } })
    const { onChanged } = renderDeps()
    await waitFor(() => expect(onChanged).toHaveBeenCalledTimes(1))
    fireEvent.click(screen.getByRole('button', { name: /刷新/ }))
    await waitFor(() => expect(api.hubGet).toHaveBeenCalledTimes(2))
    expect(onChanged).toHaveBeenCalledTimes(1)
  })

  it('构建：POST 到该分身的离线包构建接口（默认不带运行时）', async () => {
    api.hubGet.mockResolvedValue({ build: { status: 'idle' } })
    api.hubPost.mockResolvedValue({ ok: true, started: true, pid: 1 })
    renderDeps()
    fireEvent.click(screen.getByTestId('takeaway-offline-build'))
    await waitFor(() => expect(api.hubPost).toHaveBeenCalledWith(
      '/api/subagent/alice/offline_pack/build', { bundle_python: false }))
  })

  it('勾「随包带运行时」⇒ bundle_python=true', async () => {
    api.hubGet.mockResolvedValue({ build: { status: 'idle' } })
    api.hubPost.mockResolvedValue({ ok: true, started: true })
    renderDeps()
    fireEvent.click(screen.getByLabelText('随包带运行时（目标机免装 Python）'))
    fireEvent.click(screen.getByTestId('takeaway-offline-build'))
    await waitFor(() => expect(api.hubPost).toHaveBeenCalledWith(
      '/api/subagent/alice/offline_pack/build', { bundle_python: true }))
  })

  it('下载走 hubDownload（受保护路由，不用 <a href>）', async () => {
    api.hubGet.mockResolvedValue({ build: { status: 'idle' } })
    api.hubDownload.mockResolvedValue(undefined)
    renderDeps()
    fireEvent.click(screen.getByTestId('takeaway-offline-download'))
    await waitFor(() => expect(api.hubDownload).toHaveBeenCalledWith(
      '/api/subagent/alice/offline_pack', 'alice-offline-pack.tar.gz', expect.any(Function)))
  })

  it('取回期间连点只下载一次/显示进度/结束后才解锁并提示已交给浏览器', async () => {
    api.hubGet.mockResolvedValue({ build: { status: 'idle' } })
    let resolve!: () => void
    api.hubDownload.mockImplementation(() => new Promise<void>((r) => { resolve = r }))
    renderDeps()
    const btn = screen.getByTestId('takeaway-offline-download')
    fireEvent.click(btn)
    fireEvent.click(btn)
    expect(api.hubDownload).toHaveBeenCalledTimes(1)
    expect(btn).toBeDisabled()
    const onProgress = api.hubDownload.mock.calls[0][2] as (loaded: number, total: number | null) => void
    act(() => { onProgress(6 * 1024 * 1024, 12 * 1024 * 1024) })
    expect(await screen.findByTestId('takeaway-offline-downloading')).toHaveTextContent('50%')
    await act(async () => { resolve() })
    await waitFor(() => expect(screen.getByText(/已交给浏览器保存/)).toBeInTheDocument())
    expect(btn).not.toBeDisabled()
  })

  it('构建中显示阶段；完成时通知父组件刷新离线包列表', async () => {
    api.hubGet.mockResolvedValue({ build: { status: 'running', stage: '下载依赖' } })
    const { onChanged } = renderDeps()
    await waitFor(() => expect(api.hubGet).toHaveBeenCalledWith('/api/subagent/alice/offline_pack/build'))
    expect((await screen.findByText(/构建中/)).textContent).toContain('下载依赖')

    api.hubGet.mockResolvedValue({ build: { status: 'done' } })
    fireEvent.click(screen.getByRole('button', { name: /刷新/ }))
    await waitFor(() => expect(onChanged).toHaveBeenCalled())
  })
})
