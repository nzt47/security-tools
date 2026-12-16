/**
 * 工作台「系统组件 / 插件管理」页测试（任务 5 / P1-4：schema 配置表单并入）
 *
 * 覆盖：
 * - 清单渲染：每个插件有「配置」入口；
 * - 无 schema 插件点「配置」→ 优雅降级提示无可配置界面；
 * - 带 schema + submit_url 插件：展开配置面板 → 预填当前值 → POST submit_url 提交成功；
 * - 提交端点 401 → 明确提示「API 令牌缺失或无效，请重试并在弹框中填入 FLASK_API_TOKEN」；
 * - 刷新清单（/api/plugins/reload）401 → 同样提示；
 * - 有 schema 无 submit_url → 表单只读预览 + 「暂不支持在线修改」提示。
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import PluginManagePage from './plugin-manage'

interface RouteMock {
  match: (url: string, init?: RequestInit) => boolean
  status?: number
  body?: unknown
}

/** 极简 Response 桩：apiClient.request 只消费 ok / status / text() */
function jsonResponse(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    text: async () => JSON.stringify(body),
  } as unknown as Response
}

/** 安装 fetch 桩（按 URL + method 路由）；未匹配的请求直接抛错暴露 */
function installFetch(routes: RouteMock[]) {
  const fn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const url = String(input)
    for (const r of routes) {
      if (r.match(url, init)) {
        const status = r.status ?? 200
        if (status >= 400) {
          return jsonResponse({ error: '未授权：缺少或无效的 API 令牌' }, status)
        }
        return jsonResponse(r.body ?? {}, status)
      }
    }
    throw new Error(`unmocked request: ${init?.method ?? 'GET'} ${url}`)
  })
  vi.stubGlobal('fetch', fn)
  return fn
}

const isGetPlugins = (u: string) => u === '/api/plugins'
const isGet = (init?: RequestInit) => (init?.method ?? 'GET') === 'GET'
const isPost = (init?: RequestInit) => init?.method === 'POST'

/** demo 插件 schema（真实 demo_plugin 的字段子集） */
const schemaDemo = {
  type: 'object',
  title: 'Demo 插件配置',
  description: '演示 schema 面板',
  properties: {
    greeting: { type: 'string', title: '问候语', default: '你好，云枢' },
    show_badge: { type: 'boolean', title: '显示徽标', default: true },
  },
  required: ['greeting'],
}

