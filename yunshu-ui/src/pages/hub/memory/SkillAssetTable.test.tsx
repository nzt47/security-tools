import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'

const api = vi.hoisted(() => ({ hubGet: vi.fn(), hubPost: vi.fn(), getEnvelope: vi.fn() }))
vi.mock('../components/ui', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  hubGet: api.hubGet,
  hubPost: api.hubPost,
}))
vi.mock('@/api/envelope', () => ({ getEnvelope: api.getEnvelope }))
vi.mock('@/lib/callability', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  fetchCapabilityManifest: vi.fn(async () => ({ manifest: { skills: [], vocabulary: { mark: [] } }, runtime_skills: [] })),
}))

import SkillAssetTable from './SkillAssetTable'

afterEach(() => {
  cleanup()
  api.hubGet.mockReset()
  api.hubPost.mockReset()
  api.getEnvelope.mockReset()
  vi.unstubAllGlobals()
})

function setup() {
  api.getEnvelope.mockResolvedValue({
    installed: [
      { id: 'alpha', name: 'Alpha', enabled: true, class_name: '交流与人格' },
      { id: 'runtime-only', name: '仅运行时分身', enabled: true, class_name: '未分类' },
    ],
    available: [],
  })
  api.hubGet.mockImplementation(async (url: string) => {
    if (url === '/api/skills-mgmt') {
      return {
        items: [{
          id: 'alpha', name: 'Alpha', description: '资产技能', status: 'published', enabled: true,
          review: { auto_assessed: true, review_verdict: 'ok', security_score: 90, quality_score: 80, compatibility_score: 70 },
        }],
      }
    }
    if (url === '/api/skills-mgmt/classes') return { groups: [{ name: '交流与人格', skills: [{ id: 'alpha' }] }] }
    if (url.includes('/assess/events')) return { records: [] }
    if (url.includes('/review/audit')) return { records: [] }
    return { ok: true }
  })
  vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, json: async () => ({ records: [] }) })))
  render(<SkillAssetTable />)
}

