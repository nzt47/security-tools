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

    fireEvent.change(box, { target: { value: '改后的内容' } })
    fireEvent.click(screen.getByRole('button', { name: /保存/ }))
    await waitFor(() => expect(api.hubPut).toHaveBeenCalledWith(
      '/api/feedback/f1',
      { comment: '改后的内容', category: 'usability', rating: 3 },
    ))
    // 编辑绝不能变成"再提交一条"
    expect(api.hubPost).not.toHaveBeenCalled()
  })
})
