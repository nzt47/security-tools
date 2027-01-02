/**
 * 带走包：内容目录表（两种包合并成一张表）+ 构建/下载契约（2026-12-06）
 * ------------------------------------------------------------------
 * 锁死六件事：
 *   ① 目录只有**一张表**（24 行），不再按 profile 画两张 —— 两张表的条目完全一样，
 *      差别只在"默认勾哪些"，重复渲染 48 行是噪音；
 *   ② 表里两列勾选（母体完整迁移 / 分身包），初始值来自后端 profiles[*].items；
 *   ③ 必须项两列都禁用（前端不可取消；后端还会 409）；
 *   ④ 勾选结果按**完整 items 映射**提交（每条都给布尔值），且与另一个 profile 互不影响；
 *   ⑤ 与默认不同时行内标「已改」（让用户知道自己改过什么）；
 *   ⑥ 只有 done 才显示下载，且走 hubDownload（受保护路由，不能 <a href>）。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'

const hub = vi.hoisted(() => ({
  hubGet: vi.fn(),
  hubPost: vi.fn(),
  hubDownload: vi.fn(),
}))
vi.mock('@/pages/hub/components/ui', () => ({
  hubGet: hub.hubGet,
  hubPost: hub.hubPost,
  hubDownload: hub.hubDownload,
  ErrorBox: ({ message }: { message: string }) => message,
}))

import TakeawayPacks from './TakeawayPacks'

const MB = 1024 * 1024

const PROFILES = {
  ok: true,
  profiles: [
    { profile: 'full', label: '母体完整迁移', desc: '装完等价原机', options: [], defaults: {} },
    { profile: 'clone', label: '分身包', desc: '能独立干活', options: [], defaults: {} },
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
  // 【2026-12-09】新增提醒（后端 routes_takeaway._takeaway_alerts）：默认"没有新增待处置"
  alerts: {
    data_top_level: { ok: true, new_count: 0, unclassified: [], hint: '' },
    dependencies: { stale: false, missing: [], pack: 'repo', built_at: '2026-12-06T20:32:00+08:00' },
  },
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

describe('TakeawayPacks 合并目录表', () => {
  it('只有一张表（每条目一行），两列勾选按后端默认集初始化为勾/不勾', async () => {
    render(<TakeawayPacks />)
    await waitFor(() => expect(screen.getByTestId('takeaway-row-code_backend')).toBeInTheDocument())

    // 一张表 = 4 行；不再有两张 24 行的表
    expect(screen.getAllByTestId(/^takeaway-row-/).length).toBe(4)
    const table = screen.getByTestId('takeaway-catalog')
    const headers = [...table.querySelectorAll('th')].map((th) => th.textContent || '')
    expect(headers.join('|')).toContain('母体完整迁移')
    expect(headers.join('|')).toContain('分身包')

    // full 默认：code_backend/sessions/audit 勾，env 不勾
    expect(screen.getByTestId('takeaway-pick-full-code_backend')).toBeChecked()
    expect(screen.getByTestId('takeaway-pick-full-sessions')).toBeChecked()
    expect(screen.getByTestId('takeaway-pick-full-env')).not.toBeChecked()
    // clone 默认：code_backend/env 勾，sessions/audit 不勾
    expect(screen.getByTestId('takeaway-pick-clone-code_backend')).toBeChecked()
    expect(screen.getByTestId('takeaway-pick-clone-env')).toBeChecked()
    expect(screen.getByTestId('takeaway-pick-clone-sessions')).not.toBeChecked()

    // 体积/徽章上屏；两个 profile 的合计各自独立
    expect(screen.getByText('103.5 MB')).toBeInTheDocument()
    expect(screen.getAllByText('必须').length).toBeGreaterThan(0)
    expect(screen.getAllByText('含密钥').length).toBeGreaterThan(0)
    expect(screen.getByTestId('takeaway-total-full')).toHaveTextContent('已选 3 项')
    expect(screen.getByTestId('takeaway-total-clone')).toHaveTextContent('已选 2 项')
    // 【2026-12-09】合计必须写明「未压缩」：它和 tar.gz 的差就是 gzip 压缩率，
    // Owner 曾按它对比产物大小以为算错（full 973.9 MB 原始 → 529.5 MB 压缩包）。
    expect(screen.getByTestId('takeaway-card-full')).toHaveTextContent('默认集约 131.0 MB（未压缩）')
  })

  it('新增提醒：没有新增时是绿标，并写清「新开发之后新增会怎么处理」四条', async () => {
    render(<TakeawayPacks />)
    await waitFor(() => expect(screen.getByTestId('takeaway-alerts')).toBeInTheDocument())
    const card = screen.getByTestId('takeaway-alerts')
    expect(card).toHaveTextContent('没有新增待处置')
    expect(card).toHaveTextContent('data/ 新增未归类：0 个')
    expect(card).toHaveTextContent('离线依赖：新鲜')
    // 四条口径必须都在（这是 Owner 要的"说明"）
    expect(card).toHaveTextContent('自动计入该条目')
    expect(card).toHaveTextContent('DATA_NEVER')
    expect(card).toHaveTextContent('requirements 新鲜度闸')
    expect(card).toHaveTextContent('takeaway_catalog.ITEMS')
  })

  it('新增提醒：有未归类 data 顶层名 + 依赖过期时给红标与明细', async () => {
    hub.hubGet.mockImplementation(async (url: string) => {
      if (url === '/api/takeaway/profiles') return PROFILES
      if (url === '/api/takeaway/catalog') {
        return {
          ...CATALOG,
          alerts: {
            data_top_level: { ok: false, new_count: 2, unclassified: ['newdir_a', 'newdir_b'], hint: 'x' },
            dependencies: { stale: true, missing: ['newpkg'], pack: 'repo', built_at: '2026-12-06T20:32:00+08:00' },
          },
        }
      }
      return { status: 'idle' }
    })
    render(<TakeawayPacks />)
    await waitFor(() => expect(screen.getByTestId('takeaway-alert-data-top-detail')).toBeInTheDocument())
    expect(screen.getByTestId('takeaway-alerts')).toHaveTextContent('有 2 处要处置')
    expect(screen.getByTestId('takeaway-alert-data-top-detail')).toHaveTextContent('newdir_a')
    expect(screen.getByTestId('takeaway-alert-deps-detail')).toHaveTextContent('newpkg')
  })


  it('新增提醒：一键到底启动后台任务，轮询进度并在完成时给结果', async () => {
    let statusCalls = 0
    hub.hubGet.mockImplementation(async (url: string) => {
      if (url === '/api/takeaway/profiles') return PROFILES
      if (url === '/api/takeaway/new/autopilot/status') {
        statusCalls += 1
        if (statusCalls === 1) {
          return { status: 'running', stage: 'build_full', detail: '重建 full 包', pid: 99,
            log_tail: '[autopilot] build_full：重建 full 包' }
        }
        return { status: 'done', stage: 'done', detail: '完成：full、clone',
          artifacts: { full: 'full-x.tar.gz', clone: 'clone-x.tar.gz' } }
      }
      if (url === '/api/takeaway/catalog') {
        return {
          ...CATALOG,
          alerts: {
            data_top_level: {
              ok: false, new_count: 2, unclassified: ['tmp_logs', 'biz_new'], hint: 'x',
              rows: [
                { name: 'tmp_logs', files: 2, bytes: 2048, has_code: false, suggestion: 'noise' },
                { name: 'biz_new', files: 3, bytes: 4096, has_code: false, suggestion: 'baseline' },
              ],
              actionable: 2, owner_count: 0,
            },
            dependencies: { stale: false, missing: [], pack: 'repo', built_at: null },
          },
        }
      }
      return { status: 'idle' }
    })
    hub.hubPost.mockResolvedValueOnce({ status: 'running', stage: 'starting', pid: 99 })
    render(<TakeawayPacks />)
    await waitFor(() => expect(screen.getByTestId('takeaway-apply-open')).toBeInTheDocument())
    expect(screen.getByTestId('takeaway-apply-open')).toHaveTextContent('一键归类并重建（2）')
    fireEvent.click(screen.getByTestId('takeaway-apply-open'))
    await waitFor(() => expect(screen.getByText('开始一键到底')).toBeInTheDocument())
    fireEvent.click(screen.getByText('开始一键到底'))
    await waitFor(() => expect(hub.hubPost).toHaveBeenCalledWith('/api/takeaway/new/autopilot',
      { profiles: ['full', 'clone'] }))
    await waitFor(() => expect(screen.getByTestId('takeaway-autopilot-progress'))
      .toHaveTextContent('重建母体完整迁移'), { timeout: 3000 })
    await waitFor(() => expect(screen.getByTestId('takeaway-apply-result'))
      .toHaveTextContent('一键到底完成'), { timeout: 5000 })
    expect(screen.getByTestId('takeaway-apply-result')).toHaveTextContent('full-x.tar.gz')
  })

  it('没有新增时也显示「重建两种带走包」，一键入口不会消失', async () => {
    render(<TakeawayPacks />)
    await waitFor(() => expect(screen.getByTestId('takeaway-apply-open')).toBeInTheDocument())
    expect(screen.getByTestId('takeaway-apply-open')).toHaveTextContent('重建两种带走包')
    expect(screen.getByTestId('takeaway-apply-open')).not.toBeDisabled()
  })

  it('ask_owner：点名并给「纳入基线 / 永不带走」两个人工处置', async () => {
    hub.hubGet.mockImplementation(async (url: string) => {
      if (url === '/api/takeaway/profiles') return PROFILES
      if (url === '/api/takeaway/catalog') {
        return {
          ...CATALOG,
          alerts: {
            data_top_level: {
              ok: false, new_count: 1, unclassified: ['code_x'], hint: 'x',
              rows: [{ name: 'code_x', files: 1, bytes: 100, has_code: true, suggestion: 'ask_owner' }],
              actionable: 0, owner_count: 1,
            },
            dependencies: { stale: false, missing: [], pack: 'repo', built_at: null },
          },
        }
      }
      return { status: 'idle' }
    })
    hub.hubPost.mockResolvedValueOnce({ ok: true, baseline: ['code_x'], data_never: [] })
    render(<TakeawayPacks />)
    await waitFor(() => expect(screen.getByTestId('takeaway-owner-actions')).toBeInTheDocument())
    expect(screen.getByTestId('takeaway-apply-open')).toHaveTextContent('先处理 1 个待拍板')
    expect(screen.getByTestId('takeaway-apply-open')).toBeDisabled()
    fireEvent.click(screen.getByTestId('takeaway-decide-baseline-code_x'))
    await waitFor(() => expect(hub.hubPost).toHaveBeenCalledWith('/api/takeaway/new/decide',
      { name: 'code_x', decision: 'baseline' }))
    await waitFor(() => expect(screen.getByTestId('takeaway-apply-result'))
      .toHaveTextContent('纳入顶层基线'))
  })
  it('布局：离线包构建在内容目录上面；目录可折叠；母体样本身份不折叠', async () => {
    render(<TakeawayPacks />)
    await waitFor(() => expect(screen.getByTestId('takeaway-row-code_backend')).toBeInTheDocument())
    const offline = screen.getByTestId('takeaway-offline-deps')
    const catalog = screen.getByTestId('takeaway-catalog')
    expect(offline.compareDocumentPosition(catalog) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    // 母体卡的分身身份样本必须直接可见，不再藏在 <details> 里
    const full = screen.getByTestId('takeaway-card-full')
    expect(within(full).getByTestId('takeaway-bundle-full-row')).toBeInTheDocument()
    expect(within(full).getByTestId('takeaway-bundle-full')).toBeInTheDocument()
    expect(within(full).queryByTestId('takeaway-bundle-full-fold')).toBeNull()
    // 收起目录 → 表消失、摘要留下；再展开 → 表回来
    fireEvent.click(screen.getByTestId('takeaway-catalog-toggle'))
    expect(screen.queryByTestId('takeaway-row-code_backend')).toBeNull()
    expect(screen.getByTestId('takeaway-catalog-collapsed-summary')).toHaveTextContent('母体已选 3 项')
    fireEvent.click(screen.getByTestId('takeaway-catalog-toggle'))
    expect(screen.getByTestId('takeaway-row-code_backend')).toBeInTheDocument()
  })
  it('clone 卡写明「离线包默认带」的原因与代价（2026-12-09 口径修正）', async () => {
    render(<TakeawayPacks />)
    await waitFor(() => expect(screen.getByTestId('takeaway-clone-offline-note')).toBeInTheDocument())
    const note = screen.getByTestId('takeaway-clone-offline-note')
    expect(note).toHaveTextContent('默认带')
    expect(note).toHaveTextContent('460 MB')
    // 口径：端口固定 ⇒ 分身不在母体机器上跑 ⇒ 必须自带依赖
    expect(note).toHaveTextContent('5678')
    // full 卡不写这句（母体默认就是带的）
    const fullCard = screen.getByTestId('takeaway-card-full')
    expect(within(fullCard).queryByTestId('takeaway-clone-offline-note')).toBeNull()
  })

  it('data/ 兜底条目量出 0 时注明「无未归类文件」（不是统计坏了）', async () => {
    const withRest = {
      ...CATALOG,
      items: [
        ...CATALOG.items,
        item({ id: 'data_rest', label: '其余运行期状态（data/ 兜底）', group: 'history',
          default_full: true, bytes: 0, files: 0, size_text: '0 B',
          notes: '兜底条目：只接没被任何条目认领的 data/ 文件' }),
      ],
    }
    hub.hubGet.mockImplementation(async (url: string) => {
      if (url === '/api/takeaway/profiles') return PROFILES
      if (url === '/api/takeaway/catalog') return withRest
      return { status: 'idle' }
    })
    render(<TakeawayPacks />)
    await waitFor(() => expect(screen.getByTestId('takeaway-datarest-empty')).toBeInTheDocument())
    expect(screen.getByTestId('takeaway-datarest-empty')).toHaveTextContent('无未归类文件')
  })

  it('离线依赖构建在内容目录上面：有一行来源 + 展开/收起按钮', async () => {
    render(<TakeawayPacks />)
    await waitFor(() => expect(screen.getByTestId('takeaway-offline-source')).toBeInTheDocument())
    expect(screen.queryByTestId('takeaway-identity')).toBeNull()
    expect(screen.getByTestId('takeaway-offline-source')).toHaveTextContent('离线依赖（构建 / 管理）')
    // 没有已构建离线包时自动展开构建区（否则用户不知道要先生成包）
    expect(screen.getByTestId('takeaway-offline-source')).toHaveTextContent('尚无已构建离线包')
    expect(await screen.findByTestId('takeaway-offline-build')).toBeInTheDocument()
  })

  it('分身身份只在 clone 卡里（full 不再共用）', async () => {
    render(<TakeawayPacks />)
    await waitFor(() => expect(screen.getByTestId('takeaway-card-clone')).toBeInTheDocument())
    const cloneCard = screen.getByTestId('takeaway-card-clone')
    const fullCard = screen.getByTestId('takeaway-card-full')
    expect(within(cloneCard).getByTestId('takeaway-bundle-select')).toBeInTheDocument()
    expect(within(fullCard).queryByTestId('takeaway-bundle-select')).toBeNull()
  })

  it('必须项两列都禁用（前端不可取消）', async () => {
    render(<TakeawayPacks />)
    await waitFor(() => expect(screen.getByTestId('takeaway-row-code_backend')).toBeInTheDocument())
    expect(screen.getByTestId('takeaway-pick-full-code_backend')).toBeDisabled()
    expect(screen.getByTestId('takeaway-pick-clone-code_backend')).toBeDisabled()
    expect(screen.getByTestId('takeaway-pick-full-sessions')).not.toBeDisabled()
  })

  it('取消 full 的一行只影响 full，并标「已改」；提交完整 items 映射', async () => {
    render(<TakeawayPacks />)
    await waitFor(() => expect(screen.getByTestId('takeaway-row-sessions')).toBeInTheDocument())
    fireEvent.click(screen.getByTestId('takeaway-pick-full-sessions'))
    await waitFor(() => expect(screen.getByTestId('takeaway-total-full')).toHaveTextContent('已选 2 项'))
    // 只影响 full：clone 本来就不带它，仍不勾
    expect(screen.getByTestId('takeaway-pick-clone-sessions')).not.toBeChecked()
    // 改过的行标「已改」
    const row = screen.getByTestId('takeaway-row-sessions')
    expect(within(row).getAllByText('已改').length).toBe(1)

    fireEvent.click(screen.getByTestId('takeaway-build-full'))
    await waitFor(() => expect(hub.hubPost).toHaveBeenCalledWith(
      '/api/takeaway/full/build',
      { items: { code_backend: true, sessions: false, audit: true, env: false } },
    ))
    await waitFor(() => expect(hub.hubGet).toHaveBeenCalledWith('/api/takeaway/full/status'))
  })

  it('clone 默认带 .env（轮换令牌），与 full 默认不同源', async () => {
    render(<TakeawayPacks />)
    await waitFor(() => expect(screen.getByTestId('takeaway-row-env')).toBeInTheDocument())
    expect(screen.getByTestId('takeaway-pick-clone-env')).toBeChecked()
    expect(screen.getByTestId('takeaway-pick-full-env')).not.toBeChecked()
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
        return {
          status: 'done', artifact_name: 'clone-x.tar.gz', size_bytes: 16 * MB,
          // 【2026-12-09】产物 manifest 摘要：项数/原始体积/含不含离线包（后端 artifact() 附带）
          manifest: { included_count: 14, raw_bytes: 518.1 * MB, contains_offline: true },
        }
      }
      return { status: 'idle' }
    })
    render(<TakeawayPacks />)
    await waitFor(() => expect(screen.getByTestId('takeaway-status-clone')).toHaveTextContent('已生成'))
    // 产物大小标明「压缩后」；勾选原始体积要能对上「已选 · 约 …」那一行
    const cloneCard = screen.getByTestId('takeaway-card-clone')
    expect(cloneCard).toHaveTextContent('压缩后 16.0 MB')
    // 「已生成」要能自己解释体积差：包内多少项 / 原始多大 / 含不含离线包
    expect(screen.getByTestId('takeaway-manifest-clone')).toHaveTextContent('包内 14 项')
    expect(screen.getByTestId('takeaway-manifest-clone')).toHaveTextContent('含离线包')
    fireEvent.click(screen.getByTestId('takeaway-download-clone'))
    await waitFor(() => expect(hub.hubDownload).toHaveBeenCalledWith(
      '/api/takeaway/clone/download', 'yunshu-clone-takeaway.tar.gz', expect.any(Function),
    ))
  })

  it('下载取回期间：按钮立即禁用并显示进度，连点只触发一次下载，完成后提示并解锁', async () => {
    hub.hubGet.mockImplementation(async (url: string) => {
      if (url === '/api/takeaway/profiles') return PROFILES
      if (url === '/api/takeaway/catalog') return CATALOG
      if (url.includes('/clone/status')) {
        return { status: 'done', artifact_name: 'clone-x.tar.gz', size_bytes: 16 * MB }
      }
      return { status: 'idle' }
    })
    let resolve!: () => void
    hub.hubDownload.mockImplementation(() => new Promise<void>((r) => { resolve = r }))
    render(<TakeawayPacks />)
    await waitFor(() => expect(screen.getByTestId('takeaway-status-clone')).toHaveTextContent('已生成'))
    const btn = screen.getByTestId('takeaway-download-clone')
    fireEvent.click(btn)
    fireEvent.click(btn)
    expect(hub.hubDownload).toHaveBeenCalledTimes(1)
    expect(btn).toBeDisabled()
    expect(btn).toHaveTextContent('下载中')
    const onProgress = hub.hubDownload.mock.calls[0][2] as (loaded: number, total: number | null) => void
    expect(screen.getByTestId('takeaway-downloading-clone')).toHaveTextContent('16.0 MB（0%）')
    act(() => { onProgress(8 * MB, 16 * MB) })
    expect(screen.getByTestId('takeaway-downloading-clone')).toHaveTextContent('8.0 MB / 16.0 MB（50%）')
    await act(async () => { resolve() })
    await waitFor(() => expect(screen.getByTestId('takeaway-download-msg-clone')).toHaveTextContent('已交给浏览器保存'))
    await waitFor(() => expect(btn).not.toBeDisabled())
    fireEvent.click(btn)
    await waitFor(() => expect(hub.hubDownload).toHaveBeenCalledTimes(2))
    await act(async () => { resolve() })
  })

  it('下载失败：错误提示就在该卡片按钮下方（不只放页面顶部），并恢复按钮', async () => {
    hub.hubGet.mockImplementation(async (url: string) => {
      if (url === '/api/takeaway/profiles') return PROFILES
      if (url === '/api/takeaway/catalog') return CATALOG
      if (url.includes('/clone/status')) {
        return { status: 'done', artifact_name: 'clone-x.tar.gz', size_bytes: 16 * MB }
      }
      return { status: 'idle' }
    })
    hub.hubDownload.mockRejectedValue(new Error('HTTP 500'))
    render(<TakeawayPacks />)
    await waitFor(() => expect(screen.getByTestId('takeaway-status-clone')).toHaveTextContent('已生成'))
    const btn = screen.getByTestId('takeaway-download-clone')
    fireEvent.click(btn)
    await waitFor(() => expect(screen.getByTestId('takeaway-download-msg-clone')).toHaveTextContent('下载失败'))
    expect(screen.getByTestId('takeaway-download-msg-clone').textContent).toContain('HTTP 500')
    await waitFor(() => expect(btn).not.toBeDisabled())
  })

  it('后端不可用时如实报错', async () => {
    hub.hubGet.mockRejectedValue(new Error('HTTP 500'))
    render(<TakeawayPacks />)
    await waitFor(() => expect(screen.getByText(/读取带走包类型失败/)).toBeInTheDocument())
  })

  it('每日备份条：开关/时刻/目录/保留/上次成功/校验/历史都上屏', async () => {
    hub.hubGet.mockImplementation(async (url: string) => {
      if (url === '/api/takeaway/profiles') return PROFILES
      if (url === '/api/takeaway/catalog') return CATALOG
      if (url === '/api/takeaway/full/status') {
        return {
          status: 'idle',
          backups: {
            enabled: true, at: '03:00', dir: 'D:/yunshu-backups',
            keep_daily: 7, keep_weekly: 4, include_env: true,
            next_at: '2026-12-07T03:00:00+08:00', stale: false,
            last: {
              at: '2026-12-06T03:00:05+08:00', status: 'success',
              name: 'full-20261206-030000', bytes: 500 * MB, duration_s: 72, files: 9257,
              verify: { ok: true, checked: 9257, mismatch_count: 0 },
            },
            history: [
              { at: '2026-12-06T03:00:05+08:00', status: 'success', name: 'full-20261206-030000' },
              { at: '2026-12-05T03:00:04+08:00', status: 'success', name: 'full-20251205-030000' },
            ],
          },
        }
      }
      return { status: 'idle' }
    })
    render(<TakeawayPacks />)
    await waitFor(() => expect(screen.getByTestId('takeaway-backup')).toBeInTheDocument())
    expect(screen.getByTestId('takeaway-backup-enabled')).toHaveTextContent('已开启')
    expect(screen.getByTestId('takeaway-backup')).toHaveTextContent('D:/yunshu-backups')
    expect(screen.getByTestId('takeaway-backup')).toHaveTextContent('保留 7 日 + 4 周')
    expect(screen.getByTestId('takeaway-backup-last')).toHaveTextContent('full-20261206-030000')
    expect(screen.getByTestId('takeaway-backup-last')).toHaveTextContent('校验通过')
    expect(screen.getByTestId('takeaway-backup-history').children.length).toBe(2)
    expect(screen.queryByTestId('takeaway-backup-stale')).toBeNull()
  })


  it('full 与 clone 可以选不同离线包/身份（per-profile 状态）', async () => {
    const PACK_A = { name: 'pack-a', bytes: 100 * MB, runtime_embedded: true, wheelhouse_ready: true }
    const PACK_B = { name: 'pack-b', bytes: 200 * MB, runtime_embedded: true, wheelhouse_ready: true }
    const catalog = {
      ...CATALOG,
      items: [
        ...CATALOG.items,
        item({ id: 'offline_wheelhouse', label: '离线依赖', group: 'code', default_full: true }),
      ],
      profiles: {
        full: { ...CATALOG.profiles.full, items: [...CATALOG.profiles.full.items, 'offline_wheelhouse'] },
        clone: { ...CATALOG.profiles.clone },
      },
      resources: { offline_packs: [PACK_A, PACK_B], bundles: ['sa-1', 'sa-2'] },
    }
    hub.hubGet.mockImplementation(async (url: string) => {
      if (url === '/api/takeaway/profiles') return PROFILES
      if (url === '/api/takeaway/catalog') return catalog
      return { status: 'idle' }
    })
    render(<TakeawayPacks />)
    await waitFor(() => expect(screen.getByTestId('takeaway-card-full')).toBeInTheDocument())

    // full 默认带离线条目 ⇒ 卡内出现"离线依赖包"选择器；选 pack-a
    fireEvent.change(screen.getByTestId('takeaway-offline-pack-full'), { target: { value: 'pack-a' } })
    // clone 先勾上离线条目，再选自己的 pack-b 与身份 sa-1
    fireEvent.click(screen.getByTestId('takeaway-pick-clone-offline_wheelhouse'))
    await waitFor(() => expect(screen.getByTestId('takeaway-offline-pack-clone')).toBeInTheDocument())
    fireEvent.change(screen.getByTestId('takeaway-offline-pack-clone'), { target: { value: 'pack-b' } })
    fireEvent.change(screen.getByTestId('takeaway-bundle-select'), { target: { value: 'sa-1' } })

    fireEvent.click(screen.getByTestId('takeaway-build-full'))
    await waitFor(() => expect(hub.hubPost).toHaveBeenCalledWith(
      '/api/takeaway/full/build',
      expect.objectContaining({ offline_pack: 'pack-a' }),
    ))
    const fullBody = hub.hubPost.mock.calls.find((c) => c[0] === '/api/takeaway/full/build')?.[1] as Record<string, unknown>
    expect(fullBody.bundle).toBeUndefined()
    expect((fullBody.items as Record<string, boolean>).offline_wheelhouse).toBe(true)

    fireEvent.click(screen.getByTestId('takeaway-build-clone'))
    await waitFor(() => expect(hub.hubPost).toHaveBeenCalledWith(
      '/api/takeaway/clone/build',
      expect.objectContaining({ offline_pack: 'pack-b', bundle: 'sa-1' }),
    ))
  })

  it('每日备份条：手动备份走 hubPost(后台)、成功提示', async () => {
    hub.hubGet.mockImplementation(async (url: string) => {
      if (url === '/api/takeaway/profiles') return PROFILES
      if (url === '/api/takeaway/catalog') return CATALOG
      if (url === '/api/takeaway/full/status') {
        return {
          status: 'idle',
          backups: {
            enabled: true, at: '03:00', dir: 'D:/yunshu-backups',
            keep_daily: 7, keep_weekly: 4, include_env: true, running: false,
            last: null, history: [],
          },
        }
      }
      return { status: 'idle' }
    })
    render(<TakeawayPacks />)
    const btn = await screen.findByTestId('takeaway-backup-run')
    expect(btn).toHaveTextContent('手动备份')
    expect(btn).not.toBeDisabled()
    fireEvent.click(btn)
    await waitFor(() => expect(hub.hubPost).toHaveBeenCalledWith('/api/takeaway/backup/run', {}))
    // 成功后给「已提交」，且会回读 full/status（进度/结果同一读面）
    expect(await screen.findByTestId('takeaway-backup-msg')).toHaveTextContent('已提交（后台构建中）')
    await waitFor(() => expect(hub.hubGet).toHaveBeenCalledWith('/api/takeaway/full/status'))
  })

  it('每日备份条：backups.running 时手动备份按钮禁用', async () => {
    hub.hubGet.mockImplementation(async (url: string) => {
      if (url === '/api/takeaway/profiles') return PROFILES
      if (url === '/api/takeaway/catalog') return CATALOG
      if (url === '/api/takeaway/full/status') {
        return { status: 'idle', backups: {
          enabled: true, at: '03:00', dir: 'D:/yunshu-backups',
          keep_daily: 7, keep_weekly: 4, include_env: true, running: true,
          last: null, history: [],
        } }
      }
      return { status: 'idle' }
    })
    render(<TakeawayPacks />)
    expect(await screen.findByTestId('takeaway-backup-running')).toBeInTheDocument()
    expect(screen.getByTestId('takeaway-backup-run')).toBeDisabled()
    fireEvent.click(screen.getByTestId('takeaway-backup-run'))
    expect(hub.hubPost).not.toHaveBeenCalled()
  })

  it('每日备份条：409 E_BACKUP_RUNNING 提示「已有备份在跑」', async () => {
    hub.hubGet.mockImplementation(async (url: string) => {
      if (url === '/api/takeaway/profiles') return PROFILES
      if (url === '/api/takeaway/catalog') return CATALOG
      if (url === '/api/takeaway/full/status') {
        return { status: 'idle', backups: {
          enabled: true, at: '03:00', dir: 'D:/yunshu-backups',
          keep_daily: 7, keep_weekly: 4, include_env: true, running: false,
          last: null, history: [],
        } }
      }
      return { status: 'idle' }
    })
    hub.hubPost.mockRejectedValueOnce(Object.assign(
      new Error('已有备份在跑：等它结束（HTTP 409）'), { code: 'E_BACKUP_RUNNING' },
    ))
    render(<TakeawayPacks />)
    fireEvent.click(await screen.findByTestId('takeaway-backup-run'))
    expect(await screen.findByTestId('takeaway-backup-msg')).toHaveTextContent('已有备份在跑')
  })

  it('每日备份条：「修改」跳到开关中心并预填 CP_TAKEAWAY_BACKUP_', async () => {
    window.location.hash = ''
    hub.hubGet.mockImplementation(async (url: string) => {
      if (url === '/api/takeaway/profiles') return PROFILES
      if (url === '/api/takeaway/catalog') return CATALOG
      if (url === '/api/takeaway/full/status') {
        return { status: 'idle', backups: {
          enabled: true, at: '03:00', dir: 'D:/yunshu-backups',
          keep_daily: 7, keep_weekly: 4, include_env: true, running: false,
          last: null, history: [],
        } }
      }
      return { status: 'idle' }
    })
    render(<TakeawayPacks />)
    fireEvent.click(await screen.findByTestId('takeaway-backup-settings'))
    // 原始形状（人能读）：panel=governance/settings&q=CP_TAKEAWAY_BACKUP_
    expect(window.location.hash).toContain('panel=governance/settings')
    expect(window.location.hash).toContain('q=CP_TAKEAWAY_BACKUP_')
    const params = new URLSearchParams(window.location.hash.split('?')[1] || '')
    expect(params.get('panel')).toBe('governance/settings')
    expect(params.get('q')).toBe('CP_TAKEAWAY_BACKUP_')
  })

  it('full 默认离线包优先「依赖新鲜」的包（后建的分身包 stale 不压过）', async () => {
    const catalog = {
      ...CATALOG,
      items: [
        ...CATALOG.items,
        item({ id: 'offline_wheelhouse', label: '离线依赖', group: 'code', default_full: true }),
      ],
      profiles: {
        full: { ...CATALOG.profiles.full, items: [...CATALOG.profiles.full.items, 'offline_wheelhouse'] },
        clone: { ...CATALOG.profiles.clone },
      },
      resources: {
        offline_packs: [
          { name: 'demo-verify', bytes: 1 * MB, runtime_embedded: true, wheelhouse_ready: true, stale: true },
          { name: 'repo', bytes: 2 * MB, runtime_embedded: true, wheelhouse_ready: true, stale: false },
        ],
        bundles: [],
      },
    }
    hub.hubGet.mockImplementation(async (url: string) => {
      if (url === '/api/takeaway/profiles') return PROFILES
      if (url === '/api/takeaway/catalog') return catalog
      return { status: 'idle' }
    })
    render(<TakeawayPacks />)
    await waitFor(() => expect(screen.getByTestId('takeaway-offline-pack-full')).toBeInTheDocument())
    expect((screen.getByTestId('takeaway-offline-pack-full') as HTMLSelectElement).value).toBe('repo')
    // 提交构建时带的就是这个新鲜包（不是列表第一个 demo-verify）
    fireEvent.click(screen.getByTestId('takeaway-build-full'))
    await waitFor(() => expect(hub.hubPost).toHaveBeenCalledWith(
      '/api/takeaway/full/build',
      expect.objectContaining({ offline_pack: 'repo' }),
    ))
  })

  it('备份失败/过期：错误码与 36h 提醒上屏', async () => {
    hub.hubGet.mockImplementation(async (url: string) => {
      if (url === '/api/takeaway/profiles') return PROFILES
      if (url === '/api/takeaway/catalog') return CATALOG
      if (url === '/api/takeaway/full/status') {
        return {
          status: 'idle',
          backups: {
            enabled: true, at: '03:00', dir: 'D:/yunshu-backups',
            keep_daily: 7, keep_weekly: 4, include_env: true, stale: true,
            last: {
              at: '2026-12-06T03:00:05+08:00', status: 'failed',
              name: '', bytes: 0, duration_s: 1, files: 0,
              error_code: 'E_BACKUP_NO_SPACE', verify: {},
            },
            history: [],
          },
        }
      }
      return { status: 'idle' }
    })
    render(<TakeawayPacks />)
    await waitFor(() => expect(screen.getByTestId('takeaway-backup')).toBeInTheDocument())
    expect(screen.getByTestId('takeaway-backup-stale')).toHaveTextContent('超过 36 小时')
    expect(screen.getByTestId('takeaway-backup-last')).toHaveTextContent('E_BACKUP_NO_SPACE')
    expect(screen.getByTestId('takeaway-backup-last')).toHaveTextContent('上次失败')
  })
})
