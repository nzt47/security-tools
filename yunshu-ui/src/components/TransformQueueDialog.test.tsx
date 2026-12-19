/**
 * 转化队列：单击高亮、双击打开操作面板（2026-11-07）。
 *
 * 交互约定（与产品口径一致）：
 *   - **单击** = 选中（只是"我在看这条"，不触发任何写操作）；
 *   - **双击** = 打开操作面板（把"这条现在能做什么"集中一处，按钮复用既有登记/启用流）。
 * 为什么不是单击即弹窗：队列里点错一下就会弹面板，且原有行内按钮仍然存在，
 * 单击即弹会让人以为"点一下就登记了"。
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'

const api = vi.hoisted(() => ({ hubGet: vi.fn(), hubPost: vi.fn() }))
vi.mock('./ui', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  hubGet: api.hubGet,
  hubPost: api.hubPost,
}))

import TransformQueueDialog from './TransformQueueDialog'

afterEach(() => {
  cleanup()
  api.hubGet.mockReset()
  api.hubPost.mockReset()
  vi.unstubAllGlobals()
})

/** 队列数据走**裸 fetch**（load() 里就是 fetch(SKILLS_MGMT_TRANSFORMS)），故这里 stub fetch。 */
function renderWithJob() {
  const payload = {
    ok: true, broken: 0, items: [],
    jobs: [{
      job_id: 'job-1', source: 'learning', source_ref: 'path:C:/skills/demo',
      form: 'tool', title: '演示工具', status: 'candidate',
      target: { kind: 'tool', id: 'demo_tool' }, artifacts: 'agent/tools/demo.py',
      updated_at: '2026-11-07T10:00:00+08:00',
    }],
  }
  vi.stubGlobal('fetch', vi.fn(async () => ({
    ok: true, status: 200, json: async () => payload,
  })))
  render(<TransformQueueDialog embedded />)
}

describe('TransformQueueDialog 行交互', () => {
  it('单击选中并高亮', async () => {
    renderWithJob()
    const code = await screen.findByText('job-1')
    const li = code.closest('li') as HTMLLIElement
    expect(li.className).not.toContain('ring-cyan')
    fireEvent.click(li)
    expect(li.className).toContain('ring-cyan')
  })

  it('双击打开操作面板：有详情与「登记为工具」，且不直接写库', async () => {
    renderWithJob()
    const code = await screen.findByText('job-1')
    const li = code.closest('li') as HTMLLIElement
    fireEvent.doubleClick(li)

    // 面板必须是**固定浮层**（role=dialog + fixed），而不是列表里的内联块 ——
    // 原先渲染在列表上方，条目一多就得拖到顶才看得见。
    const dialog = screen.getByRole('dialog')
    expect(dialog.className).toContain('fixed')
    expect(dialog.getAttribute('aria-modal')).toBe('true')
    // 面板里出现作业详情（行内也有一枚同名按钮，故用 allBy）
    expect(await screen.findByText('tool:demo_tool')).toBeTruthy()
    expect(screen.getByText('agent/tools/demo.py')).toBeTruthy()
    expect(screen.getAllByText('登记为工具').length).toBeGreaterThan(1)
    expect(api.hubPost).not.toHaveBeenCalled()

    fireEvent.click(screen.getByText('关闭'))
    expect(screen.queryByText('tool:demo_tool')).toBeNull()
  })

  it('点面板里的「登记为工具」：确认态**在同一个浮层里**（不叠第二个），且文案是「为工具」', async () => {
    renderWithJob()
    const code = await screen.findByText('job-1')
    fireEvent.doubleClick(code.closest('li') as HTMLLIElement)
    const buttons = await screen.findAllByText('登记为工具')
    fireEvent.click(buttons[buttons.length - 1])

    // 进来之后仍然只有一个浮层：确认内容并入同一张卡（用户反馈"何必搞两个浮层"）
    expect(screen.getAllByRole('dialog').length).toBe(1)
    const dialog = screen.getByRole('dialog', { name: '转化作业操作' })
    const text = dialog.textContent ?? ''
    expect(text).toContain('登记并开 PR')
    expect(text).toContain('只登记到工作区')
    // 文案必须按形态说：这条是 tool，不能写成"为技能"
    expect(text).toContain('为工具？')
    expect(text).not.toContain('为技能？')
    expect(api.hubPost).not.toHaveBeenCalled()   // 仍未提交
  })
it('目标技能已不存在的作业：启用按钮灰掉并说明原因（不再是可以点的空按钮）', async () => {
    const payload = {
      ok: true, broken: 0, items: [],
      jobs: [{
        job_id: 'transform:demo', source: 'transform', source_ref: 'demo', form: 'skill',
        title: 'demo-queue', status: 'registered',
        target: { kind: 'skill', id: 'demo-queue' }, target_missing: true,
      }],
    }
    vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, status: 200, json: async () => payload })))
    render(<TransformQueueDialog embedded />)
    const btn = await screen.findByRole('button', { name: /目标已不存在/ })
    expect(btn).toBeDisabled()
    expect(btn.getAttribute('title')).toContain('两轨都不存在')
  })
  it('ingestion 来源作业不再给登记按钮，改为「去草稿评审登记」（唯一入口）', async () => {
    const payload = { ok: true, broken: 0, items: [], jobs: [{
      job_id: 'job-ing', source: 'ingestion', source_ref: 'ing_x', form: 'tool',
      title: '演示工具', status: 'candidate',
    }] }
    vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, status: 200, json: async () => payload })))
    const go = vi.fn()
    render(<TransformQueueDialog embedded onGoReview={go} />)
    const link = await screen.findByText('去草稿评审登记')
    expect(screen.queryByText('登记为工具')).toBeNull()
    fireEvent.click(link)
    expect(go).toHaveBeenCalled()
  })
})

