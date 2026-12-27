/**
 * 反馈中心：未解决可再编辑（Owner 反馈 #56）
 *
 * 锁三件：
 *   ① 只有**未解决**的行有「编辑」入口；已解决的行没有（后端也会 409）；
 *   ② 编辑弹窗预填原文，保存走 PUT /api/feedback/<id>（不是再提交一条新反馈）；
 *   ③ 保存后刷新列表。
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

const api = vi.hoisted(() => ({
  hubGet: vi.fn(), hubPost: vi.fn(), hubPut: vi.fn(), hubDelete: vi.fn(), hubDownload: vi.fn(),
}))
const clip = vi.hoisted(() => ({ copyText: vi.fn() }))
vi.mock('@/utils/clipboard', () => ({ copyText: clip.copyText }))
vi.mock('../components/ui', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  hubGet: api.hubGet,
  hubPost: api.hubPost,
  hubPut: api.hubPut,
  hubDelete: api.hubDelete,
  hubDownload: api.hubDownload,
}))

import FeedbackCenter from './feedback'

const SUMMARY = {
  success: true,
  data: { total_feedback: 2, like_count: 0, dislike_count: 0, satisfaction_rate_percent: 0, quality_cases_count: 0 },
}
const ROWS = {
  success: true,
  total: 2,
  data: [
    { feedback_id: 'f1', feedback_type: 'suggestion', category: 'usability', status: 'pending',
      comment: '待办内容', created_at_iso: '2026-12-08T00:00:00', rating: 3 },
    { feedback_id: 'f2', feedback_type: 'suggestion', category: 'quality', status: 'resolved',
      comment: '已办内容', created_at_iso: '2026-12-07T00:00:00', rating: 5 },
  ],
}

afterEach(() => {
  cleanup()
  Object.values(api).forEach((fn) => fn.mockReset())
  clip.copyText.mockReset()
})

describe('FeedbackCenter', () => {
  it('只有未解决的行可编辑，保存走 PUT 同一个 id', async () => {
    api.hubGet.mockImplementation((url: string) => {
      if (url.startsWith('/api/feedback/summary')) return Promise.resolve(SUMMARY)
      if (url.startsWith('/api/feedback/list')) return Promise.resolve(ROWS)
      return Promise.resolve({ success: true, data: [] })
    })
    api.hubPut.mockResolvedValue({ success: true, data: { feedback_id: 'f1' } })

    render(<FeedbackCenter />)

    expect(await screen.findByText('待办内容')).toBeTruthy()
    expect(screen.getByText('已办内容')).toBeTruthy()
    // 两条里只有 pending 那条有「编辑」
    const editButtons = screen.getAllByRole('button', { name: /编辑反馈/ })
    expect(editButtons.length).toBe(1)

    fireEvent.click(editButtons[0])
    const box = (await screen.findByLabelText('编辑反馈内容')) as HTMLTextAreaElement
    expect(box.value).toBe('待办内容')
    // 2026-12-08：正文框是**非受控**的（defaultValue + ref 读值）。
    // 受控写法在中文输入法组词提交时会被 React 回写上一版 value，出现「一个符号变两个」。
    expect(box.defaultValue).toBe('待办内容')

    fireEvent.change(box, { target: { value: '改后的内容' } })
    fireEvent.click(screen.getByRole('button', { name: /保存/ }))
    await waitFor(() => expect(api.hubPut).toHaveBeenCalledWith(
      '/api/feedback/f1',
      { comment: '改后的内容', category: 'usability', rating: 3 },
    ))
    // 编辑绝不能变成"再提交一条"
    expect(api.hubPost).not.toHaveBeenCalled()
  })

  it('每个条目都有「复制」，复制的是正文而不是 id', async () => {
    api.hubGet.mockImplementation((url: string) => {
      if (url.startsWith('/api/feedback/summary')) return Promise.resolve(SUMMARY)
      if (url.startsWith('/api/feedback/list')) return Promise.resolve(ROWS)
      return Promise.resolve({ success: true, data: [] })
    })
    clip.copyText.mockResolvedValue(true)

    render(<FeedbackCenter />)
    expect(await screen.findByText('待办内容')).toBeTruthy()

    // 两条都在（含已解决的那条）——复制是只读动作，不受状态限制
    const copyButtons = screen.getAllByRole('button', { name: /复制反馈/ })
    expect(copyButtons.length).toBe(2)
    fireEvent.click(copyButtons[0])

    await waitFor(() => expect(clip.copyText).toHaveBeenCalledWith('待办内容'))
    expect(await screen.findByText(/已复制反馈内容：f1/)).toBeTruthy()
  })
})

describe('反馈类型/分类中文化（2026-12-17）', () => {
  it('类型筛选、分类筛选和行内标签都显示中文，分类 9 项不再只有随记', async () => {
    api.hubGet.mockImplementation((url: string) => {
      if (url.startsWith('/api/feedback/summary')) return Promise.resolve(SUMMARY)
      if (url.startsWith('/api/feedback/list')) return Promise.resolve(ROWS)
      return Promise.resolve({ success: true, data: [] })
    })
    render(<FeedbackCenter />)
    expect(await screen.findByText('待办内容')).toBeTruthy()

    const typeSelect = screen.getByRole('combobox', { name: '反馈类型' }) as HTMLSelectElement
    expect(Array.from(typeSelect.options).map((o) => o.textContent)).toEqual(['全部类型', '点赞', '点踩', '举报', '建议'])
    const categorySelect = screen.getByRole('combobox', { name: '反馈分类' }) as HTMLSelectElement
    expect(Array.from(categorySelect.options).map((o) => o.textContent)).toEqual([
      '全部分类', '质量问题', '准确性问题', '相关性问题', '完整性问题', '速度问题', '安全问题', '可用性问题', '其他', '开发随记',
    ])

    // 旧版直接显示原始枚举；现在列表与筛选层都用中文
    expect(screen.queryByText('suggestion')).toBeNull()
    expect(screen.queryByText('usability')).toBeNull()
    expect(screen.queryByText('pending')).toBeNull()
    expect(screen.getAllByText('建议').length).toBeGreaterThanOrEqual(3)
    expect(screen.getAllByText('可用性问题').length).toBeGreaterThanOrEqual(2)
    expect(screen.getAllByText('待处理').length).toBeGreaterThanOrEqual(2)

    // 上屏中文不妨碍请求发协议值
    fireEvent.change(typeSelect, { target: { value: 'report' } })
    fireEvent.change(categorySelect, { target: { value: 'quality' } })
    fireEvent.click(screen.getByRole('button', { name: '按条件查询反馈' }))
    await waitFor(() => expect(api.hubGet.mock.calls.some(([u]) => {
      const url = String(u)
      return url.includes('feedback_type=report') && url.includes('category=quality')
    })).toBe(true))
  })

  it('编辑反馈分类下拉全部中文且可选，保存仍发 quality 协议值', async () => {
    api.hubGet.mockImplementation((url: string) => {
      if (url.startsWith('/api/feedback/summary')) return Promise.resolve(SUMMARY)
      if (url.startsWith('/api/feedback/list')) return Promise.resolve(ROWS)
      return Promise.resolve({ success: true, data: [] })
    })
    api.hubPut.mockResolvedValue({ success: true, data: { feedback_id: 'f1' } })
    render(<FeedbackCenter />)
    expect(await screen.findByText('待办内容')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /编辑反馈/ }))
    const sel = (await screen.findByLabelText('编辑反馈分类')) as HTMLSelectElement
    expect(Array.from(sel.options).map((o) => o.textContent)).toEqual([
      '质量问题', '准确性问题', '相关性问题', '完整性问题', '速度问题', '安全问题', '可用性问题', '其他', '开发随记',
    ])
    expect(sel.value).toBe('usability')
    expect(sel.selectedOptions[0].textContent).toBe('可用性问题')
    fireEvent.change(sel, { target: { value: 'quality' } })
    fireEvent.click(screen.getByRole('button', { name: /保存/ }))
    await waitFor(() => expect(api.hubPut).toHaveBeenCalledWith(
      '/api/feedback/f1', expect.objectContaining({ category: 'quality' }),
    ))
  })

  it('提交反馈收进列表页弹窗，类型下拉也全部中文', async () => {
    api.hubGet.mockImplementation((url: string) => {
      if (url.startsWith('/api/feedback/summary')) return Promise.resolve(SUMMARY)
      if (url.startsWith('/api/feedback/list')) return Promise.resolve(ROWS)
      return Promise.resolve({ success: true, data: [] })
    })
    render(<FeedbackCenter />)
    // 【2026-12-24】提交反馈不再单开 Tab：列表页「提交反馈」按钮打开弹窗
    expect(screen.queryByRole('tab', { name: '提交反馈' })).toBeNull()
    fireEvent.click(await screen.findByRole('button', { name: '提交反馈' }))
    const sel = (await screen.findByRole('combobox', { name: '反馈类型选择' })) as HTMLSelectElement
    expect(Array.from(sel.options).map((o) => o.textContent)).toEqual(['点赞', '点踩', '举报', '建议'])
    expect(sel.value).toBe('suggestion')
  })

  it('页签合并为 反馈列表 / 报告与案例：报告页同时展示分析报告与优质案例', async () => {
    // Owner 2026-12-24：「优质案例和分析报告……是否也适合合并？」
    api.hubGet.mockImplementation((url: string) => {
      if (url.startsWith('/api/feedback/summary')) return Promise.resolve(SUMMARY)
      if (url.startsWith('/api/feedback/list')) return Promise.resolve(ROWS)
      if (url.startsWith('/api/feedback/report')) {
        return Promise.resolve({ success: true, data: { optimize_suggestions: [] } })
      }
      if (url.startsWith('/api/feedback/quality-cases')) {
        return Promise.resolve({ success: true, data: [{ title: '好案例', quality_score: 9 }] })
      }
      return Promise.resolve({ success: true, data: [] })
    })
    render(<FeedbackCenter />)
    expect(await screen.findByText('待办内容')).toBeTruthy()
    expect(screen.getByRole('tab', { name: '反馈列表' })).toBeTruthy()
    const reportTab = screen.getByRole('tab', { name: '报告与案例' })
    expect(reportTab).toBeTruthy()
    // 原「分析报告 / 优质案例 / 提交反馈」三个单开页签都不应再存在
    expect(screen.queryByRole('tab', { name: '分析报告' })).toBeNull()
    expect(screen.queryByRole('tab', { name: '优质案例' })).toBeNull()
    expect(screen.queryByRole('tab', { name: '提交反馈' })).toBeNull()
    fireEvent.click(reportTab)
    expect(await screen.findByText(/近 7 天分析报告/)).toBeTruthy()
    expect(await screen.findByText('好案例')).toBeTruthy()
  })
})

describe('反馈列表分页（2026-12-27 Owner #150）', () => {
  it('超过 50 条时可翻页查看，请求带 offset 并显示总条数与页码', async () => {
    api.hubGet.mockImplementation((url: string) => {
      if (url.startsWith('/api/feedback/summary')) return Promise.resolve(SUMMARY)
      if (url.startsWith('/api/feedback/list')) {
        const u = new URL('http://x' + url)
        const offset = Number(u.searchParams.get('offset') || 0)
        return Promise.resolve({
          success: true,
          total: 120,
          data: [{
            feedback_id: 'p' + offset, feedback_type: 'suggestion', category: 'other', status: 'pending',
            comment: offset === 0 ? '第一页内容' : '第二页内容', created_at_iso: '2026-12-27T00:00:00', rating: 0,
          }],
        })
      }
      return Promise.resolve({ success: true, data: [] })
    })
    render(<FeedbackCenter />)
    expect(await screen.findByText('第一页内容')).toBeTruthy()
    expect(screen.getByText('共 120 条')).toBeTruthy()
    expect(screen.getByText('1 / 3')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: '下一页' }))
    expect(await screen.findByText('第二页内容')).toBeTruthy()
    expect(screen.getByText('2 / 3')).toBeTruthy()
    expect(api.hubGet.mock.calls.some(([u]) => {
      const s = String(u)
      return s.includes('limit=50') && s.includes('offset=50')
    })).toBe(true)
    // 总条数来自后端 COUNT(*)，不是本页条数
    expect(screen.getByText('共 120 条')).toBeTruthy()
  })
})