/** 与后端 /api/plugins manifest 同形状的夹具（含无 schema / 有 schema+submit / 有 schema 无 submit 三类） */
const MANIFEST = {
  plugins: [
    {
      name: 'memory',
      version: '1.0.0',
      description: '记忆与上下文管理',
      schema: {},
      submit_url: '',
      routes: ['/api/context/config'],
      client_slot: null,
    },
    {
      name: 'demo',
      version: '1.0.0',
      description: '动态装载演示',
      schema: schemaDemo,
      submit_url: '/api/demo/config',
      routes: ['/api/demo/probe'],
      client_slot: null,
    },
    {
      name: 'safety',
      version: '1.0.0',
      description: '安全、权限与隐私',
      schema: {
        type: 'object',
        properties: {
          alert_level: {
            type: 'string',
            title: '告警级别',
            enum: ['info', 'warning', 'critical'],
            default: 'warning',
          },
        },
      },
      submit_url: '',
      routes: [],
      client_slot: null,
    },
  ],
  host: {
    python: '3.12',
    flask: '3.1',
    plugin_api_version: '1',
    plugin_packages_enabled: true,
    plugin_client_ui_enabled: true,
  },
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

describe('PluginManagePage：插件清单与「配置」入口', () => {
  it('渲染全部插件卡片（每个插件都有配置入口）', async () => {
    installFetch([{ match: isGetPlugins, body: MANIFEST }])
    render(<PluginManagePage />)

    await screen.findByTestId('plugin-config-toggle-memory')
    expect(screen.getByTestId('plugin-config-toggle-demo')).toBeInTheDocument()
    expect(screen.getByTestId('plugin-config-toggle-safety')).toBeInTheDocument()
    // 徽标：仅 schema + submit_url 完整的插件标「可配置」
    expect(screen.getByText('可配置')).toBeInTheDocument()
    expect(screen.getAllByText(/条路由/)).toHaveLength(3)
  })

  it('页头不再放常驻 API 令牌输入（统一走 401 全局弹层）', async () => {
    installFetch([{ match: isGetPlugins, body: MANIFEST }])
    render(<PluginManagePage />)

    await screen.findByTestId('plugin-config-toggle-memory')
    expect(screen.queryByTestId('plugin-api-token-wrap')).toBeNull()
    expect(screen.queryByTestId('api-token-field')).toBeNull()
  })

  it('无 schema 插件点「配置」→ 优雅降级：提示无可配置界面', async () => {
    installFetch([{ match: isGetPlugins, body: MANIFEST }])
    render(<PluginManagePage />)

    fireEvent.click(await screen.findByTestId('plugin-config-toggle-memory'))
    expect(await screen.findByTestId('plugin-no-schema-memory')).toHaveTextContent(
      '该插件暂无可配置界面（未声明 schema）',
    )
    expect(screen.queryByTestId('schema-renderer')).toBeNull()
  })
})

describe('PluginManagePage：schema 配置表单（预填 + 提交）', () => {
  it('带 schema + submit_url：展开 → GET 预填当前值 → POST submit_url → 成功提示', async () => {
    const fetchMock = installFetch([
      { match: isGetPlugins, body: MANIFEST },
      { match: (u, init) => u === '/api/demo/config' && isGet(init), body: { greeting: '当前问候语', show_badge: false } },
      {
        match: (u, init) => u === '/api/demo/config' && isPost(init),
        body: { ok: true, applied: { greeting: '新问候语' }, config: { greeting: '新问候语', show_badge: false } },
      },
    ])
    render(<PluginManagePage />)

    fireEvent.click(await screen.findByTestId('plugin-config-toggle-demo'))
    expect(await screen.findByTestId('plugin-config-panel-demo')).toBeInTheDocument()

    // 值预填：GET submit_url 仅挑选 schema 声明字段
    const input = await screen.findByLabelText('问候语')
    await waitFor(() => expect((input as HTMLInputElement).value).toBe('当前问候语'))

    // 修改并提交 → POST 扁平配置对象
    fireEvent.change(input, { target: { value: '新问候语' } })
    fireEvent.click(screen.getByRole('button', { name: '提交' }))

    expect(await screen.findByTestId('plugin-config-msg-demo')).toHaveTextContent('「demo」配置已生效')
    const postCall = fetchMock.mock.calls.find(([, init]) => isPost(init) && String(init?.body).length > 0)
    expect(postCall).toBeTruthy()
    expect(String(postCall?.[0])).toBe('/api/demo/config')
    const body = JSON.parse(String(postCall?.[1]?.body))
    expect(body.greeting).toBe('新问候语')
  })

  it('提交端点 401 → 明确提示 API 令牌缺失或无效（引导用弹框重试）', async () => {
    installFetch([
      { match: isGetPlugins, body: MANIFEST },
      { match: (u, init) => u === '/api/demo/config' && isGet(init), body: { greeting: 'x' } },
      { match: (u, init) => u === '/api/demo/config' && isPost(init), status: 401 },
    ])
    render(<PluginManagePage />)

    fireEvent.click(await screen.findByTestId('plugin-config-toggle-demo'))
    await screen.findByLabelText('问候语')
    fireEvent.click(screen.getByRole('button', { name: '提交' }))

    const err = await screen.findByTestId('plugin-config-error-demo')
    expect(err).toHaveTextContent('401 未授权')
    expect(err).toHaveTextContent('API 令牌缺失或无效，请重试并在弹框中填入 FLASK_API_TOKEN')
  })

  it('有 schema 无 submit_url：只读预览表单 + 提示暂不支持在线修改，且不发起读值请求', async () => {
    const fetchMock = installFetch([{ match: isGetPlugins, body: MANIFEST }])
    render(<PluginManagePage />)

    fireEvent.click(await screen.findByTestId('plugin-config-toggle-safety'))
    expect(await screen.findByTestId('schema-renderer')).toBeInTheDocument()
    expect(screen.getByTestId('plugin-no-submit-safety')).toHaveTextContent('该插件暂不支持在线修改')
    expect(screen.queryByRole('button', { name: '提交' })).toBeNull()
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes('/api/safety/config'))).toBe(false)
  })
})

