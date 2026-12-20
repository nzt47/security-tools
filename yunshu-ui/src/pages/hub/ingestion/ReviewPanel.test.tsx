/**
 * 转化评审（2026-12-20 合并草稿评审 + 转化队列）测试。
 *
 * 主列表读统一作业台账 jobs；草稿 manifest 只按 job.source_ref join 出来当详情
 * （安全 / 裁决 / 绑定 / AI 实现）。状态一律以 jobs 为准。
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'

const api = vi.hoisted(() => ({ hubGet: vi.fn(), hubPost: vi.fn(), hubDelete: vi.fn() }))
vi.mock('../components/ui', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  hubGet: api.hubGet,
  hubPost: api.hubPost,
  hubDelete: api.hubDelete,
}))

import ReviewPanel from './ReviewPanel'

afterEach(() => {
  cleanup()
  api.hubGet.mockReset()
  api.hubPost.mockReset()
  api.hubDelete.mockReset()
  vi.unstubAllGlobals()
})

const job = (o: Record<string, unknown> = {}) => ({
  job_id: 'ingestion:ing_x', source: 'ingestion', source_ref: 'ing_x', form: 'skill',
  title: '演示技能', status: 'candidate', updated_at: '2026-12-20T01:00:00+08:00',
  ...o,
})
/** 与组件同一展示口径（本地时间 YYYY-MM-DD HH:mm），按运行环境的本地时区换算期望值。
 *  不能写死 '2026-12-20 01:00'：CI 的 ubuntu runner 是 UTC，+08:00 会被显示成 12-19 17:00，
 *  这条测试曾因此在「yunshu-ui 前端测试」里长期红（本机中国时区则通过）。 */
const localStamp = (iso: string) => {
  const d = new Date(iso)
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}
const draft = (o: Record<string, unknown> = {}) => ({
  draft_id: 'ing_x', form: 'skill', status: 'draft', skill_name: '演示技能',
  security: { blocked: false, risk: 'low', score: 100, findings: [] },
  conversion: { decision: 'new_draft', label: '全新能力 → 新建草稿', reason: '未发现重复' },
  ...o,
})

function setup(jobs: unknown[], drafts: unknown[]) {
  api.hubGet.mockImplementation((url: string) => {
    const u = String(url)
    if (u.includes('/text?file=')) {
      const file = u.includes('file=CARD.md') ? 'CARD.md' : 'SKILL.md'
      return Promise.resolve({ data: { text: { draft_id: 'ing_x', file, text: file === 'CARD.md' ? '# CARD 卡片' : '# SKILL 正文', bytes: 12, truncated: false } } })
    }
    if (u.startsWith('/api/skills-mgmt/transforms')) return Promise.resolve({ ok: true, jobs })
    if (u.startsWith('/api/ingestion/drafts')) return Promise.resolve({ data: { items: drafts } })
    return Promise.reject(new Error('unexpected ' + url))
  })
  api.hubPost.mockResolvedValue({ ok: true })
  api.hubDelete.mockResolvedValue({ ok: true })
}

