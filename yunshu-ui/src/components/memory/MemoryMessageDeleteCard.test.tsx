import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

const api = vi.hoisted(() => ({ check: vi.fn(), confirm: vi.fn() }))
vi.mock('@/lib/memoryDeleteApi', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  checkMemoryDelete: api.check,
  confirmMemoryDelete: api.confirm,
}))

import MemoryMessageDeleteCard from './MemoryMessageDeleteCard'

beforeEach(() => {
  api.check.mockResolvedValue({ ok: true, dry_run: true, msg_id: '2026-10-25T00:12:33.123456+00:00', found: true, role: 'user', chars: 12, preview: '预览内容', note: '仅预览' })
  api.confirm.mockResolvedValue({ ok: true, dry_run: false, msg_id: '2026-10-25T00:12:33.123456+00:00', deleted: true, audit: { seq: 7 } })
})
afterEach(() => { cleanup(); vi.clearAllMocks() })

describe('MemoryMessageDeleteCard', () => {
  it('先查一下看预览，再确认删除（两步）', async () => {
    render(<MemoryMessageDeleteCard />)
    expect(screen.getByText(/不影响向量文档/)).toBeTruthy()
    fireEvent.change(screen.getByLabelText('对话缓冲消息 msg_id'), { target: { value: '2026-10-25T00:12:33.123456+00:00' } })
    fireEvent.click(screen.getByRole('button', { name: '查一下' }))
    expect(await screen.findByText('预览内容')).toBeTruthy()
    expect(api.confirm).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: '确认删除（不可恢复）' }))
    await waitFor(() => expect(api.confirm).toHaveBeenCalledWith('2026-10-25T00:12:33.123456+00:00'))
    expect(await screen.findByText(/审计 seq 7/)).toBeTruthy()
  })
})