describe('PluginManagePage：刷新清单的 401 令牌指引', () => {
  it('POST /api/plugins/reload 401 → 提示 API 令牌缺失或无效', async () => {
    installFetch([
      { match: isGetPlugins, body: MANIFEST },
      { match: (u, init) => u === '/api/plugins/reload' && isPost(init), status: 401 },
    ])
    render(<PluginManagePage />)

    await screen.findByTestId('plugin-config-toggle-memory')
    fireEvent.click(screen.getByRole('button', { name: '刷新清单' }))

    // 【2026-11-18】ErrorBox 现在委托 ui/Notice（danger ⇒ role="alert"），页面上可能同时有
    // 别的错误提示（如未 mock 的 /api/extensions/list）——所以按**文案**定位本条，再断言它是一整块 alert。
    const line = await screen.findByText(/刷新插件清单失败（401 未授权）/)
    const alert = line.closest('[role="alert"]')
    expect(alert).not.toBeNull()
    expect(alert).toHaveTextContent('API 令牌缺失或无效，请重试并在弹框中填入 FLASK_API_TOKEN')
  })
})

describe('PluginManagePage：从市场安装插件包（插件包安装入口收敛到本页）', () => {
  const SEARCH_BODY = {
    ok: true,
    builtin: [{ id: 'demo-plugin', name: '演示插件包', description: '可安装的插件包', ext_type: 'plugin' }],
    community: [],
    github: [],
  }
  const isMarketSearch = (u: string) => u.startsWith('/api/extensions/market/search')
  const isInstall = (u: string, init?: RequestInit) => u === '/api/extensions/install' && isPost(init)

  it('入口在插件清单；打开即搜 type=plugin 并列出结果（市场那边不再有安装按钮）', async () => {
    const fetchMock = installFetch([
      { match: isGetPlugins, body: MANIFEST },
      { match: isMarketSearch, body: SEARCH_BODY },
    ])
    render(<PluginManagePage />)
    await screen.findByTestId('plugin-config-toggle-memory')

    fireEvent.click(screen.getByTestId('plugin-market-open'))
    expect(await screen.findByTestId('plugin-market-drawer')).toBeInTheDocument()
    expect(await screen.findByText('演示插件包')).toBeInTheDocument()
    // 默认只搜 plugin 类型（不带 q）
    expect(fetchMock.mock.calls.some(([u]) => String(u) === '/api/extensions/market/search?type=plugin')).toBe(true)
  })

  it('安装：POST {type:plugin, source:id}，成功后提示并重载清单', async () => {
    const fetchMock = installFetch([
      { match: isGetPlugins, body: MANIFEST },
      { match: isMarketSearch, body: SEARCH_BODY },
      { match: isInstall, body: { ok: true, message: '已安装' } },
    ])
    render(<PluginManagePage />)
    await screen.findByTestId('plugin-config-toggle-memory')
    fireEvent.click(screen.getByTestId('plugin-market-open'))
    await screen.findByText('演示插件包')

    fireEvent.click(screen.getByRole('button', { name: '安装插件包 demo-plugin' }))

    await waitFor(() => {
      const call = fetchMock.mock.calls.find(([u]) => String(u) === '/api/extensions/install')
      expect(call).toBeTruthy()
      expect(JSON.parse(String(call?.[1]?.body))).toEqual({ type: 'plugin', source: 'demo-plugin' })
    })
    expect(await screen.findByText(/已安装插件包 demo-plugin/)).toBeInTheDocument()
  })

  it('关键词带进搜索（回车触发，q 走 encodeURIComponent）', async () => {
    const fetchMock = installFetch([
      { match: isGetPlugins, body: MANIFEST },
      { match: isMarketSearch, body: SEARCH_BODY },
    ])
    render(<PluginManagePage />)
    await screen.findByTestId('plugin-config-toggle-memory')
    fireEvent.click(screen.getByTestId('plugin-market-open'))
    await screen.findByText('演示插件包')

    const box = screen.getByLabelText('插件市场搜索关键词')
    fireEvent.change(box, { target: { value: '演示 插件' } })
    fireEvent.keyDown(box, { key: 'Enter' })

    await waitFor(() => expect(fetchMock.mock.calls.some(
      ([u]) => String(u) === '/api/extensions/market/search?type=plugin&q=' + encodeURIComponent('演示 插件'),
    )).toBe(true))
  })

  it('官方推荐位默认关：不渲染推荐区（recommend_enabled=false）', async () => {
    installFetch([
      { match: isGetPlugins, body: MANIFEST },
      { match: isMarketSearch, body: { ...SEARCH_BODY, recommend_enabled: false, featured: [], bundles: [] } },
    ])
    render(<PluginManagePage />)
    await screen.findByTestId('plugin-config-toggle-memory')
    fireEvent.click(screen.getByTestId('plugin-market-open'))
    await screen.findByText('演示插件包')
    expect(screen.queryByTestId('market-recommend')).toBeNull()
  })

  it('推荐位打开：featured 上屏；bundle 一键装串行发 N 次 install（不新增路由）', async () => {
    const BODY = {
      ok: true,
      builtin: [],
      community: [
        { id: 'alpha', name: 'Alpha', description: 'a', source: 'github:acme/alpha' },
        { id: 'beta', name: 'Beta', description: 'b', source: 'local:/opt/beta' },
      ],
      github: [],
      recommend_enabled: true,
      featured: [{ id: 'alpha', name: 'Alpha', description: 'a', source: 'github:acme/alpha' }],
      bundles: [{ id: 'starter', name: '入门包', description: 'two', items: ['alpha', 'beta'] }],
    }
    const fetchMock = installFetch([
      { match: isGetPlugins, body: MANIFEST },
      { match: isMarketSearch, body: BODY },
      { match: isInstall, body: { ok: true, message: '已安装' } },
    ])
    render(<PluginManagePage />)
    await screen.findByTestId('plugin-config-toggle-memory')
    fireEvent.click(screen.getByTestId('plugin-market-open'))

    expect(await screen.findByTestId('market-recommend')).toBeInTheDocument()
    expect(screen.getByTestId('market-featured-alpha')).toBeInTheDocument()
    // featured 已单列 ⇒ 主列表不再重复
    expect(screen.getAllByText('Alpha').length).toBe(1)

    fireEvent.click(screen.getByRole('button', { name: '一键安装 starter' }))
    await waitFor(() => {
      const bodies = fetchMock.mock.calls
        .filter(([u]) => String(u) === '/api/extensions/install')
        .map(([, init]) => JSON.parse(String(init?.body)))
      expect(bodies).toEqual([
        { type: 'plugin', source: 'github:acme/alpha' },
        { type: 'plugin', source: 'local:/opt/beta' },
      ])
    })
    expect(await screen.findByText(/已安装 bundle starter（2 项）/)).toBeInTheDocument()
  })
})

