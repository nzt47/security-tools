/**
 * 带走包卡片 + 内容目录表契约（2026-12-05）
 * ------------------------------------------------------------------
 * 锁死五件事：
 *   ① 两张卡来自后端 /api/takeaway/profiles，目录来自 /api/takeaway/catalog
 *      —— 前端**不手写清单**，行数/文案/体积都跟后端下发的一致；
 *   ② 表格按组渲染：条目 / 分组 / 体积 / 必须或可选 / full 默认 / clone 默认；
 *   ③ 必须项的复选框禁用（前端不可取消；后端还会 409）；
 *   ④ 勾选结果按 **完整 items 映射**提交（不是布尔开关），未勾的条目为 false；
 *   ⑤ 只有 done 才显示下载，且走 hubDownload（受保护路由，不能 <a href>）。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'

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

const MB = 1024 * 1024

const PROFILES = {
  ok: true,
  profiles: [
    { profile: 'full', label: '母体完整迁移', desc: '装完等价原机', options: [], defaults: {} },
    { profile: 'clone', label: '独立分身', desc: '能独立干活', options: [], defaults: {} },
  ],
}

function item(over: Record<string, unknown>) {
  return {
    group_label: '代码与启动', source: 'tracked', risk: '',
    required: false, default_full: false, default_clone: false,
    secret: false, large: false, notes: '', globs: [], files: 10, bytes: 1024,
    size_text: '1.0 KB', available: true, size_state: 'ok',
    ...over,
  }
}

const CATALOG = {
  ok: true,
  complete: true,
  measuring: false,
  groups: [
    { id: 'code', label: '代码与启动' },
    { id: 'history', label: '会话与记忆' },
    { id: 'ops', label: '审计与观测' },
    { id: 'env', label: '环境与密钥' },
  ],
  items: [
    item({ id: 'code_backend', label: '后端与插件代码', group: 'code', required: true,
      default_full: true, default_clone: true, bytes: 17 * MB, files: 900, size_text: '17.0 MB',
      notes: '工作台的业务逻辑' }),
    item({ id: 'sessions', label: '会话历史', group: 'history', default_full: true,
      bytes: 11 * MB, files: 400, size_text: '11.0 MB' }),
    item({ id: 'audit', label: '审计链', group: 'ops', default_full: true, risk: 'secret',
      secret: true, bytes: 103 * MB, files: 16, size_text: '103.5 MB' }),
    item({ id: 'env', label: '环境变量（.env，明文密钥）', group: 'env', risk: 'secret',
      secret: true, default_clone: true, bytes: 38 * 1024, files: 1, size_text: '38 KB',
      notes: '含 .env 明文' }),
  ],
  profiles: {
    full: { items: ['code_backend', 'sessions', 'audit'], total_bytes: 131 * MB,
      total_text: '131.0 MB', complete: true, has_secret: true },
    clone: { items: ['code_backend', 'env'], total_bytes: 17 * MB,
      total_text: '17.0 MB', complete: true, has_secret: true },
  },
}

beforeEach(() => {
  hub.hubGet.mockReset()
  hub.hubPost.mockReset()
  hub.hubDownload.mockReset()
  hub.hubGet.mockImplementation(async (url: string) => {
    if (url === '/api/takeaway/profiles') return PROFILES
    if (url === '/api/takeaway/catalog') return CATALOG
    return { status: 'idle' }
  })
  hub.hubPost.mockResolvedValue({ ok: true, status: 'running' })
  hub.hubDownload.mockResolvedValue(undefined)
})
afterEach(cleanup)

describe('TakeawayPacks 内容目录表', () => {
  it('两张卡都在，目录表按后端下发的条目渲染（体积/必须/含密钥都上屏）', async () => {
    render(<TakeawayPacks />)
    await waitFor(() => expect(screen.getByTestId('takeaway-card-full')).toBeInTheDocument())
    expect(screen.getByTestId('takeaway-card-clone')).toBeInTheDocument()

    // 后端下发的每个条目都有一行（两张卡各一份）
    await waitFor(() => expect(screen.getByTestId('takeaway-row-full-code_backend')).toBeInTheDocument())
    expect(screen.getByTestId('takeaway-row-full-sessions')).toBeInTheDocument()
    expect(screen.getByTestId('takeaway-row-clone-env')).toBeInTheDocument()

    // 体积是实测值上屏，不是"—"
    expect(screen.getAllByText('103.5 MB').length).toBeGreaterThan(0)
    // 必须项 / 含密钥 都有徽章
    expect(screen.getAllByText('必须').length).toBeGreaterThan(0)
    expect(screen.getAllByText('含密钥').length).toBeGreaterThan(0)
    // 已选合计（full 默认 3 项）与"含 .env 明文"（clone 默认带 env）
    expect(screen.getByTestId('takeaway-total-full')).toHaveTextContent('已选 3 项')
    expect(screen.getAllByText('含 .env 明文').length).toBeGreaterThan(0)
  })

  it('必须项的复选框禁用（前端不可取消）', async () => {
    render(<TakeawayPacks />)
    await waitFor(() => expect(screen.getByTestId('takeaway-row-full-code_backend')).toBeInTheDocument())
    const fullCard = screen.getByTestId('takeaway-card-full')
    const required = within(fullCard).getByRole('checkbox', { name: /后端与插件代码/ })
    expect(required).toBeDisabled()
    const optional = within(fullCard).getByRole('checkbox', { name: /会话历史/ })
    expect(optional).not.toBeDisabled()
  })

  it('勾选结果按完整 items 映射提交（未勾的条目为 false）', async () => {
    render(<TakeawayPacks />)
    await waitFor(() => expect(screen.getByTestId('takeaway-row-full-sessions')).toBeInTheDocument())
    // 取消「会话历史」
    fireEvent.click(within(screen.getByTestId('takeaway-card-full'))
      .getByRole('checkbox', { name: /会话历史/ }))
    // 合计随勾选实时下降
    await waitFor(() => expect(screen.getByTestId('takeaway-total-full')).toHaveTextContent('已选 2 项'))
    fireEvent.click(screen.getByTestId('takeaway-build-full'))
    await waitFor(() => expect(hub.hubPost).toHaveBeenCalledWith(
      '/api/takeaway/full/build',
      { items: { code_backend: true, sessions: false, audit: true, env: false } },
    ))
    // 提交后要刷新状态（不是等 5 秒轮询）
    await waitFor(() => expect(hub.hubGet).toHaveBeenCalledWith('/api/takeaway/full/status'))
  })

  it('clone 默认带 .env（轮换令牌），与 full 的默认集不同', async () => {
    render(<TakeawayPacks />)
    await waitFor(() => expect(screen.getByTestId('takeaway-row-clone-env')).toBeInTheDocument())
    const cloneEnv = within(screen.getByTestId('takeaway-card-clone'))
      .getByRole('checkbox', { name: /环境变量/ })
    expect(cloneEnv).toBeChecked()
    fireEvent.click(screen.getByTestId('takeaway-build-clone'))
    await waitFor(() => expect(hub.hubPost).toHaveBeenCalledWith(
      '/api/takeaway/clone/build',
      { items: { code_backend: true, sessions: false, audit: false, env: true } },
    ))
  })

  it('done 才显示下载，且走 hubDownload（带令牌）', async () => {
    hub.hubGet.mockImplementation(async (url: string) => {
      if (url === '/api/takeaway/profiles') return PROFILES
      if (url === '/api/takeaway/catalog') return CATALOG
      if (url.includes('/clone/status')) {
        return { status: 'done', artifact_name: 'clone-x.tar.gz', size_bytes: 16 * MB }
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
