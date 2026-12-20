/**
 * 吞噬页 —— 预览 → 去重/重写 → 显式确认 → 落库/草稿。
 *
 * 锁三条安全语义：L2 未重写不可提交；未勾确认不可提交；merge_into 只在 skill 形态提交。
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

const api = vi.hoisted(() => ({
  fetchIngestionSources: vi.fn(),
  previewIngestion: vi.fn(),
  commitIngestion: vi.fn(),
  directIngestion: vi.fn(),
  registerIngestionDraft: vi.fn(),
}))
vi.mock('./api', () => api)

import IngestionPage, { parseUrlLines } from './index'

const SKILL = {
  id: 'alpha', name: 'Alpha', description: '处理 Alpha', version: '1.0.0',
  author: '', category: 'ingested', source: 'ingestion:skill_md', tags: [],
  content_type: 'markdown', scripts: {}, body: '# Alpha',
}

function plan(overrides: Record<string, unknown> = {}) {
  return {
    plan_id: 'ig_1', source: {}, source_ref: 'path:C:/alpha', adapter: 'skill_md',
    adapter_scores: {}, conformance: { level: 'L1', reasons: [] },
    recommendation: { form: 'skill', reason: '适配器可补齐', confidence: 0.6 },
    skill: SKILL, actions: ['预览动作'], warnings: [], requires_rewrite: false,
    requires_confirm: true, rewritten: false, archive_id: '', rewrite_errors: [],
    dedupe: [{
      kind: 'existing', id: 'alpha-old', name: 'Alpha Old', similarity: 0.91,
      action: 'merge', strong: true, matched: [], match: 'content', reason: '内容哈希完全一致',
    }],
    merge_suggestion: {
      target_id: 'alpha-old', target_name: 'Alpha Old', jaccard: 0.91,
      action: 'merge', reason: '内容哈希完全一致',
    },
    raw: {}, ...overrides,
  }
}

function result(overrides: Record<string, unknown> = {}) {
  return {
    plan_id: 'ig_1', skill_id: 'alpha', name: 'Alpha', version: '1.0.0',
    scripts_count: 0, adapter: 'skill_md', conformance: 'L1', warnings: [],
    installed: true, rewritten: false, archive_id: '', merged: false,
    merged_into: '', removed_id: '', queued: true, form: 'skill', draft: false,
    draft_dir: '', stage: 'borrowed', stage_verdict: 'applied', ...overrides,
  }
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  api.fetchIngestionSources.mockReset()
  api.previewIngestion.mockReset()
  api.commitIngestion.mockReset()
  api.directIngestion.mockReset()
  api.registerIngestionDraft.mockReset()
})

function setup() {
  api.fetchIngestionSources.mockResolvedValue({
    roots: [], candidates: [], stats: { roots: 0, candidates: 0, previewable: 0 },
  })
  render(<IngestionPage />)
}

async function previewPlan(p = plan()) {
  api.previewIngestion.mockResolvedValue(p)
  fireEvent.change(screen.getByLabelText('本机路径'), { target: { value: 'C:/alpha' } })
  fireEvent.click(screen.getByRole('button', { name: '预览计划' }))
  await screen.findByText('alpha')
}

describe('IngestionPage', () => {
  it('可切到存量治理 Tab', async () => {
    setup()
    await waitFor(() => expect(api.fetchIngestionSources).toHaveBeenCalled())
    fireEvent.click(screen.getByRole('tab', { name: '存量治理' }))
    expect(screen.getByText('存量资产治理')).toBeTruthy()
    expect(screen.getByRole('button', { name: '盘点并生成计划' })).toBeTruthy()
  })

  it('首屏显示唯一获取入口与来源方式', async () => {
    setup()
    expect(screen.getByRole('heading', { name: '能力获取' })).toBeTruthy()
    expect(screen.getByRole('tab', { name: '本机路径' })).toBeTruthy()
    expect(screen.getByRole('tab', { name: '粘贴文本' })).toBeTruthy()
    await waitFor(() => expect(api.fetchIngestionSources).toHaveBeenCalled())
  })

  it('预览后显示 L1、去重建议与合并目标', async () => {
    setup()
    await previewPlan()
    expect(api.previewIngestion).toHaveBeenCalledWith({ path: 'C:/alpha' }, false)
    expect(screen.getAllByText('L1').length).toBeGreaterThan(0)
    expect(screen.getAllByText('alpha-old').length).toBeGreaterThan(0)
    expect(screen.getByText('建议合并到')).toBeTruthy()
  })

  it('L2 必须走 LLM 重写，重写后再提交', async () => {
    setup()
    const l2 = plan({
      conformance: { level: 'L2', reasons: ['不符合'] }, requires_rewrite: true,
      skill: null, recommendation: { form: 'skill', reason: '需重写', confidence: 0.3 },
      dedupe: [], merge_suggestion: null,
    })
    api.previewIngestion.mockResolvedValueOnce(l2).mockResolvedValueOnce(plan({ rewritten: true, archive_id: 'ir_1' }))
    fireEvent.change(screen.getByLabelText('本机路径'), { target: { value: 'C:/doc' } })
    fireEvent.click(screen.getByRole('button', { name: '预览计划' }))
    await screen.findAllByText('需重写')
    const rewrite = screen.getByRole('button', { name: 'LLM 重写并预览' })
    fireEvent.click(rewrite)
    await waitFor(() => expect(api.previewIngestion).toHaveBeenLastCalledWith({ path: 'C:/doc' }, true))
    await screen.findByText('alpha')
  })

  it('未勾确认不可提交；勾选后以 draft_only 生成技能草稿', async () => {
    setup()
    await previewPlan()
    const commit = screen.getByRole('button', { name: '生成技能草稿' }) as HTMLButtonElement
    expect(commit.disabled, '未确认就允许落库，是很贵的误点').toBe(true)

    fireEvent.click(screen.getByLabelText('我已核对预览计划'))
    await waitFor(() => expect(commit.disabled).toBe(false))

    // S5：能力获取页不再安装/合并 —— 只产出草稿，登记/启用走转化评审
    api.commitIngestion.mockResolvedValue(result({ draft: true, installed: false, queued: false, draft_dir: 'data/ingestion/drafts/ing_x' }))
    fireEvent.click(commit)
    await waitFor(() => expect(api.commitIngestion).toHaveBeenCalledWith({
      source: { path: 'C:/alpha' }, plan_id: 'ig_1', confirm: true,
      form: 'skill', draft_only: true,
    }))
    expect(await screen.findByText('草稿')).toBeTruthy()
  })

  it('推荐工作流时解释"骨架草稿"，并可一键改为按技能草稿', async () => {
    setup()
    await previewPlan(plan({
      recommendation: { form: 'workflow', reason: '正文有 3 个稳定编号步骤且无脚本', confidence: 0.55 },
    }))
    // 预览后表单默认仍是技能；工作流推荐只作为建议 + 明确后果说明
    expect((screen.getByLabelText('落库形态') as HTMLSelectElement).value).toBe('skill')
    expect(screen.getAllByText(/只产出/).length).toBeGreaterThan(0)
    fireEvent.click(screen.getByRole('button', { name: '采用（生成骨架草稿）' }))
    await waitFor(() => expect((screen.getByLabelText('落库形态') as HTMLSelectElement).value).toBe('workflow'))
    fireEvent.click(screen.getByRole('button', { name: '改为按技能草稿' }))
    await waitFor(() => expect((screen.getByLabelText('落库形态') as HTMLSelectElement).value).toBe('skill'))
  })

  it('未勾确认时给出可读的原因（不是死的灰按钮）', async () => {
    setup()
    await previewPlan()
    expect(screen.getByText(/先勾选上方「我已核对预览计划」/)).toBeTruthy()
  })

  it('切到 tool 形态后也只提交草稿（draft_only，无 merge_into）', async () => {
    setup()
    await previewPlan()
    fireEvent.change(screen.getByLabelText('落库形态'), { target: { value: 'tool' } })
    fireEvent.click(screen.getByLabelText('我已核对预览计划'))
    fireEvent.click(screen.getByRole('button', { name: '生成工具草稿' }))
    await waitFor(() => expect(api.commitIngestion).toHaveBeenCalledWith({
      source: { path: 'C:/alpha' }, plan_id: 'ig_1', confirm: true, form: 'tool', draft_only: true,
    }))
  })

  it('直通：一次调用出草稿（allow_rewrite=true，仍只落草稿）', async () => {
    setup()
    api.directIngestion.mockResolvedValue({
      result: result({ draft: true, installed: false, queued: false, skill_id: 'alpha', draft_dir: 'data/ingestion/drafts/ing_x' }),
      plan: { plan_id: 'ig_1', level: 'L2', adapter: 'docs', rewritten: true, dedupe: [], warnings: [], merge_suggestion: null },
    })
    fireEvent.click(screen.getByRole('tab', { name: '粘贴文本' }))
    fireEvent.change(screen.getByLabelText('粘贴文档或提示词'), { target: { value: '把会议记录整理成待办' } })
    fireEvent.click(screen.getByRole('button', { name: '直通生成草稿' }))
    await waitFor(() => expect(api.directIngestion).toHaveBeenCalledWith(expect.objectContaining({
      text: '把会议记录整理成待办', form: 'skill', allow_rewrite: true, confirm: true,
    })))
    expect(await screen.findByText(/已直通生成草稿/)).toBeTruthy()
    expect(api.commitIngestion).not.toHaveBeenCalled()
  })

  it('批量获取：勾选多条 → 逐条预览 + 只生成草稿（不安装/不注册/不启用）', async () => {
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true)
    api.fetchIngestionSources.mockResolvedValue({
      roots: [], stats: { roots: 0, candidates: 2, previewable: 2 },
      candidates: [
        { root: 'C:/root', ecosystem: 'claude', name: 'alpha', path: 'C:/root/alpha/SKILL.md', kind: 'skill', formats: [], previewable: true, symlink: false, warnings: [] },
        { root: 'C:/root', ecosystem: 'claude', name: 'beta', path: 'C:/root/beta/SKILL.md', kind: 'skill', formats: [], previewable: true, symlink: false, warnings: [] },
      ],
    })
    api.previewIngestion.mockResolvedValue(plan())
    api.commitIngestion.mockResolvedValue(result({ draft: true, installed: false, queued: false, draft_dir: 'data/ingestion/drafts/x' }))
    render(<IngestionPage />)
    await screen.findByLabelText('批量选择 alpha')
    const batchBtn = screen.getByRole('button', { name: '批量生成草稿' }) as HTMLButtonElement
    expect(batchBtn.disabled).toBe(true)
    fireEvent.click(screen.getByLabelText('批量选择 alpha'))
    fireEvent.click(screen.getByLabelText('批量选择 beta'))
    await waitFor(() => expect(batchBtn.textContent).toContain('（2）'))
    fireEvent.click(batchBtn)
    await waitFor(() => expect(api.commitIngestion).toHaveBeenCalledTimes(2))
    expect(api.commitIngestion).toHaveBeenCalledWith(expect.objectContaining({ draft_only: true, form: 'skill', confirm: true }))
    expect(confirmSpy).toHaveBeenCalled()
    confirmSpy.mockRestore()
  })

  it('批量获取：L2 候选会自动重写；重写仍不过才跳过', async () => {
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true)
    api.fetchIngestionSources.mockResolvedValue({
      roots: [], stats: { roots: 0, candidates: 1, previewable: 1 },
      candidates: [
        { root: 'C:/root', ecosystem: 'claude', name: 'gamma', path: 'C:/root/gamma/SKILL.md', kind: 'skill', formats: [], previewable: true, symlink: false, warnings: [] },
      ],
    })
    api.previewIngestion.mockResolvedValue(plan({ requires_rewrite: true }))
    render(<IngestionPage />)
    await screen.findByLabelText('批量选择 gamma')
    fireEvent.click(screen.getByLabelText('批量选择 gamma'))
    fireEvent.click(screen.getByRole('button', { name: '批量生成草稿' }))
    await screen.findByText('跳过')
    // 自动化：先普通预览，再自动带 rewrite 预览一次；仍不过才跳过
    expect(api.previewIngestion).toHaveBeenCalledTimes(2)
    expect(api.previewIngestion).toHaveBeenLastCalledWith({ path: 'C:/root/gamma/SKILL.md' }, true)
    expect(api.commitIngestion).not.toHaveBeenCalled()
    confirmSpy.mockRestore()
  })

  it('批量获取：L2 自动重写通过后照样出草稿（不用回头单条处理）', async () => {
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true)
    api.fetchIngestionSources.mockResolvedValue({
      roots: [], stats: { roots: 0, candidates: 1, previewable: 1 },
      candidates: [
        { root: 'C:/root', ecosystem: 'claude', name: 'delta', path: 'C:/root/delta/SKILL.md', kind: 'doc', formats: [], previewable: true, symlink: false, warnings: [] },
      ],
    })
    api.previewIngestion
      .mockResolvedValueOnce(plan({ requires_rewrite: true }))
      .mockResolvedValueOnce(plan({ requires_rewrite: false, rewritten: true, archive_id: 'ir_9' }))
    api.commitIngestion.mockResolvedValue(result({ draft: true, installed: false, queued: false, draft_dir: 'data/ingestion/drafts/delta' }))
    render(<IngestionPage />)
    await screen.findByLabelText('批量选择 delta')
    fireEvent.click(screen.getByLabelText('批量选择 delta'))
    fireEvent.click(screen.getByRole('button', { name: '批量生成草稿' }))
    await waitFor(() => expect(api.commitIngestion).toHaveBeenCalledWith(expect.objectContaining({
      archive_id: 'ir_9', draft_only: true, confirm: true, form: 'skill',
    })))
    expect(await screen.findByText('草稿（自动重写）')).toBeTruthy()
    confirmSpy.mockRestore()
  })

  it('候选惰加载：首屏 50 条 → 加载更多 → 全部展开（不再硬截断 60 条）', async () => {
    const many = Array.from({ length: 120 }, (_, i) => ({
      root: 'C:/root', ecosystem: 'claude', name: 'cand' + i, path: 'C:/root/cand' + i + '/SKILL.md',
      kind: 'skill', formats: [], previewable: true, symlink: false, warnings: [],
    }))
    api.fetchIngestionSources.mockResolvedValue({
      roots: [], stats: { roots: 0, candidates: 120, previewable: 120 }, candidates: many,
    })
    render(<IngestionPage />)
    await screen.findByLabelText('批量选择 cand0')
    const shown = () => screen.queryAllByLabelText(/批量选择/).length
    expect(shown()).toBe(50)
    expect(screen.getByText(/已显示 50 \/ 120 条/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /加载更多/ }))
    await waitFor(() => expect(shown()).toBe(100))
    fireEvent.click(screen.getByRole('button', { name: '全部展开' }))
    await waitFor(() => expect(shown()).toBe(120))
    expect(screen.getByText('已全部显示')).toBeTruthy()
  })

  it('「探测本机源」在能力获取源卡片右侧（不是页头全局动作）', async () => {
    setup()
    await waitFor(() => expect(api.fetchIngestionSources).toHaveBeenCalledTimes(1))
    const card = screen.getByText('能力获取源').closest('div')?.parentElement
    const btn = screen.getByRole('button', { name: '探测本机源' })
    expect(card?.contains(btn)).toBe(true)
    fireEvent.click(btn)
    await waitFor(() => expect(api.fetchIngestionSources).toHaveBeenCalledTimes(2))
  })

  it('点候选即自动预览（省掉「先填路径再点预览」两次操作）', async () => {
    api.fetchIngestionSources.mockResolvedValue({
      roots: [], stats: { roots: 0, candidates: 1, previewable: 1 },
      candidates: [
        { root: 'C:/root', ecosystem: 'claude', name: 'epsilon', path: 'C:/root/epsilon/SKILL.md', kind: 'skill', formats: [], previewable: true, symlink: false, warnings: [] },
      ],
    })
    api.previewIngestion.mockResolvedValue(plan())
    render(<IngestionPage />)
    fireEvent.click(await screen.findByText('epsilon'))
    await waitFor(() => expect(api.previewIngestion).toHaveBeenCalledWith({ path: 'C:/root/epsilon/SKILL.md' }, false))
    expect((screen.getByLabelText('本机路径') as HTMLInputElement).value).toBe('C:/root/epsilon/SKILL.md')
  })

  it('联机帮助：手册给出 7 站链路、自动/手动步骤清单，并可直达评审', async () => {
    setup()
    fireEvent.click(screen.getByRole('button', { name: '使用手册' }))
    const dlg = await screen.findByRole('dialog', { name: '能力获取使用手册' })
    expect(dlg.querySelectorAll('[data-cp-help-stations="true"] > li').length).toBe(7)
    // 3 站自动（判定 / 重写 / 落草稿）、4 站要人点（入口 / 评审 / 登记 / 启用）
    expect(screen.getAllByText('自动').length).toBe(3)
    expect(screen.getAllByText('需要你点').length).toBe(4)
    expect(screen.getByText(/你要操作的步骤/)).toBeTruthy()
    expect(screen.getByText(/从入口材料到最终能力/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '去转化评审' }))
    await waitFor(() => expect(screen.queryByRole('dialog', { name: '能力获取使用手册' })).toBeNull())
    expect(screen.getByRole('tab', { name: '转化评审' }).getAttribute('aria-selected')).toBe('true')
  })
})

  it('次要链接「先看能力卡」：直接落在「元生功能」，且不先拉一遍技能卡', async () => {
    // 【2026-12-10】能力卡的主入口在技能中心（导航唯一）；获取页只放一条**次要链接**，
    //   回答"要不要导入、会不会和元生功能重复"。判据两面：
    //   ① 打开后 Tab 必须是「元生功能」（点进来就是为了看重叠，不该再让他点一次）；
    //   ② 只请求 native-functions，**不请求 /cards** —— 否则等于多拉一份用不上的数据。
    setup()
    const fetchMock = vi.fn(async (url: string) => ({
      ok: true,
      status: 200,
      json: async () => (String(url).includes('native-functions')
        ? { ok: true, groups: [], overlaps: [], stats: null, vector: null, vector_overlaps: [] }
        : { ok: true, cards: [] }),
    }))
    vi.stubGlobal('fetch', fetchMock)

    fireEvent.click(await screen.findByRole('button', { name: '先看能力卡元生功能与重叠' }))
    expect(await screen.findByText('我到底有哪些能力')).toBeTruthy()
    await waitFor(() => {
      expect(screen.getByRole('tab', { name: /元生功能/ }).getAttribute('aria-selected')).toBe('true')
    })
    const urls = fetchMock.mock.calls.map((c) => String(c[0]))
    expect(urls.some((u) => u.includes('native-functions'))).toBe(true)
    expect(urls.some((u) => u.includes('/api/skills-mgmt/cards'))).toBe(false)
  })


describe('IngestionPage URL 与万能能力转化器', () => {
  it('URL 来源 Tab：填 url 后预览传 {url}', async () => {
    setup()
    await waitFor(() => expect(api.fetchIngestionSources).toHaveBeenCalled())
    fireEvent.click(screen.getByRole('tab', { name: 'URL 来源' }))
    fireEvent.change(screen.getByLabelText('URL 来源'), { target: { value: 'https://github.com/o/r/archive.zip' } })
    api.previewIngestion.mockResolvedValue(plan())
    fireEvent.click(screen.getByRole('button', { name: '预览计划' }))
    await waitFor(() => expect(api.previewIngestion).toHaveBeenCalledWith(
      { url: 'https://github.com/o/r/archive.zip' }, false))
  })

  it('预览计划显示转化裁决 / 能力卡 / 安全体检', async () => {
    setup()
    const p = plan({
      conversion: { decision: 'merge_candidate', label: '互补/相似 → 建议合并', target_id: 'alpha-old',
        reason: 'Jaccard 0.9', next_step: '选择 merge_into 目标' },
      capability_card: { schema: 'x', id: 'alpha', name: 'Alpha', description: 'd', version: '1.0.0',
        author: '', source: '', adapter: 'skill_md', license: 'MIT', runtime: ['python'],
        python_scripts: ['run.py'], node_scripts: [], assets: { count: 0, bytes: 0, by_top: {}, by_ext: {}, names: [] },
        body_chars: 10, requires: ['Python 运行时'] },
      security: { schema: 'x', blocked: false, risk: 'low', score: 100, counts: {},
        findings: [], scanned_parts: 1, note: 'n' },
    })
    api.previewIngestion.mockResolvedValue(p)
    fireEvent.change(screen.getByLabelText('本机路径'), { target: { value: 'C:/alpha' } })
    fireEvent.click(screen.getByRole('button', { name: '预览计划' }))
    expect(await screen.findByText('转化裁决')).toBeTruthy()
    expect(screen.getByText('互补/相似 → 建议合并')).toBeTruthy()
    expect(screen.getByText(/能力卡 · 运行时 python/)).toBeTruthy()
    expect(screen.getByText(/安全体检 · low · 100 分/)).toBeTruthy()
  })
})

describe('2026-12-19 转换过程透明化 / 记忆草稿归位 / 一键启用', () => {
  it('预览上方展示转换过程 8 步（ConversionFlow）', async () => {
    setup()
    await previewPlan(plan({ conversion: { decision: 'new_draft', label: '全新能力 → 新建草稿', target_id: '', reason: '无重复', next_step: '生成草稿' } }))
    expect(screen.getByTestId('conversion-flow')).toBeTruthy()
    expect(screen.getByText('转换过程')).toBeTruthy()
    expect(screen.getByText('④ 对比裁决')).toBeTruthy()
  })

  it('结果卡片可一键「登记并启用」（draft_id 来自 commit 结果）', async () => {
    setup()
    await previewPlan()
    fireEvent.click(screen.getByLabelText('我已核对预览计划'))
    api.commitIngestion.mockResolvedValue(result({ draft: true, draft_id: 'draft_1', installed: false, queued: false }))
    api.registerIngestionDraft.mockResolvedValue({ skill_id: 'alpha' })
    fireEvent.click(screen.getByRole('button', { name: '生成技能草稿' }))
    const btn = await screen.findByRole('button', { name: '登记并启用' })
    const spy = vi.spyOn(window, 'confirm').mockReturnValue(true)
    fireEvent.click(btn)
    await waitFor(() => expect(api.registerIngestionDraft).toHaveBeenCalledWith('draft_1', true))
    expect(await screen.findByText(/登记并启用成功/)).toBeTruthy()
    spy.mockRestore()
  })

  it('「从记忆生成技能草稿」不在能力获取页签，已移到过程蒸馏页签', async () => {
    setup()
    expect(screen.queryByText('从记忆生成技能草稿')).toBeNull()
    fireEvent.click(screen.getByRole('tab', { name: '过程蒸馏' }))
    expect(await screen.findByText('从记忆生成技能草稿')).toBeTruthy()
  })
})
describe('2026-12-20 批量多来源转化（URL 多行 / 商店多选）', () => {
  it('parseUrlLines：按行去重、去空白', () => {
    expect(parseUrlLines(' https://a/x.zip \n\nhttps://b/y.zip\nhttps://a/x.zip\n')).toEqual([
      'https://a/x.zip', 'https://b/y.zip',
    ])
  })

  it('URL 多行 → 批量生成草稿：逐条 preview + commit（draft_only）', async () => {
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true)
    setup()
    await waitFor(() => expect(api.fetchIngestionSources).toHaveBeenCalled())
    fireEvent.click(screen.getByRole('tab', { name: 'URL 来源' }))
    fireEvent.change(screen.getByLabelText('URL 来源'), {
      target: { value: 'https://a.example/x.zip\nhttps://b.example/y.zip' },
    })
    expect((screen.getByRole('button', { name: '批量生成 URL 草稿' }) as HTMLButtonElement).textContent).toContain('（2）')
    api.previewIngestion.mockResolvedValue(plan())
    api.commitIngestion.mockResolvedValue(result({ draft: true, installed: false, queued: false, draft_dir: 'data/ingestion/drafts/x' }))
    fireEvent.click(screen.getByRole('button', { name: '批量生成 URL 草稿' }))
    await waitFor(() => expect(api.commitIngestion).toHaveBeenCalledTimes(2))
    expect(api.previewIngestion).toHaveBeenNthCalledWith(1, { url: 'https://a.example/x.zip' })
    expect(api.previewIngestion).toHaveBeenNthCalledWith(2, { url: 'https://b.example/y.zip' })
    expect(api.commitIngestion).toHaveBeenCalledWith(expect.objectContaining({
      source: { url: 'https://a.example/x.zip' }, draft_only: true, confirm: true, form: 'skill',
    }))
    expect(api.commitIngestion).toHaveBeenCalledWith(expect.objectContaining({
      source: { url: 'https://b.example/y.zip' }, draft_only: true,
    }))
    expect(screen.getByText(/批量结果（2）/)).toBeTruthy()
    expect(screen.getAllByText('草稿').length).toBeGreaterThan(0)
    confirmSpy.mockRestore()
  })

  it('URL 多行 → 批量里 L2 自动重写（第二次 preview 带 rewrite=true）', async () => {
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true)
    setup()
    await waitFor(() => expect(api.fetchIngestionSources).toHaveBeenCalled())
    fireEvent.click(screen.getByRole('tab', { name: 'URL 来源' }))
    fireEvent.change(screen.getByLabelText('URL 来源'), { target: { value: 'https://a.example/doc.md\nhttps://b.example/doc.md' } })
    api.previewIngestion
      .mockResolvedValueOnce(plan({ requires_rewrite: true, skill: null }))
      .mockResolvedValueOnce(plan({ rewritten: true, archive_id: 'ir_u1' }))
      .mockResolvedValueOnce(plan())
    api.commitIngestion.mockResolvedValue(result({ draft: true, rewritten: true, installed: false, queued: false }))
    fireEvent.click(screen.getByRole('button', { name: '批量生成 URL 草稿' }))
    await waitFor(() => expect(api.commitIngestion).toHaveBeenCalledTimes(2))
    expect(api.previewIngestion).toHaveBeenNthCalledWith(2, { url: 'https://a.example/doc.md' }, true)
    expect(api.commitIngestion).toHaveBeenNthCalledWith(1, expect.objectContaining({ archive_id: 'ir_u1', draft_only: true }))
    confirmSpy.mockRestore()
  })

  it('多行时单条「预览第 1 条」只用第 1 条 URL；只有 1 条时按钮仍叫「预览计划」', async () => {
    setup()
    await waitFor(() => expect(api.fetchIngestionSources).toHaveBeenCalled())
    fireEvent.click(screen.getByRole('tab', { name: 'URL 来源' }))
    fireEvent.change(screen.getByLabelText('URL 来源'), { target: { value: 'https://a.example/x.zip\nhttps://b.example/y.zip' } })
    api.previewIngestion.mockResolvedValue(plan())
    fireEvent.click(screen.getByRole('button', { name: '预览第 1 条' }))
    await waitFor(() => expect(api.previewIngestion).toHaveBeenCalledWith({ url: 'https://a.example/x.zip' }, false))
    expect(screen.getByRole('button', { name: '批量生成 URL 草稿' })).toBeTruthy()
  })

  it('商店发现多选 → 批量回填 URL 来源 → 批量生成草稿（每行一个）', async () => {
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true)
    setup()
    await waitFor(() => expect(api.fetchIngestionSources).toHaveBeenCalled())
    const fetchMock = vi.fn(async (url: string) => ({
      ok: true, status: 200,
      json: async () => (String(url).includes('/api/ingestion/store/search')
        ? { data: { count: 2, results: [
            { store: 'clawhub', id: 'clawhub:a', name: 'Pdf', download_url: 'https://clawhub.ai/api/v1/download?slug=pdf' },
            { store: 'github', id: 'github:o/r', name: 'Repo', download_url: 'https://codeload.github.com/o/r/zip/refs/heads/main' },
          ], errors: [] } }
        : {}),
    }))
    vi.stubGlobal('fetch', fetchMock)
    fireEvent.click(screen.getByRole('button', { name: '打开商店发现' }))
    fireEvent.change(await screen.findByLabelText('搜索技能商店'), { target: { value: 'pdf' } })
    fireEvent.click(screen.getByRole('button', { name: '搜索商店' }))
    await screen.findByText('Pdf')
    fireEvent.click(screen.getByLabelText('批量选择商店结果 Pdf'))
    fireEvent.click(screen.getByLabelText('批量选择商店结果 Repo'))
    fireEvent.click(screen.getByRole('button', { name: '批量选为 URL 来源' }))
    const ta = screen.getByLabelText('URL 来源') as HTMLTextAreaElement
    expect(ta.value).toContain('https://clawhub.ai/api/v1/download?slug=pdf')
    expect(ta.value).toContain('https://codeload.github.com/o/r/zip/refs/heads/main')
    api.previewIngestion.mockResolvedValue(plan())
    api.commitIngestion.mockResolvedValue(result({ draft: true, installed: false, queued: false }))
    fireEvent.click(screen.getByRole('button', { name: '批量生成 URL 草稿' }))
    await waitFor(() => expect(api.commitIngestion).toHaveBeenCalledTimes(2))
    confirmSpy.mockRestore()
  })

  it('本机源显示全部智能体：WorkBuddy / Cherry Studio / Qoder / 炉子 都有可读名字', async () => {
    api.fetchIngestionSources.mockResolvedValue({
      roots: [
        { ecosystem: 'claude', path: 'C:/u/.claude/skills', source: 'default', exists: true, error: '', candidates: 1 },
        { ecosystem: 'workbuddy', path: 'C:/u/.workbuddy/skills', source: 'default', exists: true, error: '', candidates: 7 },
        { ecosystem: 'cherrystudio', path: 'C:/app/CherryStudio/Data/Skills', source: 'default', exists: true, error: '', candidates: 18 },
        { ecosystem: 'qoder', path: 'C:/u/.qoder/skills', source: 'default', exists: true, error: '', candidates: 1 },
        { ecosystem: 'luzi', path: 'C:/u/.luzi/staging/imports', source: 'default', exists: true, error: '', candidates: 0 },
      ],
      stats: { roots: 5, candidates: 27, previewable: 27 },
      candidates: [],
    })
    render(<IngestionPage />)
    expect(await screen.findByText(/WorkBuddy · 7 项/)).toBeTruthy()
    expect(screen.getByText(/Cherry Studio · 18 项/)).toBeTruthy()
    expect(screen.getByText(/Qoder · 1 项/)).toBeTruthy()
    expect(screen.getByText(/炉子 · 0 项/)).toBeTruthy()
  })
})