describe('PluginManagePage：安全默认（插件包/插件 UI 关闭）', () => {
  const DISABLED = {
    plugins: [
      {
        name: 'demo', version: '1.0.0', description: '演示', schema: {},
        submit_url: '', routes: ['/api/demo/probe'],
        client_slot: { slotId: 'panels', module: '/plugins/demo-ui.js' },
      },
    ],
    host: {
      python: '3.12', flask: '3.1', plugin_api_version: '1',
      plugin_packages_enabled: false, plugin_client_ui_enabled: false,
    },
    load_failures: [{ module: 'broken_plugin', error: 'ImportError' }],
  }

  it('默认关闭时：市场入口禁用、插件界面不挂载、加载失败上屏', async () => {
    const fetchMock = installFetch([{ match: isGetPlugins, body: DISABLED }])
    render(<PluginManagePage />)

    expect(await screen.findByTestId('plugin-packages-disabled')).toBeInTheDocument()
    expect(screen.getByTestId('plugin-market-open')).toBeDisabled()
    expect(screen.getByTestId('plugin-client-slot-disabled-demo')).toBeInTheDocument()
    expect(screen.getByTestId('plugin-load-failures')).toHaveTextContent('broken_plugin')
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes('demo-ui.js'))).toBe(false)
  })
})
