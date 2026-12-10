/**
 * 组装台守卫（pages/hub/workshop/assembly.tsx + lib/subagentApi.ts）
 * ------------------------------------------------------------------
 * 锁死三件"自解释"不变量：
 *   1. **装配预览 = 真实请求体**：预览文本 JSON.parse 后必须与 POST body 深相等
 *      （同一个 `buildCreatePayload`；回退成分开拼立刻红）；
 *   2. **未表态不发键**：温度留空不发 `llm_temperature`、自由文本留空不发 `role_text`
 *      （0 是"要最确定性"，必须发出去）；
 *   3. **主权清单三态由后端给**：未接线面显示"声明未接线"，展开可见证据/缺口/阶段。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { fireEvent } from '@testing-library/react'
import {
  EMPTY_ASSEMBLE_FORM,
  buildCreatePayload,
  buildTemplatePayload,
  templateToForm,
} from '@/lib/subagentApi'

function json(body: unknown, status = 200) {
  return { ok: status < 300, status, headers: { get: () => null }, json: async () => body, text: async () => JSON.stringify(body) } as unknown as Response
}
function envelope(data: unknown, status = 200) {
  return { ok: status < 300, status, headers: { get: (k: string) => (k === 'X-Envelope' ? 'v2' : null) }, json: async () => ({ code: 200, data }), text: async () => JSON.stringify({ code: 200, data }) } as unknown as Response
}

const LIST_PAYLOAD = {
  ok: true, count: 0, channel: {}, subagents: [],
  llm: { model: 'deepseek-flash', provider: 'deepseek', options: [{ model: 'deepseek-flash', source: 'deployment' }, { model: 'deepseek-v4-pro', source: 'declared' }] },
  role: { default_tier: 'template', role_text_max_chars: 2000, templates: [{ id: 'code_review', title: '代码审查', body: '…', note: '' }, { id: 'research', title: '资料调研', body: '…', note: '' }], tiers: [{ value: 'template', label: '受控模板', red: false, audit: false }, { value: 'template+text', label: '模板 + 自由文本（进约束）', red: false, audit: true }, { value: 'full-system', label: '自由文本进系统提示词（红档）', red: true, audit: true }], prompt_sets: [{ role_id: 'code_review', role_title: '代码审查', sets: [{ id: 'code_review.standard', title: '标准审查', scene: '审 diff', body: '审查正文甲', chars: 5 }, { id: 'code_review.blockers', title: '阻断项优先', scene: '卡口', body: '审查正文乙', chars: 5 }] }] },
}

const CAPABILITIES = {
  ok: true,
  capabilities: {
    summary: { owned: 1, partial: 1, missing: 0, total: 2, needs_enable: 2 },
    maturity: { current: 'L2', levels: [{ key: 'L2', label: '拥有型', note: '' }] },
    layers: [{ key: 'identity', label: '主体', question: '它是谁', faces: ['role', 'cognitive_loop', 'model'] }, { key: 'memory', label: '记忆', question: '记得什么', faces: ['memory_scope'] }],
    faces: [
      { key: 'role', layer: 'identity', label: '角色与人格', question: '它是谁', state: 'owned', state_label: '拥有', evidence: '受控角色模板词表', evidence_files: ['agent/subagent/role_templates.py'], gap: '', next_stage: '' },
      { key: 'cognitive_loop', layer: 'identity', label: '认知闭环', question: '它会自己迭代吗', state: 'owned', state_label: '拥有', evidence: '母体侧多轮闭环', evidence_files: ['agent/subagent/cognitive_loop.py'], gap: '', next_stage: '', default_on: false, default_on_label: '需开启', enable_switch: { key: 'CP_SUBAGENT_COGNITIVE_LOOP', risk: 'A', short: 'A 直接切', howto: '开关中心直接切（热生效）', editable: true, needs_restart: false } },
      { key: 'model', layer: 'identity', label: '模型与 provider', question: '它能跨 provider 吗', state: 'owned', state_label: '拥有', evidence: 'host 白名单', evidence_files: ['agent/subagent/llm_factory.py'], gap: '', next_stage: '', default_on: false, default_on_label: '需开启', enable_switch: { key: 'CP_SUBAGENT_LLM_ALLOW', risk: 'B', short: 'B 二次认证', howto: '开关中心填值，需二次认证 + 双人确认', editable: true, needs_restart: false } },
      { key: 'memory_scope', layer: 'memory', label: '记忆域与档位', question: '记得什么', state: 'partial', state_label: '声明未接线', evidence: 'tenancy 地基在', evidence_files: ['agent/memory/tenancy.py'], gap: 'memory_provider 无消费方', next_stage: 'S3' },
    ],
  },
}

const TEMPLATES_PAYLOAD = {
  ok: true, schema_version: 1,
  templates: [
    { schema_version: 1, id: 'starter-blank', version: 1, title: '空白', description: '最小权限', builtin: true, identity: { role_template: 'generic_readonly', role_mode: 'template', role_text: '' }, governance: { permissions: ['read'], memory_mode: 'none' }, runtime: { model_id: '', ttl_seconds: 0 } },
    { schema_version: 1, id: 'code-review', version: 1, title: '代码审查', description: '受控角色 + 只读', builtin: true, identity: { role_template: 'code_review', role_mode: 'template', role_text: '' }, governance: { permissions: ['read'], memory_mode: 'none' }, runtime: { model_id: '', ttl_seconds: 0 } },
    { schema_version: 1, id: 'sandboxed-run', version: 1, title: '隔离执行', description: '短 TTL', builtin: true, identity: { role_template: 'generic_readonly', role_mode: 'template', role_text: '' }, governance: { permissions: ['read', 'execute'], memory_mode: 'none' }, runtime: { model_id: '', ttl_seconds: 60 } },
  ],
}

const postCalls: { url: string; body: Record<string, unknown> }[] = []
const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
  const u = String(url)
  if (init?.method === 'POST') {
    let body: Record<string, unknown> = {}
    try { body = JSON.parse(String(init.body ?? '{}')) } catch { body = {} }
    postCalls.push({ url: u, body })
    // 存模板：回显一条模板（保存函数要求响应里有 template）
    if (u.includes('/api/subagent/templates')) {
      return json({ ok: true, template: { ...body, builtin: false } })
    }
    return json({ ok: true })
  }
  if (u.includes('/api/subagent/list')) return envelope(LIST_PAYLOAD)
  if (u.includes('/api/subagent/capabilities')) return json(CAPABILITIES)
  if (u.includes('/api/agent-lines/')) {
    // 单条档案：详情端点要回 line + subagent_assembly.delegate_grant（选线时读它）
    const id = u.split('/api/agent-lines/')[1].split('?')[0]
    const zero = id === 'recon'
    return json({
      ok: true,
      line: { id, name: id, enabled: true },
      preview: { tools: [] },
      skills: { mode: 'whitelist', skills: [] },
      subagent_assembly: {
        available: true,
        line_id: id,
        tools: [],
        delegate_grant: zero
          ? { requested: ['read_file', 'grep'], tools: [], dropped: ['read_file', 'grep'], note: '零交集', zero: true }
          : { requested: ['read_file', 'grep'], tools: ['read_file', 'grep'], dropped: [], note: '都在范围内', zero: false },
      },
    })
  }
  if (u.includes('/api/agent-lines')) return json({ ok: true, active: 'engineering', lines: [{ id: 'dev', name: '通用研发' }, { id: 'recon', name: '侦察' }], broken: [] })
  if (u.includes('/api/subagent/templates')) return json(TEMPLATES_PAYLOAD)
  return json({})
})
vi.stubGlobal('fetch', fetchMock)

const AssemblyConsole = (await import('./assembly')).default

beforeEach(() => {
  fetchMock.mockClear()
  postCalls.length = 0
  // 版式偏好也记在 localStorage（定位标签三态）；用例间必须隔离，否则随机顺序会串态
  localStorage.clear()
})
afterEach(cleanup)

async function settle() {
  const view = render(<AssemblyConsole />)
  await waitFor(() => expect(screen.getByTestId('assembly-preview')).toBeInTheDocument())
  return view
}

function previewJson(): Record<string, unknown> {
  return JSON.parse(screen.getByTestId('assembly-preview').textContent ?? '{}')
}

describe('组装台 · 六步卡片可折叠成标题细条（2026-12-02 Owner 定稿）', () => {
  const card = (id: string) => document.querySelector('[data-testid="assembly-card-' + id + '"]') as HTMLElement | null
  // 只数卡片本体（标题按钮的 testid 也是 assembly-card-toggle-*，不能用前缀数）
  const allCards = () => [...document.querySelectorAll('[data-step-card]')] as HTMLElement[]

  it('左侧定位标签已去掉：六步直接是卡片，默认全展开', async () => {
    await settle()
    expect(document.querySelector('nav[aria-label="组装步骤"]')).toBeNull()
    expect(allCards()).toHaveLength(6)
    expect(allCards().every((c) => c.getAttribute('data-collapsed') === 'false')).toBe(true)
    expect(screen.getByTestId('assembly-name')).toBeInTheDocument()
  })

  it('单张收起：只剩标题细条（正文不渲染），其它卡片不受影响', async () => {
    await settle()
    fireEvent.click(screen.getByTestId('assembly-card-toggle-identity'))
    expect(card('identity')?.getAttribute('data-collapsed')).toBe('true')
    expect(screen.queryByTestId('assembly-name')).toBeNull()
    expect(screen.getByTestId('assembly-card-identity').textContent).toContain('① 身份与角色')
    // 其它卡片仍展开
    expect(card('brain')?.getAttribute('data-collapsed')).toBe('false')
    expect(screen.getByTestId('assembly-model')).toBeInTheDocument()
    // 再点展开
    fireEvent.click(screen.getByTestId('assembly-card-toggle-identity'))
    expect(screen.getByTestId('assembly-name')).toBeInTheDocument()
  })

  it('全部收起 / 全部展开', async () => {
    await settle()
    fireEvent.click(screen.getByTestId('assembly-collapse-all'))
    expect(allCards().every((c) => c.getAttribute('data-collapsed') === 'true')).toBe(true)
    // 收起到只剩标题：正文控件都不在文档里
    expect(screen.queryByTestId('assembly-name')).toBeNull()
    expect(screen.queryByTestId('assembly-create')).toBeNull()
    expect(screen.getByTestId('assembly-card-generate').textContent).toContain('⑥ 生成与带走')

    fireEvent.click(screen.getByTestId('assembly-expand-all'))
    expect(allCards().every((c) => c.getAttribute('data-collapsed') === 'false')).toBe(true)
    expect(screen.getByTestId('assembly-create')).toBeInTheDocument()
  })

  it('折叠状态按 id 记忆（刷新恢复），非法值被忽略', async () => {
    localStorage.setItem('yunshu.assembly.collapsed', JSON.stringify(['memory', 'not-a-step']))
    await settle()
    expect(card('memory')?.getAttribute('data-collapsed')).toBe('true')
    expect(card('identity')?.getAttribute('data-collapsed')).toBe('false')
    expect(allCards()).toHaveLength(6)
  })
})

describe('组装台 · 生成与自解释', () => {
  it('起点模板「代码审查」把角色模板设为 code_review', async () => {
    await settle()
    fireEvent.click(screen.getByTestId('assembly-template-code-review'))
    expect((screen.getByTestId('assembly-role-template') as HTMLSelectElement).value).toBe('code_review')
  })

  it('装配预览 = 真实 POST body（同一序列化函数，回退即红）', async () => {
    await settle()
    fireEvent.change(screen.getByTestId('assembly-name'), { target: { value: 'sovereign-1' } })
    fireEvent.change(screen.getByTestId('assembly-role-template'), { target: { value: 'code_review' } })
    fireEvent.change(screen.getByTestId('assembly-temperature'), { target: { value: '0.2' } })
    fireEvent.change(screen.getByTestId('assembly-tools'), { target: { value: 'builtin, mcp:fs' } })
    fireEvent.click(screen.getByTestId('assembly-permission-write'))
    const preview = previewJson()
    fireEvent.click(screen.getByTestId('assembly-create'))
    await waitFor(() => expect(postCalls.length).toBe(1))
    expect(postCalls[0].url).toContain('/api/subagent/create')
    expect(postCalls[0].body).toEqual(preview)
    expect(preview.name).toBe('sovereign-1')
    expect(preview.role_template).toBe('code_review')
    expect(preview.tool_sources).toEqual(['builtin', 'mcp:fs'])
    expect(preview.permissions).toEqual(['read', 'write'])
  })

  it('名称留空 ⇒ 生成按钮禁用', async () => {
    await settle()
    expect(screen.getByTestId('assembly-create')).toBeDisabled()
  })

  it('温度留空 ⇒ 不发 llm_temperature；填 0 ⇒ 发 0（"要最确定性"必须发）', async () => {
    await settle()
    expect('llm_temperature' in previewJson()).toBe(false)
    fireEvent.change(screen.getByTestId('assembly-temperature'), { target: { value: '0' } })
    expect(previewJson().llm_temperature).toBe(0)
  })

  it('自由文本：留空不发；填了但默认档则如实发出并提示（由后端 400，不静默吞）', async () => {
    await settle()
    expect('role_text' in previewJson()).toBe(false)
    fireEvent.change(screen.getByTestId('assembly-role-template'), { target: { value: 'code_review' } })
    fireEvent.change(screen.getByTestId('assembly-role-text'), { target: { value: '  只审查不要改代码  ' } })
    // 默认档：**不静默丢**，预览里如实带着（后端会 400 点名要显式选档）
    expect(previewJson().role_text).toBe('只审查不要改代码')
    expect(screen.getByTestId('assembly-role-text-hint')).toBeInTheDocument()
    fireEvent.change(screen.getByTestId('assembly-role-mode'), { target: { value: 'template+text' } })
    expect(previewJson().role_text).toBe('只审查不要改代码')
    expect(previewJson().role_mode).toBe('template+text')
    expect(screen.queryByTestId('assembly-role-text-hint')).toBeNull()
  })

it('方案模板：选中角色后出现，点一套 ⇒ 填进自由文本并把档位抬到 template+text', async () => {
    await settle()
    // 未选角色时不出现（方案是跟着角色类型来的）
    expect(screen.queryByTestId('assembly-role-set-code_review.standard')).toBeNull()
    fireEvent.change(screen.getByTestId('assembly-role-template'), { target: { value: 'code_review' } })
    expect(screen.getByTestId('assembly-role-set-code_review.standard')).toBeInTheDocument()
    expect(screen.getByTestId('assembly-role-set-code_review.blockers')).toBeInTheDocument()

    fireEvent.click(screen.getByTestId('assembly-role-set-code_review.blockers'))
    expect((screen.getByTestId('assembly-role-text') as HTMLTextAreaElement).value).toBe('审查正文乙')
    expect((screen.getByTestId('assembly-role-mode') as HTMLSelectElement).value).toBe('template+text')
    // 默认档那条警告随之消失（档位已经不是 template）
    expect(screen.queryByTestId('assembly-role-text-hint')).toBeNull()
    // 预览/请求体里就是这套正文
    expect(previewJson().role_text).toBe('审查正文乙')
    expect(previewJson().role_mode).toBe('template+text')
  })

  it('方案模板：已经是 full-system 时套用不把档位降级（不替用户表态）', async () => {
    await settle()
    fireEvent.change(screen.getByTestId('assembly-role-template'), { target: { value: 'code_review' } })
    fireEvent.change(screen.getByTestId('assembly-role-mode'), { target: { value: 'full-system' } })
    fireEvent.click(screen.getByTestId('assembly-role-set-code_review.standard'))
    expect((screen.getByTestId('assembly-role-mode') as HTMLSelectElement).value).toBe('full-system')
    expect((screen.getByTestId('assembly-role-text') as HTMLTextAreaElement).value).toBe('审查正文甲')
  })

  it('主权清单：三态来自后端，未接线面显示"声明未接线"', async () => {
    await settle()
    await waitFor(() => expect(screen.getByTestId('sovereignty-summary')).toBeInTheDocument())
    expect(screen.getByTestId('sovereignty-face-role').textContent).toContain('拥有')
    expect(screen.getByTestId('sovereignty-face-memory_scope').textContent).toContain('声明未接线')
    expect(screen.getByTestId('sovereignty-summary').textContent).toContain('L2')
  })

  it('「需开启」徽章带"怎么开"：A/B 措辞来自后端（前端不判断等级）', async () => {
    await settle()
    await waitFor(() => expect(screen.getByTestId('sovereignty-needs-enable-cognitive_loop')).toBeInTheDocument())
    expect(screen.getByTestId('sovereignty-needs-enable-cognitive_loop').textContent).toContain('A 直接切')
    expect(screen.getByTestId('sovereignty-needs-enable-model').textContent).toContain('B 二次认证')
    // 反向断言：等级不是前端按位置猜的（B 级不能显示成 A）
    expect(screen.getByTestId('sovereignty-needs-enable-model').textContent).not.toContain('A 直接切')
  })

  it('展开「需开启」面 ⇒ 给出开关键与是否需要二次认证', async () => {
    await settle()
    await waitFor(() => expect(screen.getByTestId('sovereignty-face-model')).toBeInTheDocument())
    fireEvent.click(screen.getByTestId('sovereignty-face-model').querySelector('button') as HTMLElement)
    const t = screen.getByTestId('sovereignty-howto-model').textContent ?? ''
    expect(t).toContain('二次认证')
    expect(t).toContain('CP_SUBAGENT_LLM_ALLOW')
    expect(t).toContain('B 级')
  })

  it('点主权面 ⇒ 展开"凭什么"（证据 / 证据文件 / 缺口 / 阶段）', async () => {
    await settle()
    await waitFor(() => expect(screen.getByTestId('sovereignty-face-memory_scope')).toBeInTheDocument())
    fireEvent.click(screen.getByTestId('sovereignty-face-memory_scope').querySelector('button') as HTMLElement)
    const text = screen.getByTestId('sovereignty-face-memory_scope').textContent ?? ''
    expect(text).toContain('tenancy 地基在')
    expect(text).toContain('agent/memory/tenancy.py')
    expect(text).toContain('memory_provider 无消费方')
    expect(text).toContain('S3')
  })

  it('记忆档已接线、不再标成"声明字段"（准确性）', async () => {
    await settle()
    const note = screen.getByTestId('assembly-memory-note').textContent ?? ''
    expect(note).toContain('已接线')
    expect(note).not.toContain('无消费者')
  })

  it('主题类：只有 general（默认）⇒ 不发 memory_topics / memory_mode（不假装表态）', async () => {
    await settle()
    expect('memory_mode' in previewJson()).toBe(false)
    expect('memory_topics' in previewJson()).toBe(false)
    expect('memory_scope' in previewJson()).toBe(false)
    // 类选择器始终可用（与记忆档位无关），并如实说明"不勾别的类就不发声明"
    expect(screen.getByTestId('assembly-topic-general')).not.toBeDisabled()
    expect(screen.getByTestId('assembly-topic-hint')).toBeInTheDocument()
  })

  it('主题类：勾了别的类 ⇒ 发顶层 memory_topics（与记忆档位无关），预览=请求体', async () => {
    await settle()
    fireEvent.change(screen.getByTestId('assembly-name'), { target: { value: 'cls-1' } })
    // 先加两类，再去掉兜底的 general ⇒ "只装载 ops + knowledge"
    fireEvent.click(screen.getByTestId('assembly-topic-ops'))
    fireEvent.click(screen.getByTestId('assembly-topic-knowledge'))
    fireEvent.click(screen.getByTestId('assembly-topic-general'))

    let preview = previewJson()
    // none 档（不表态）也能声明类 —— 这正是"顶层字段"的意义
    expect('memory_mode' in preview).toBe(false)
    expect(preview.memory_topics).toEqual(['ops', 'knowledge'])
    expect('memory_scope' in preview).toBe(false)

    // 再选 brokered：档位与类是两条独立声明
    fireEvent.change(screen.getByTestId('assembly-memory-mode'), { target: { value: 'brokered' } })
    preview = previewJson()
    expect(preview.memory_mode).toBe('brokered')
    expect(preview.memory_topics).toEqual(['ops', 'knowledge'])

    fireEvent.click(screen.getByTestId('assembly-create'))
    await waitFor(() => expect(postCalls.length).toBe(1))
    expect(postCalls[0].body).toMatchObject({
      memory_mode: 'brokered',
      memory_topics: ['ops', 'knowledge'],
    })
  })

  it('组装台与主线档案同源：显示当前生效主线（active）', async () => {
    await settle()
    await waitFor(() => expect(screen.getByTestId('assembly-active-line').textContent).toContain('engineering'))
  })

  it('「母体生效线」只在一处展示：第 ① 步不再重复（否则看起来像两个开关）', async () => {
    await settle()
    await waitFor(() => expect(screen.getByTestId('assembly-active-line')).toBeInTheDocument())
    // 删掉的是第 ① 步那个重复 span；若有人加回来，这里会红
    expect(screen.queryByTestId('assembly-line-active')).toBeNull()
    // 第 ④ 步的措辞必须点明它管的是母体，且说清 fan_out 的回落（两条入口的既有差异）
    const note = document.getElementById('step-hands')?.textContent ?? ''
    expect(note).toContain('母体')
    expect(note).toContain('fan_out')
    expect(note).not.toContain('本页不提供')
  })

  it('生成成功 ⇒ 显示成功消息', async () => {
    await settle()
    fireEvent.change(screen.getByTestId('assembly-name'), { target: { value: 'sovereign-2' } })
    fireEvent.click(screen.getByTestId('assembly-create'))
    await waitFor(() => expect(screen.getByTestId('assembly-message').textContent).toContain('sovereign-2'))
  })
})

  it('选主线：只收窄 —— 预览带 line_id，授予面来自后端投影', async () => {
    await settle()
    fireEvent.change(screen.getByTestId('assembly-line-pick'), { target: { value: 'dev' } })
    await waitFor(() => expect(previewJson().line_id).toBe('dev'))
    await waitFor(() =>
      expect(screen.getByTestId('assembly-line-grant').textContent).toContain('派分身实际能拿到 2 项'))
  })

  it('选零交集主线：如实警告「没有任何工具可用」，不假装能派', async () => {
    await settle()
    fireEvent.change(screen.getByTestId('assembly-line-pick'), { target: { value: 'recon' } })
    await waitFor(() =>
      expect(screen.getByTestId('assembly-line-grant').textContent).toContain('零交集'))
  })

  it('模板钉主线 ⇒ 只收窄：模板/创建体都带 line_id，空则不发明文键', () => {
    // 模板 → 表单 → 两个请求体（保存模板 / 创建分身），一条链路锁死
    const pinned = { id: 't-line', title: '带线模板', capability: { line: 'dev' } }
    const form = { ...EMPTY_ASSEMBLE_FORM, ...templateToForm(pinned) }
    expect(form.lineId).toBe('dev')
    expect(buildCreatePayload(form)).toMatchObject({ line_id: 'dev' })
    expect(buildTemplatePayload(form, { id: 't-line', title: '带线模板' }))
      .toMatchObject({ capability: { line: 'dev' } })
    // 未钉线：不发 capability（"未表态"与"要一条空线"不是一回事）
    const blank = { ...EMPTY_ASSEMBLE_FORM }
    expect(buildCreatePayload(blank)).not.toHaveProperty('line_id')
    expect(buildTemplatePayload(blank, { id: 't', title: 't' })).not.toHaveProperty('capability')
  })

  it('存为模板：只发有消费者的字段（不含工具/技能/窗口）', async () => {
    await settle()
    fireEvent.change(screen.getByTestId('assembly-tpl-id'), { target: { value: 'my-review' } })
    fireEvent.change(screen.getByTestId('assembly-tpl-title'), { target: { value: '我的审查' } })
    fireEvent.change(screen.getByTestId('assembly-role-template'), { target: { value: 'code_review' } })
    fireEvent.click(screen.getByTestId('assembly-permission-write'))
    fireEvent.click(screen.getByTestId('assembly-tpl-save'))
    await waitFor(() => expect(postCalls.some((c) => c.url.includes('/api/subagent/templates'))).toBe(true))
    const body = postCalls.find((c) => c.url.includes('/api/subagent/templates'))!.body as Record<string, unknown>
    // 白名单：只有元数据 + 三个有消费者的段
    expect(Object.keys(body).sort()).toEqual(['description', 'governance', 'id', 'identity', 'runtime', 'schema_version', 'title', 'version'])
    expect(body).not.toHaveProperty('capability')
    expect(body.identity).toMatchObject({ role_template: 'code_review', role_mode: 'template', role_text: '' })
    expect(body.governance).toMatchObject({ permissions: ['read', 'write'], memory_mode: 'none' })
    expect(body.runtime).toMatchObject({ model_id: '', ttl_seconds: 0 })
  })