describe('ReviewPanel · 转化评审统一列表', () => {
  it('以 jobs 为主列表：标题 / 来源 / 形态 / 状态 / 安全 / 裁决 / 更新时间都在一行', async () => {
    setup([job()], [draft()])
    render(<ReviewPanel />)
    expect(await screen.findByText('演示技能')).toBeTruthy()
    expect(screen.getAllByText('能力获取').length).toBeGreaterThan(0)
    expect(screen.getAllByText('技能').length).toBeGreaterThan(0)
    expect(screen.getAllByText('candidate').length).toBeGreaterThan(0)
    expect(screen.getByText('待评审')).toBeTruthy()
    expect(screen.getByText('安全 low 100')).toBeTruthy()
    expect(screen.getByText('全新能力 → 新建草稿')).toBeTruthy()
    expect(screen.getByText(localStamp('2026-12-20T01:00:00+08:00'))).toBeTruthy()
    expect(screen.getByRole('button', { name: '打开详情 演示技能' })).toBeTruthy()
  })

  it('打开详情抽屉：安全体检、裁决、能力卡、草稿目录都可见（不再单开草稿 Tab）', async () => {
    setup([job()], [draft({
      draft_dir: 'C:/repo/data/ingestion/drafts/ing_x',
      security: { blocked: false, risk: 'medium', score: 85, findings: [{ severity: 'warn', code: 'SEC_DEMO', message: '示例告警', path: 'skill.body' }] },
      capability_card: { runtime: ['python'], assets: { count: 2, bytes: 128 } },
    })])
    render(<ReviewPanel />)
    fireEvent.click(await screen.findByRole('button', { name: '打开详情 演示技能' }))
    const dlg = await screen.findByRole('dialog', { name: '转化详情：演示技能' })
    const text = dlg.textContent ?? ''
    expect(text).toContain('安全体检')
    expect(text).toContain('示例告警')
    expect(text).toContain('转化裁决')
    expect(text).toContain('未发现重复'.length ? '全新能力 → 新建草稿' : '')
    expect(text).toContain('能力卡')
    expect(text).toContain('C:/repo/data/ingestion/drafts/ing_x')
    fireEvent.click(within(dlg).getByRole('button', { name: '关闭' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })

  it('候选行内「登记」走唯一草稿端点，{enable:false}；「登记并启用」要 confirm 且 enable:true', async () => {
    setup([job()], [draft()])
    render(<ReviewPanel />)
    fireEvent.click(await screen.findByRole('button', { name: '登记 演示技能' }))
    await waitFor(() => expect(api.hubPost).toHaveBeenCalled())
    let [url, body] = api.hubPost.mock.calls.at(-1) as [string, Record<string, unknown>]
    expect(String(url)).toContain('/api/ingestion/drafts/ing_x/register')
    expect(body).toMatchObject({ enable: false, confirm: false })

    vi.stubGlobal('confirm', vi.fn(() => true))
    fireEvent.click(screen.getByRole('button', { name: '登记并启用 演示技能' }))
    await waitFor(() => expect(api.hubPost.mock.calls.length).toBeGreaterThan(1))
    ;[url, body] = api.hubPost.mock.calls.at(-1) as [string, Record<string, unknown>]
    expect(String(url)).toContain('/api/ingestion/drafts/ing_x/register')
    expect(body).toMatchObject({ enable: true, confirm: true })
  })

  it('已登记 skill → 行内「启用」POST transforms/enable {job_id, confirm:true}', async () => {
    setup([job({ title: '已登记技能', status: 'registered', target: { kind: 'skill', id: 'registered_sid' } })],
      [draft({ skill_name: '已登记技能', status: 'registered' })])
    api.hubPost.mockResolvedValue({ ok: true, skill_id: 'registered_sid' })
    vi.stubGlobal('confirm', vi.fn(() => true))
    render(<ReviewPanel />)
    fireEvent.click(await screen.findByRole('button', { name: '启用' }))
    await waitFor(() => expect(api.hubPost).toHaveBeenCalledWith('/api/skills-mgmt/transforms/enable',
      { job_id: 'ingestion:ing_x', confirm: true }))
    expect(await screen.findByText(/已启用 registered_sid/)).toBeTruthy()
  })

  it('「显示已归档」开关：请求 include_archived=1，归档行才出现', async () => {
    api.hubGet.mockImplementation((url: string) => {
      if (String(url).includes('include_archived=1')) return Promise.resolve({ ok: true, jobs: [job({ title: '旧归档', status: 'archived' })] })
      if (String(url).startsWith('/api/skills-mgmt/transforms')) return Promise.resolve({ ok: true, jobs: [] })
      return Promise.resolve({ data: { items: [] } })
    })
    render(<ReviewPanel />)
    expect(screen.queryByText('旧归档')).toBeNull()
    fireEvent.click(await screen.findByRole('checkbox', { name: /显示已归档/ }))
    expect(await screen.findByText('旧归档')).toBeTruthy()
    expect(api.hubGet.mock.calls.some((c) => String(c[0]).includes('include_archived=1'))).toBe(true)
    expect(screen.getByRole('button', { name: '取消归档' })).toBeTruthy()
    expect(screen.getByRole('button', { name: '彻底删除' })).toBeTruthy()
  })

  it('归档 / 取消归档都 POST 到统一作业台账端点', async () => {
    setup([job({ title: '待归档' })], [draft({ skill_name: '待归档' })])
    render(<ReviewPanel />)
    fireEvent.click((await screen.findAllByRole('button', { name: '归档' }))[0])
    await waitFor(() => expect(api.hubPost).toHaveBeenCalledWith('/api/skills-mgmt/transforms/jobs/archive',
      { job_id: 'ingestion:ing_x', note: 'UI 归档' }))
  })

  it('彻底删除：先 dry_run 列目录，再 confirm 才落盘', async () => {
    setup([job({ title: '已归档作业', status: 'archived' })], [draft({ skill_name: '已归档作业' })])
    const calls: { url: string; body: Record<string, unknown> }[] = []
    api.hubPost.mockImplementation((url: string, body: Record<string, unknown>) => {
      calls.push({ url, body })
      if (String(url).includes('/jobs/delete') && body?.dry_run) {
        return Promise.resolve({ ok: true, targets: [{ path: 'C:/repo/data/ingestion/drafts/ing_x', exists: true, allowed: true, files: ['card.md'] }] })
      }
      if (String(url).includes('/jobs/delete')) return Promise.resolve({ ok: true, deleted: ['C:/repo/data/ingestion/drafts/ing_x'], skipped: [] })
      return Promise.resolve({ ok: true })
    })
    render(<ReviewPanel />)
    fireEvent.click(await screen.findByRole('button', { name: '彻底删除' }))
    const dialog = await screen.findByRole('dialog')
    expect(dialog.textContent).toContain('C:/repo/data/ingestion/drafts/ing_x')
    expect(dialog.textContent).toContain('card.md')
    expect(calls.every((c) => c.body.dry_run !== false)).toBe(true)
    fireEvent.click(within(dialog).getByRole('button', { name: '彻底删除' }))
    await waitFor(() => expect(calls.some((c) => c.body.dry_run === false && c.body.confirm === true)).toBe(true))
  })

  it('blocked 安全草稿：行内显示已阻断，登记 / 登记并启用禁用', async () => {
    setup([job({ title: '危险技能' })], [draft({
      skill_name: '危险技能',
      security: { blocked: true, risk: 'critical', score: 0, findings: [{ severity: 'critical', code: 'SEC_PROMPT_INJECTION', message: '疑似提示词注入指令', path: 'skill.body' }] },
      conversion: { decision: 'blocked', label: '安全阻断 → 隔离草稿', reason: 'critical' },
    })])
    render(<ReviewPanel />)
    expect(await screen.findByText(/安全 critical 0 · 已阻断/)).toBeTruthy()
    expect(screen.getByText('安全阻断 → 隔离草稿')).toBeTruthy()
    expect((screen.getByRole('button', { name: '登记 危险技能' }) as HTMLButtonElement).disabled).toBe(true)
    expect((screen.getByRole('button', { name: '登记并启用 危险技能' }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('merge_candidate：详情抽屉里显示「合并到建议目标」，POST merge {confirm:true,target_id}', async () => {
    setup([job({ title: '同名技能' })], [draft({
      skill_name: '同名技能', conversion: { decision: 'merge_candidate', label: '互补/相似 → 建议合并', target_id: 'target-skill' },
    })])
    api.hubPost.mockResolvedValue({ data: { result: { merged_into: 'target-skill', removed_id: 'same-name' } } })
    vi.stubGlobal('confirm', vi.fn(() => true))
    render(<ReviewPanel />)
    fireEvent.click(await screen.findByRole('button', { name: '打开详情 同名技能' }))
    const dialog = await screen.findByRole('dialog', { name: '转化详情：同名技能' })
    fireEvent.click(within(dialog).getByRole('button', { name: '合并草稿 ing_x' }))
    await waitFor(() => expect(api.hubPost).toHaveBeenCalled())
    const [url, body] = api.hubPost.mock.calls.at(-1) as [string, Record<string, unknown>]
    expect(String(url)).toContain('/api/ingestion/drafts/ing_x/merge')
    expect(body).toMatchObject({ confirm: true, target_id: 'target-skill' })
    expect(await screen.findByText(/已合并到 target-skill/)).toBeTruthy()
  })

  it('workflow 详情抽屉：显示绑定计数；AI 绑定先预览建议再写回', async () => {
    setup([job({ title: '工作流演示', form: 'workflow' })], [draft({
      skill_name: '工作流演示', form: 'workflow', bound_steps: 10, total_steps: 19,
    })])
    const f = vi.fn(async (url: string) => {
      if (url.endsWith('/autobind')) {
        return { ok: true, json: async () => ({ data: { report: { bound: 19, total: 19, model: 'fake', llm_steps: 9, unbound: [] } } }) }
      }
      return { ok: false, json: async () => ({ detail: 'unexpected' }) }
    })
    vi.stubGlobal('fetch', f)
    render(<ReviewPanel />)
    fireEvent.click(await screen.findByRole('button', { name: '打开详情 工作流演示' }))
    const dialog = await screen.findByRole('dialog', { name: '转化详情：工作流演示' })
    expect(dialog.textContent).toContain('绑定 10/19')
    fireEvent.click(within(dialog).getByRole('button', { name: 'AI 绑定 ing_x' }))
    expect(await screen.findByText(/AI 建议：落地/)).toBeTruthy()
    expect(screen.getAllByText(/19\/19/).length).toBeGreaterThan(0)
    expect(screen.getAllByText(/9 步为 LLM 步骤/).length).toBeGreaterThan(0)
  })

  it('tool 详情抽屉：AI 实现先校验 → 应用实现 → 仍可登记（enable=true 需确认）', async () => {
    setup([job({ title: '演示工具', form: 'tool' })], [draft({ skill_name: '演示工具', form: 'tool' })])
    const f = vi.fn(async (url: string, init?: RequestInit) => {
      if (url.endsWith('/implement')) {
        const b = JSON.parse(String(init?.body || '{}'))
        if (b.apply) return { ok: true, json: async () => ({ data: { saved: { ok: true } } }) }
        return { ok: true, json: async () => ({ data: { validation: { ok: true, errors: [], warnings: [] }, code: 'def demo_tool(**kwargs): pass' } }) }
      }
      return { ok: false, json: async () => ({ detail: 'unexpected' }) }
    })
    vi.stubGlobal('fetch', f)
    vi.stubGlobal('confirm', vi.fn(() => true))
    render(<ReviewPanel />)
    fireEvent.click(await screen.findByRole('button', { name: '打开详情 演示工具' }))
    const dialog = await screen.findByRole('dialog', { name: '转化详情：演示工具' })
    fireEvent.click(within(dialog).getByRole('button', { name: 'AI 实现 ing_x' }))
    expect(await screen.findByText(/静态校验通过/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '应用实现 ing_x' }))
    expect(await screen.findByText(/已写回实现草稿/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '登记并启用草稿 ing_x' }))
    await waitFor(() => expect(api.hubPost).toHaveBeenCalled())
    const [url, body] = api.hubPost.mock.calls.at(-1) as [string, Record<string, unknown>]
    expect(String(url)).toContain('/api/ingestion/drafts/ing_x/register')
    expect(body).toMatchObject({ enable: true, confirm: true })
  })



  it('搜索 + 状态筛选：能缩小 85 条列表，显示计数，并可清除筛选', async () => {
    setup([
      job({ title: 'Alpha 技能', job_id: 'ingestion:ing_a', source_ref: 'ing_a' }),
      job({ title: 'Beta 技能', job_id: 'ingestion:ing_b', source_ref: 'ing_b', status: 'registered' }),
    ], [
      draft({ draft_id: 'ing_a', skill_name: 'Alpha 技能' }),
      draft({ draft_id: 'ing_b', skill_name: 'Beta 技能', status: 'registered' }),
    ])
    render(<ReviewPanel />)
    expect(await screen.findByText('Alpha 技能')).toBeTruthy()
    expect(screen.getByText('显示 2 / 2 条')).toBeTruthy()

    fireEvent.change(screen.getByLabelText('搜索转化作业'), { target: { value: 'beta' } })
    expect(screen.queryByText('Alpha 技能')).toBeNull()
    expect(screen.getByText('Beta 技能')).toBeTruthy()
    expect(screen.getByText('显示 1 / 2 条')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: '清除筛选' }))
    expect(screen.getByText('Alpha 技能')).toBeTruthy()

    fireEvent.change(screen.getByLabelText('按状态筛选'), { target: { value: 'registered' } })
    expect(screen.queryByText('Alpha 技能')).toBeNull()
    expect(screen.getByText('Beta 技能')).toBeTruthy()

    fireEvent.change(screen.getByLabelText('搜索转化作业'), { target: { value: 'no-such-job' } })
    expect(screen.getByText(/没有匹配的作业/)).toBeTruthy()
  })


  it('详情抽屉展示 SKILL.md 正文，并可切换 CARD.md 只读预览', async () => {
    setup([job()], [draft()])
    render(<ReviewPanel />)
    fireEvent.click(await screen.findByRole('button', { name: '打开详情 演示技能' }))
    expect(await screen.findByText('# SKILL 正文')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '查看正文 CARD.md' }))
    expect(await screen.findByText('# CARD 卡片')).toBeTruthy()
    expect(api.hubGet.mock.calls.some((c) => String(c[0]).includes('/api/ingestion/drafts/ing_x/text?file=CARD.md'))).toBe(true)
  })
})