describe('SkillAssetTable（LLM 统一表）', () => {
  it('资产行显示状态/评审/评分，并保留动态中心入口', async () => {
    setup()
    expect(await screen.findByText('Alpha')).toBeTruthy()
    expect(screen.getByText('已自动评估')).toBeTruthy()
    expect(screen.getByText('90/80/70')).toBeTruthy()
    expect(screen.getByRole('button', { name: '动态中心' })).toBeTruthy()
    await waitFor(() => expect(api.hubGet).toHaveBeenCalledWith('/api/skills-mgmt'))
  })

  it('仅运行时的技能也出现在表里，并标明无资产记录', async () => {
    setup()
    expect(await screen.findByText('仅运行时分身')).toBeTruthy()
    expect(screen.getByText('仅运行时·无资产记录')).toBeTruthy()
    expect(screen.getByText('无资产记录')).toBeTruthy()
  })

  it('表头对账：运行时 2 · 资产 1 · 仅运行时 1', async () => {
    setup()
    await screen.findByText('Alpha')
    expect(screen.getByText('运行时 2 · 资产 1 · 仅运行时 1')).toBeTruthy()
  })

  it('不再提示已退役的「维护」Tab / 已删除的「资产评审」Tab', async () => {
    setup()
    await screen.findByText('Alpha')
    expect(screen.queryByText(/待放行队列/)).toBeNull()
    expect(screen.queryByText(/资产评审/)).toBeNull()
  })

  it('一键归类未分类(N)：N 取运行时未分类数，点击同时驱动运行时与资产两侧', async () => {
    setup()
    const btn = await screen.findByRole('button', { name: '一键归类未分类(1)' })
    fireEvent.click(btn)
    await waitFor(() => expect(api.hubPost).toHaveBeenCalledWith('/api/skills-mgmt/classes/run-auto'))
    expect(api.hubPost).toHaveBeenCalledWith('/api/skills/classify/run-auto')
  })

  it('登记仅运行时技能：先 dry-run 预览候选，确认后带 dry_run=false 落库', async () => {
    setup()
    await screen.findByText('Alpha')
    api.hubPost.mockImplementation(async (url: string, body?: { dry_run?: boolean }) => {
      if (url === '/api/skills-mgmt/backfill') {
        return body?.dry_run === false
          ? { ok: true, dry_run: false, candidates: [], created: [{ id: 'runtime-only' }], skipped: [] }
          : {
            ok: true, dry_run: true,
            candidates: [{ id: 'runtime-only', name: '仅运行时分身', source: 'legacy_migration' }],
            created: [], skipped: [],
          }
      }
      return { ok: true }
    })
    fireEvent.click(screen.getByRole('button', { name: /登记仅运行时技能/ }))
    expect(await screen.findByText('登记仅运行时技能为资产')).toBeTruthy()
    expect(screen.getByText('legacy_migration')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /确认登记/ }))
    await waitFor(() => expect(api.hubPost).toHaveBeenCalledWith('/api/skills-mgmt/backfill', { dry_run: false }))
  })

  it('低频动作收进「更多」菜单（建议/版本/再定义/命令仍有入口）', async () => {
    setup()
    await screen.findByText('Alpha')
    const menu = document.querySelector('table details')
    expect(menu).toBeTruthy()
    for (const label of ['建议', '版本', '再定义', '命令']) {
      expect(menu?.textContent).toContain(label)
    }
  })


  it('再定义：应用草稿走 redraft/apply 写 skill.md（不再 PATCH 主轨），且不再有重复的 LLM 勾选', async () => {
    setup()
    await screen.findByText('Alpha')
    api.hubPost.mockImplementation(async (url: string) => {
      if (url === '/api/skills-mgmt/alpha/redraft') {
        return { ok: true, source: 'rules', current: { name: 'Alpha', description: '资产技能' },
          proposed: { name: 'Alpha 中文名', description: '把资产整理成可复用的技能说明。' } }
      }
      if (url === '/api/skills-mgmt/alpha/redraft/apply') return { ok: true, applied: ['description_zh'] }
      return { ok: true }
    })
    fireEvent.click(screen.getByRole('button', { name: /再定义/ }))
    expect(await screen.findByText(/再定义草稿/)).toBeTruthy()
    // 起草按钮已经区分 LLM/规则，额外的勾选是重复入口（用户要求去掉）
    expect(screen.queryByLabelText('起草时用 LLM')).toBeNull()
    await waitFor(() => expect(screen.getByDisplayValue(/把资产整理成/)).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: /应用草稿并评审/ }))
    await waitFor(() => expect(api.hubPost).toHaveBeenCalledWith(
      '/api/skills-mgmt/alpha/redraft/apply',
      { name: 'Alpha 中文名', description_zh: '把资产整理成可复用的技能说明。', source: 'rules' },
    ))
    // 不能再用 PATCH（那条白名单不含 description/description_zh，必然「200 但没改」）
    const calls = (globalThis.fetch as unknown as { mock?: { calls: unknown[][] } }).mock?.calls ?? []
    expect(calls.some((c) => (c[1] as { method?: string } | undefined)?.method === 'PATCH')).toBe(false)
    expect(await screen.findByText(/已写入 中文说明/)).toBeTruthy()
  })

  it('动态中心：按数据源分 TAB（全部 / 评估 / 人工复核），不再有第二个同名入口', async () => {
    setup()
    api.hubGet.mockImplementation(async (url: string) => {
      if (url === '/api/skills-mgmt') return { items: [{ id: 'alpha', name: 'Alpha', description: '资产技能', status: 'published', enabled: true }] }
      if (url.includes('/assess/events')) return { records: [] }
      if (url.startsWith('/api/skills-mgmt/assess/feed')) {
        return { records: [
          { kind: 'assess', skill_id: 'alpha', tag: 'ok', detail: '自动评估通过', ts: '2026-10-28T10:00:00+08:00' },
          { kind: 'audit', skill_id: 'alpha', tag: '强制发布', detail: '强发理由', ts: '2026-10-28T09:00:00+08:00' },
        ] }
      }
      if (url === '/api/skills-mgmt/classes') return { groups: [] }
      return { ok: true, records: [] }
    })
    fireEvent.click(await screen.findByRole('button', { name: '动态中心' }))
    expect(await screen.findByRole('tab', { name: /全部（2）/ })).toBeTruthy()
    expect(screen.getByRole('tab', { name: /评估（1）/ })).toBeTruthy()
    expect(screen.getByRole('tab', { name: /人工复核（1）/ })).toBeTruthy()
    fireEvent.click(screen.getByRole('tab', { name: /人工复核（1）/ }))
    await waitFor(() => expect(screen.queryByText(/自动评估通过/)).toBeNull())
    expect(screen.getByText(/强发理由/)).toBeTruthy()
  })

  it('动态中心：显示后端全量 total（不是本页条数），加载更多按真总数判断', async () => {
    setup()
    api.hubGet.mockImplementation(async (url: string) => {
      if (url === '/api/skills-mgmt') return { items: [{ id: 'alpha', name: 'Alpha', status: 'published', enabled: true }] }
      if (url.includes('/assess/events')) return { records: [] }
      if (url.startsWith('/api/skills-mgmt/assess/feed')) {
        return {
          records: [
            { kind: 'assess', skill_id: 'alpha', tag: 'ok', detail: '自动评估通过', ts: '2026-10-28T10:00:00+08:00' },
          ],
          total: 5,
        }
      }
      if (url === '/api/skills-mgmt/classes') return { groups: [] }
      return { ok: true, records: [] }
    })
    fireEvent.click(await screen.findByRole('button', { name: '动态中心' }))
    // total 来自信封顶层（后端全量计数）；只加载了 1 条也必须显示 5
    expect(await screen.findByText(/共 5 条 · 已加载 1 条/)).toBeTruthy()
    expect(screen.getByRole('button', { name: /加载更多/ })).toBeTruthy()
  })

  it('近 7 日使用列：命中/注入/执行来自台账统计（带脚本技能）', async () => {
    api.getEnvelope.mockResolvedValue({ installed: [{ id: 'alpha', name: 'Alpha', enabled: true }], available: [] })
    api.hubGet.mockImplementation(async (url: string) => {
      if (url === '/api/skills-mgmt') {
        return { items: [{ id: 'alpha', name: 'Alpha', status: 'published', enabled: true, has_scripts: true }] }
      }
      if (url.startsWith('/api/skills-mgmt/usage/stats')) {
        return {
          ok: true,
          skills: { alpha: { hits: 3, loads: 5, loads_inject: 2, execs: 1, exec_ok: 1, exec_fail: 0 } },
        }
      }
      if (url === '/api/skills-mgmt/classes') return { groups: [] }
      return { ok: true, records: [] }
    })
    render(<SkillAssetTable />)
    expect(await screen.findByRole('columnheader', { name: /近 7 日/ })).toBeTruthy()
    // 加载位显示**注入**数（2），不是总加载数（5）——详情查看不计入模型取用
    expect(await screen.findByText('3/2/1')).toBeTruthy()
  })

  it('无脚本技能的「执行」显示 —（不适用），不把不适用折算成 0', async () => {
    api.getEnvelope.mockResolvedValue({ installed: [{ id: 'alpha', name: 'Alpha', enabled: true }], available: [] })
    api.hubGet.mockImplementation(async (url: string) => {
      if (url === '/api/skills-mgmt') {
        return {
          items: [{ id: 'alpha', name: 'Alpha', status: 'published', enabled: true, has_scripts: false }],
        }
      }
      if (url.startsWith('/api/skills-mgmt/usage/stats')) {
        return { ok: true, skills: { alpha: { hits: 2, loads: 4, loads_inject: 2, execs: 0 } } }
      }
      if (url === '/api/skills-mgmt/classes') return { groups: [] }
      return { ok: true, records: [] }
    })
    render(<SkillAssetTable />)
    expect(await screen.findByText('2/2/—')).toBeTruthy()
    expect(screen.queryByText('2/2/0')).toBeNull()
  })

  it('说明独立成列：长说明 3 行截断 + 「查看全文」弹窗（不再被压成一行）', async () => {
    const longDesc = '把外部技能吸收进云枢时，先做安全与兼容性评估，再按增量吸收并入；'
      + '这句话故意写得很长，用来验证表格不会把它压成一行导致看不全。'
    api.getEnvelope.mockResolvedValue({ installed: [{ id: 'alpha', name: 'Alpha', enabled: true }], available: [] })
    api.hubGet.mockImplementation(async (url: string) => {
      if (url === '/api/skills-mgmt') {
        return { items: [{ id: 'alpha', name: 'Alpha', description_zh: longDesc, status: 'published', enabled: true, tags: ['demo'] }] }
      }
      if (url === '/api/skills-mgmt/classes') return { groups: [{ name: '未分类', skills: [{ id: 'alpha' }] }] }
      return { ok: true, records: [] }
    })
    render(<SkillAssetTable />)
    expect(await screen.findByRole('columnheader', { name: /说明/ })).toBeTruthy()
    expect(screen.getByRole('columnheader', { name: /徽章/ })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '查看全文' }))
    await waitFor(() => expect(document.body.textContent).toContain('说明 ·'))
    // 表格里的 3 行截断 + 弹窗里的全文都会命中，故用 getAllByText 断言两处都在
    expect((await screen.findAllByText(/故意写得很长/)).length).toBeGreaterThanOrEqual(2)
  })

  it('全部折叠：分组视图下一键收起所有分类行', async () => {
    setup()
    await screen.findByText('Alpha')
    fireEvent.click(screen.getByRole('button', { name: '按分类折叠' }))
    // 分组头出现（组头 + 行内分类徽章都会出现该类名，故用 findAllByText）
    await screen.findAllByText('交流与人格')
    fireEvent.click(screen.getByRole('button', { name: '全部折叠' }))
    await waitFor(() => expect(screen.queryByText('Alpha')).toBeNull())
    // 组头仍在（只是成员被收起），且按钮变成「全部展开」
    expect(screen.getAllByText('交流与人格').length).toBeGreaterThan(0)
    expect(screen.getByRole('button', { name: '全部展开' })).toBeTruthy()
  })

  it('新建（手写）已取消：统一走能力获取；低频维护动作收进「维护」菜单', async () => {
    setup()
    await screen.findByText('Alpha')
    expect(screen.queryByRole('button', { name: /新建（手写）|新建\(手写\)/ })).toBeNull()
    const maint = screen.getByText('维护').closest('details')
    expect(maint).toBeTruthy()
    for (const label of ['全量自动评审-评估', '批量审核', '自动处置冲突']) {
      expect(maint?.textContent).toContain(label)
    }
    // 台面上保留日常动作
    expect(screen.getByRole('button', { name: '按分类折叠' })).toBeTruthy()
    expect(screen.getByRole('button', { name: /一键归类未分类/ })).toBeTruthy()
    expect(screen.getByRole('button', { name: '动态中心' })).toBeTruthy()
  })

  it('手动分类：不用先点「按分类折叠」，挂载后行内就有「移动到其它分类」下拉', async () => {
    setup()
    await screen.findByText('Alpha')
    const sel = await screen.findByLabelText('移动到其它分类')
    expect(api.hubGet).toHaveBeenCalledWith('/api/skills-mgmt/classes')
    fireEvent.change(sel, { target: { value: '交流与人格' } })
    await waitFor(() => expect(api.hubPost).toHaveBeenCalledWith(
      '/api/skills-mgmt/classes/move', { skill_id: 'alpha', class_name: '交流与人格' }))
  })

  it('新建自定义分类：下拉选「＋ 新建自定义分类…」→ prompt 新名 → move 带 create:true', async () => {
    setup()
    await screen.findByText('Alpha')
    const sel = await screen.findByLabelText('移动到其它分类')
    const promptSpy = vi.spyOn(window, 'prompt').mockReturnValue('我的自定义分类')
    fireEvent.change(sel, { target: { value: '__new_class__' } })
    await waitFor(() => expect(api.hubPost).toHaveBeenCalledWith(
      '/api/skills-mgmt/classes/move', { skill_id: 'alpha', class_name: '我的自定义分类', create: true }))
    promptSpy.mockRestore()
  })

  it('新建自定义分类：prompt 取消（空）→ 不发 move 请求', async () => {
    setup()
    await screen.findByText('Alpha')
    const sel = await screen.findByLabelText('移动到其它分类')
    api.hubPost.mockClear()
    const promptSpy = vi.spyOn(window, 'prompt').mockReturnValue('   ')
    fireEvent.change(sel, { target: { value: '__new_class__' } })
    await waitFor(() => expect(promptSpy).toHaveBeenCalled())
    expect(api.hubPost).not.toHaveBeenCalledWith('/api/skills-mgmt/classes/move', expect.anything())
    promptSpy.mockRestore()
  })

  it('手动分类管理：维护菜单可重命名 / 删除空分类，有技能的删除按钮禁用', async () => {
    api.getEnvelope.mockResolvedValue({ installed: [], available: [] })
    api.hubGet.mockImplementation(async (url: string) => {
      if (url === '/api/skills-mgmt') {
        return { items: [{ id: 'alpha', name: 'Alpha', status: 'published', enabled: true }] }
      }
      if (url === '/api/skills-mgmt/classes') {
        return {
          groups: [{ name: '我的分类', count: 1, manual: true, skills: [{ id: 'alpha' }] }],
          manual_classes: ['我的分类', '空分类旧名'],
        }
      }
      if (url.includes('/assess/events')) return { records: [] }
      if (url.includes('/review/audit')) return { records: [] }
      return { ok: true }
    })
    vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, json: async () => ({ records: [] }) })))
    api.hubPost.mockResolvedValue({ ok: true, moved: 1 })
    render(<SkillAssetTable />)
    expect(await screen.findByText('Alpha')).toBeTruthy()
    fireEvent.click(await screen.findByRole('button', { name: /管理手动分类\(2\)/ }))
    const dialog = await screen.findByRole('dialog', { name: '管理手动分类' })
    expect(within(dialog).getByText('我的分类')).toBeTruthy()
    expect(within(dialog).getByText('空分类旧名')).toBeTruthy()
    const dels = within(dialog).getAllByRole('button', { name: '删除' })
    expect(dels[0]).toBeDisabled()
    expect(dels[1]).not.toBeDisabled()
    const promptSpy = vi.spyOn(window, 'prompt').mockReturnValue('改名后的分类')
    fireEvent.click(within(dialog).getAllByRole('button', { name: '重命名' })[0])
    await waitFor(() => expect(api.hubPost).toHaveBeenCalledWith(
      '/api/skills-mgmt/classes/rename', { class_name: '我的分类', new_name: '改名后的分类' }))
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true)
    fireEvent.click(within(dialog).getAllByRole('button', { name: '删除' })[1])
    await waitFor(() => expect(api.hubPost).toHaveBeenCalledWith(
      '/api/skills-mgmt/classes/delete', { class_name: '空分类旧名' }))
    promptSpy.mockRestore()
    confirmSpy.mockRestore()
  })
})
