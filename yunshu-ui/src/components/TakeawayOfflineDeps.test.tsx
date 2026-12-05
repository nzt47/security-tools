/**
 * 带走包的「离线依赖与运行时」块（2026-12-06 从分身行操作搬进来）
 * 锁：① 选离线包回调父组件（带走包构建时用它）；② 构建是 POST + 状态查 GET；
 * ③ 下载走 hubDownload（受保护路由，<a href> 会 401）；④ 勾「随包带运行时」透传 bundle_python。
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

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
  const onSelectPack = vi.fn()
  const onChanged = vi.fn()
  render(
    <TakeawayOfflineDeps
      bundles={['alice', 'bob']}
      packs={[{ name: 'alice', bytes: 12 * 1024 * 1024, version: '1', runtime_embedded: true, wheelhouse_ready: true }]}
      selectedPack=""
      onSelectPack={onSelectPack}
      onChanged={onChanged}
      {...props}
    />,
  )
  return { onSelectPack, onChanged }
}

describe('TakeawayOfflineDeps', () => {
  it('已构建离线包可选中（回调父组件）且显示体积/含运行时', async () => {
    api.hubGet.mockResolvedValue({ build: { status: 'idle' } })
    const { onSelectPack } = renderDeps()
    await waitFor(() => expect(api.hubGet).toHaveBeenCalled())
    const select = screen.getByTestId('takeaway-offline-pack-select') as HTMLSelectElement
    expect(select.textContent).toContain('含运行时')
    fireEvent.change(select, { target: { value: 'alice' } })
    expect(onSelectPack).toHaveBeenCalledWith('alice')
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
      '/api/subagent/alice/offline_pack', 'alice-offline-pack.tar.gz'))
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