describe('TransformQueueDialog 归档 / 彻底删除（2026-11-07）', () => {
  const job = {
    job_id: 'job-1', source: 'ingestion', source_ref: 'path:C:/skills/demo',
    form: 'tool', title: '演示工具', status: 'candidate',
    target: { kind: 'tool', id: 'demo_tool' }, artifacts: 'agent/tools/demo.py',
    updated_at: '2026-11-07T10:00:00+08:00',
  }

  function stubFetch(extra?: (url: string, init?: RequestInit) => unknown) {
    const calls: { url: string; init?: RequestInit }[] = []
    vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url: String(url), init })
      const hit = extra ? extra(String(url), init) : null
      if (hit) return hit
      return { ok: true, status: 200, json: async () => ({ ok: true, broken: 0, items: [], jobs: [job] }) }
    }))
    return calls
  }

  it('点「归档」：POST 到 jobs/archive（带 job_id），并刷新队列', async () => {
    const calls = stubFetch((url) =>
      url.includes('/jobs/archive')
        ? { ok: true, status: 200, json: async () => ({ ok: true, job: { ...job, status: 'archived' } }) }
        : null)
    render(<TransformQueueDialog embedded />)
    fireEvent.click(await screen.findByRole('button', { name: '归档' }))

    await waitFor(() => expect(calls.some((c) => c.url.includes('/jobs/archive'))).toBe(true))
    const call = calls.find((c) => c.url.includes('/jobs/archive'))!
    expect(JSON.parse(String(call.init?.body)).job_id).toBe('job-1')
    expect(await screen.findByText(/已归档 演示工具/)).toBeTruthy()
  })

  it('已归档的作业显示「彻底删除」，先 dry_run 预览再 confirm 才落盘', async () => {
    const archived = { ...job, status: 'archived' }
    const calls: { url: string; init?: RequestInit }[] = []
    vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url: String(url), init })
      if (String(url).includes('/jobs/delete')) {
        const body = JSON.parse(String(init?.body))
        if (body.dry_run) {
          return { ok: true, status: 200, json: async () => ({ ok: true, dry_run: true, job: archived, targets: [
            { path: 'C:/repo/data/ingestion/drafts/ing_x', exists: true, allowed: true, files: ['card.md'] },
          ] }) }
        }
        return { ok: true, status: 200, json: async () => ({ ok: true, dry_run: false, deleted: ['C:/repo/data/ingestion/drafts/ing_x'], skipped: [] }) }
      }
      return { ok: true, status: 200, json: async () => ({ ok: true, broken: 0, items: [], jobs: [archived] }) }
    }))
    render(<TransformQueueDialog embedded />)
    fireEvent.click(await screen.findByRole('button', { name: '彻底删除' }))

    // 预览：对话框里列出将要删的目录与文件，此时**还没有**真删
    const dialog = await screen.findByRole('dialog')
    expect(dialog.textContent).toContain('C:/repo/data/ingestion/drafts/ing_x')
    expect(dialog.textContent).toContain('card.md')
    expect(calls.filter((c) => c.url.includes('/jobs/delete')).every(
      (c) => JSON.parse(String(c.init?.body)).dry_run !== false)).toBe(true)

    // 行内也有同名按钮，确认键在对话框里 —— 必须 within(dialog) 才不会点错
    fireEvent.click(within(dialog).getByRole('button', { name: '彻底删除' }))
    await waitFor(() => expect(calls.some((c) => {
      if (!c.url.includes('/jobs/delete')) return false
      const b = JSON.parse(String(c.init?.body))
      return b.dry_run === false && b.confirm === true
    })).toBe(true))
  })

  it('「显示已归档」开关：请求带 include_archived=1', async () => {
    const calls = stubFetch()
    render(<TransformQueueDialog embedded />)
    await screen.findByText('job-1')
    const box = screen.getByRole('checkbox')
    fireEvent.click(box)
    await waitFor(() => expect(calls.some((c) => c.url.includes('include_archived=1'))).toBe(true))
  })
})


