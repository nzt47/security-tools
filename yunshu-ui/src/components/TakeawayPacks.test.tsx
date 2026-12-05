/**
 * 带走包卡片契约（2026-12-05）
 * ------------------------------------------------------------------
 * 锁死四件事：
 *   ① 两张卡来自后端 `/api/takeaway/profiles`（前端不硬编码 full/clone 的文案与默认值）；
 *   ② 「构建」把当前勾选作为 body POST 到真实端点常量，并在提交后刷新状态；
 *   ③ 只有 done 才显示「下载」，且**走 hubDownload**（受保护路由，不能 <a href>）；
 *   ④ 后端不可用（500）时如实显示错误，不假装有包。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

const hub = vi.hoisted(() => ({
  hubGet: vi.fn(),
  hubPost: vi.fn(),
  hubDownload: vi.fn(),
}))
vi.mock('@/pages/hub/components/ui', () => ({
  hubGet: hub.hubGet,
  hubPost: hub.hubPost,
  hubDownload: hub.hubDownload,
  // ErrorBox 是 pages/hub 的薄封装；这里只要把 message 渲染出来即可（断言用）
  ErrorBox: ({ message }: { message: string }) => message,
}))

import TakeawayPacks from './TakeawayPacks'

const PROFILES = {
  ok: true,
  profiles: [
    {
      profile: 'full', label: '母体完整迁移', desc: '装完等价原机',
      options: ['include_env', 'with_audit'],
      defaults: { include_env: false, with_audit: true },
    },
    {
      profile: 'clone', label: '独立分身', desc: '能独立干活',
      options: ['include_env'], defaults: { include_env: true },
    },
  ],
}

beforeEach(() => {
  hub.hubGet.mockReset()
  hub.hubPost.mockReset()
  hub.hubDownload.mockReset()
  hub.hubGet.mockImplementation(async (url: string) => {
    if (url === '/api/takeaway/profiles') return PROFILES
    return { status: 'idle' }
  })
  hub.hubPost.mockResolvedValue({ ok: true, status: 'running' })
  hub.hubDownload.mockResolvedValue(undefined)
})
afterEach(cleanup)

describe('TakeawayPacks', () => {
  it('两张卡来自后端；构建把勾选作为 body 提交并刷新', async () => {
    render(<TakeawayPacks />)
    await waitFor(() => expect(screen.getByTestId('takeaway-card-full')).toBeInTheDocument())
    expect(screen.getByTestId('takeaway-card-clone')).toBeInTheDocument()

    fireEvent.click(screen.getByTestId('takeaway-build-full'))
    await waitFor(() => expect(hub.hubPost).toHaveBeenCalledWith(
      '/api/takeaway/full/build', expect.objectContaining({ with_audit: true, include_env: false }),
    ))
    // 提交后要刷新状态（不是等 5 秒轮询）
    await waitFor(() => expect(hub.hubGet).toHaveBeenCalledWith('/api/takeaway/full/status'))
  })

  it('done 才显示下载，且走 hubDownload（带令牌）', async () => {
    hub.hubGet.mockImplementation(async (url: string) => {
      if (url === '/api/takeaway/profiles') return PROFILES
      if (url.includes('/clone/status')) {
        return { status: 'done', artifact_name: 'clone-x.tar.gz', size_bytes: 16 * 1024 * 1024 }
      }
      return { status: 'idle' }
    })
    render(<TakeawayPacks />)
    await waitFor(() => expect(screen.getByTestId('takeaway-status-clone')).toHaveTextContent('已生成'))
    fireEvent.click(screen.getByTestId('takeaway-download-clone'))
    await waitFor(() => expect(hub.hubDownload).toHaveBeenCalledWith(
      '/api/takeaway/clone/download', 'yunshu-clone-takeaway.tar.gz',
    ))
  })

  it('后端不可用时如实报错', async () => {
    hub.hubGet.mockRejectedValue(new Error('HTTP 500'))
    render(<TakeawayPacks />)
    await waitFor(() => expect(screen.getByText(/读取带走包类型失败/)).toBeInTheDocument())
  })
})
