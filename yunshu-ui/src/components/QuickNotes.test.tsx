/**
 * QuickNotes（随手记悬浮窗）：锁三件
 *   ① 只把 category=dev-note 的未解决条目列进「待处理」（resolved 不进）；
 *   ② 记下走 /api/feedback/submit，category=dev-note + feedback_type=suggestion；
 *   ③ 复制把正文交给剪贴板；已解决走 /api/feedback/<id>/resolve 后刷新。
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

const api = vi.hoisted(() => ({ hubGet: vi.fn(), hubPost: vi.fn() }))
const clip = vi.hoisted(() => ({ copyText: vi.fn() }))
vi.mock('@/utils/clipboard', () => ({ copyText: clip.copyText }))
vi.mock('@/pages/hub/components/ui', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  hubGet: api.hubGet,
  hubPost: api.hubPost,
}))

import QuickNotes from './QuickNotes'

const LIST = {
  success: true,
  total: 2,
  data: [
    { feedback_id: 'n1', feedback_type: 'suggestion', category: 'dev-note', status: 'pending',
      comment: '顺手记的问题一', created_at_iso: '2026-12-21T13:00:00' },
    { feedback_id: 'n2', feedback_type: 'suggestion', category: 'dev-note', status: 'resolved',
      comment: '已解决的不该出现', created_at_iso: '2026-12-20T10:00:00' },
  ],
}

afterEach(() => {
  cleanup()
  api.hubGet.mockReset()
  api.hubPost.mockReset()
  clip.copyText.mockReset()
  window.localStorage.clear()
})

describe('QuickNotes', () => {
  it('待处理只列未解决条目，FAB 角标是待处理条数', async () => {
    api.hubGet.mockResolvedValue(LIST)
    render(<QuickNotes />)
    const fab = await screen.findByRole('button', { name: '打开随手记' })
    await waitFor(() => expect(fab.textContent).toContain('1'))
    expect(api.hubGet).toHaveBeenCalledWith('/api/feedback/list?limit=50&offset=0&category=dev-note')
    fireEvent.click(fab)
    expect(await screen.findByText('顺手记的问题一')).toBeTruthy()
    expect(screen.queryByText('已解决的不该出现')).toBeNull()
  })

  it('记下走反馈提交（开发随记），成功后重新拉列表', async () => {
    api.hubGet.mockResolvedValue(LIST)
    api.hubPost.mockResolvedValue({ success: true, data: { feedback_id: 'n3' } })
    render(<QuickNotes />)
    fireEvent.click(await screen.findByRole('button', { name: '打开随手记' }))
    const box = await screen.findByLabelText('记下发现的问题或想法')
    fireEvent.change(box, { target: { value: '新想到的点子' } })
    const before = api.hubGet.mock.calls.length
    fireEvent.click(screen.getByRole('button', { name: /记下/ }))
    await waitFor(() => expect(api.hubPost).toHaveBeenCalledWith(
      '/api/feedback/submit',
      expect.objectContaining({
        feedback_type: 'suggestion',
        category: 'dev-note',
        comment: '新想到的点子',
        rating: 0,
      }),
    ))
    await waitFor(() => expect(api.hubGet.mock.calls.length).toBeGreaterThan(before))
    expect((box as HTMLTextAreaElement).value).toBe('')
  })

  it('复制把正文给剪贴板；已解决走 resolve 并刷新', async () => {
    api.hubGet.mockResolvedValue(LIST)
    api.hubPost.mockResolvedValue({ success: true })
    clip.copyText.mockResolvedValue(true)
    render(<QuickNotes />)
    fireEvent.click(await screen.findByRole('button', { name: '打开随手记' }))
    await screen.findByText('顺手记的问题一')
    fireEvent.click(screen.getByRole('button', { name: '复制随记 n1' }))
    await waitFor(() => expect(clip.copyText).toHaveBeenCalledWith('顺手记的问题一'))
    const before = api.hubGet.mock.calls.length
    fireEvent.click(screen.getByRole('button', { name: '标记已解决 n1' }))
    await waitFor(() => expect(api.hubPost).toHaveBeenCalledWith(
      '/api/feedback/n1/resolve',
      { resolution: '已在会话处理' },
    ))
    await waitFor(() => expect(api.hubGet.mock.calls.length).toBeGreaterThan(before))
  })

  it('拖动会移动位置并记住，且不误触展开；未移动的点击才展开', async () => {
    api.hubGet.mockResolvedValue(LIST)
    render(<QuickNotes />)
    const fab = await screen.findByRole('button', { name: '打开随手记' })
    fireEvent.mouseDown(fab, { button: 0, clientX: 100, clientY: 50 })
    fireEvent.mouseMove(window, { clientX: 160, clientY: 90 })
    fireEvent.mouseUp(window)
    expect(screen.queryByRole('dialog', { name: '随手记' })).toBeNull()
    await waitFor(() => expect(fab.style.left).not.toBe(''))
    const saved = JSON.parse(window.localStorage.getItem('yunshu.quicknotes.fabPos.v1') || '{}')
    expect(Number.isFinite(saved.x) && Number.isFinite(saved.y)).toBe(true)
    // 第二次按下不移动：切换展开
    fireEvent.mouseDown(fab, { button: 0, clientX: 200, clientY: 100 })
    fireEvent.mouseUp(window)
    expect(await screen.findByRole('dialog', { name: '随手记' })).toBeTruthy()
  })

  it('拖右下角手柄改面板大小并写入 localStorage', async () => {
    api.hubGet.mockResolvedValue(LIST)
    render(<QuickNotes />)
    fireEvent.click(await screen.findByRole('button', { name: '打开随手记' }))
    await screen.findByText('顺手记的问题一')
    const grip = screen.getByRole('separator', { name: '拖动调整随手记面板大小' })
    fireEvent.mouseDown(grip, { button: 0, clientX: 100, clientY: 100 })
    fireEvent.mouseMove(window, { clientX: 200, clientY: 180 })
    fireEvent.mouseUp(window)
    await waitFor(() => expect(JSON.parse(window.localStorage.getItem('yunshu.quicknotes.panelSize.v1') || '{}')).toEqual({ w: 520, h: 400 }))
    expect((screen.getByRole('dialog', { name: '随手记' }) as HTMLElement).style.width).toBe('520px')
  })
})