describe('转化队列 · 取消归档（2026-11-08）', () => {
  /** 已归档作业（默认队列里看不到，勾「显示已归档」才出现） */
  function renderArchived() {
    const payload = {
      ok: true, broken: 0, items: [],
      jobs: [{
        job_id: 'job-arch', source: 'ingestion', source_ref: 'path:C:/skills/gone',
        form: 'workflow', title: '误归档的工作流', status: 'archived',
        target: { kind: 'workflow', id: 'wf_demo' }, artifacts: '',
        updated_at: '2026-11-08T04:00:00+08:00',
      }],
      include_archived: true,
    }
    vi.stubGlobal('fetch', vi.fn(async () => ({
      ok: true, status: 200, json: async () => payload,
    })))
    render(<TransformQueueDialog embedded />)
  }

  it('已归档行同时给出「取消归档」与「彻底删除」（归档不再是无出路的终态）', async () => {
    renderArchived()
    // 默认隐藏已归档 ⇒ 先勾「显示已归档」
    const toggle = await screen.findByRole('checkbox', { name: /显示已归档/ })
    fireEvent.click(toggle)
    expect(await screen.findByText('job-arch')).toBeTruthy()
    expect(screen.getByText('取消归档')).toBeTruthy()
    expect(screen.getByText('彻底删除')).toBeTruthy()
  })

  it('点「取消归档」打到 jobs/unarchive，并把退回的状态如实上屏', async () => {
    renderArchived()
    fireEvent.click(await screen.findByRole('checkbox', { name: /显示已归档/ }))
    await screen.findByText('job-arch')

    const calls: { url: string; body?: Record<string, unknown> }[] = []
    vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url: String(url), body: init?.body ? JSON.parse(String(init.body)) : undefined })
      if (String(url).includes('/jobs/unarchive')) {
        return { ok: true, status: 200, json: async () => ({ ok: true, job: { job_id: 'job-arch', status: 'registered' } }) }
      }
      return {
        ok: true, status: 200,
        json: async () => ({ ok: true, broken: 0, items: [], jobs: [], include_archived: true }),
      }
    }))

    fireEvent.click(screen.getByText('取消归档'))
    await waitFor(() => expect(calls.some((c) => c.url.includes('/jobs/unarchive'))).toBe(true))
    expect(calls.find((c) => c.url.includes('/jobs/unarchive'))!.body).toMatchObject({ job_id: 'job-arch' })
    expect(await screen.findByText(/已取消归档/)).toBeTruthy()
    expect(screen.getByText(/退回状态 registered/)).toBeTruthy()
  })
})
