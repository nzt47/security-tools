/** 向量记忆 Tab 重构（2026-12-29）：真源统计 / 最近写入 / 语义检索 / 手动写向量库 / 单条删除 / 折叠导入 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

const api = vi.hoisted(() => ({
  fetchVectorStats: vi.fn(),
  fetchRecentVectors: vi.fn(),
  searchVectorMemory: vi.fn(),
  addVectorMemory: vi.fn(),
  deleteVectorMemory: vi.fn(),
}))

const envelope = vi.hoisted(() => ({ getEnvelope: vi.fn() }))

vi.mock('@/lib/vectorMemoryApi', () => api)
vi.mock('@/api/envelope', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  getEnvelope: envelope.getEnvelope,
}))
vi.mock('./MemoryImportPanel', () => ({
  default: () => <div data-testid="import-panel-stub">外部记忆导入面板</div>,
}))

import MemoryPage from './index'

const RECENT = [
  { id: 'mem_1', content: '用户偏好：回答先给结论，再给依据', metadata: { source: 'manual' }, timestamp: '2026-12-29T10:00:00' },
  { id: 'mem_2', content: '外部导入的记忆内容', metadata: { source: 'memory_import' }, timestamp: '2026-12-28T09:00:00' },
]
const HITS = [
  { id: 'mem_3', content: '检索命中的记忆内容', metadata: { type: 'conversation', _distance: 0.412 }, timestamp: '2026-12-27T08:00:00' },
]

beforeEach(() => {
  api.fetchVectorStats.mockResolvedValue({ available: true, count: 988, total_memories: 988 })
  api.fetchRecentVectors.mockResolvedValue(RECENT)
  api.searchVectorMemory.mockResolvedValue(HITS)
  api.addVectorMemory.mockResolvedValue({ ok: true, item_id: 'mem_new' })
  api.deleteVectorMemory.mockResolvedValue({ ok: true, deleted: true, item_id: 'mem_1' })
  envelope.getEnvelope.mockResolvedValue({ message_count: 492 })
})

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

describe('MemoryPage（向量记忆）', () => {
  it('统计取自真实来源：向量文档 988 / 对话缓冲 492，并列出最近写入', async () => {
    render(<MemoryPage />)
    expect(await screen.findByText('988')).toBeTruthy()
    expect(screen.getByText('492')).toBeTruthy()
    expect(screen.getAllByTestId('vector-recent-row')).toHaveLength(2)
    expect(screen.getByText('用户偏好：回答先给结论，再给依据')).toBeTruthy()
    expect(screen.getByText(/向量文档用于本页的语义检索/)).toBeTruthy()
    expect(envelope.getEnvelope).toHaveBeenCalledWith('/api/memory/overview')
    expect(api.fetchVectorStats).toHaveBeenCalledTimes(1)
  })

  it('语义检索：结果显示距离/相关度（metadata._distance）且可删除单条', async () => {
    render(<MemoryPage />)
    await screen.findByText('988')
    fireEvent.change(screen.getByLabelText('语义检索输入'), { target: { value: '发布流程' } })
    fireEvent.click(screen.getByTestId('vector-search-submit'))
    await waitFor(() => expect(api.searchVectorMemory).toHaveBeenCalledWith('发布流程', 10))
    expect(await screen.findByText('检索命中的记忆内容')).toBeTruthy()
    expect(screen.getByText(/距离 0\.412/)).toBeTruthy()
    expect(screen.getAllByTestId('vector-search-row')).toHaveLength(1)
  })

  it('手动添加走 /api/vector/add（不是对话缓冲）并清空输入', async () => {
    render(<MemoryPage />)
    await screen.findByText('988')
    fireEvent.change(screen.getByLabelText('要写入向量库的内容'), { target: { value: '新记住的约定' } })
    fireEvent.click(screen.getByRole('button', { name: /写入向量库/ }))
    await waitFor(() => expect(api.addVectorMemory).toHaveBeenCalledWith('新记住的约定', { source: 'manual', origin: 'memory_page' }))
    const notice = await screen.findByTestId('memory-page-notice')
    expect(notice.textContent).toContain('已写入向量库')
    expect((screen.getByLabelText('要写入向量库的内容') as HTMLTextAreaElement).value).toBe('')
  })

  it('删除向量记忆：先出现确认按钮，确认后才 DELETE', async () => {
    render(<MemoryPage />)
    await screen.findByText('988')
    // 删除成功后的刷新会重新拉取：这里让后端表现为已经删掉 mem_1
    api.fetchRecentVectors.mockResolvedValue([RECENT[1]])
    api.fetchVectorStats.mockResolvedValue({ available: true, count: 987, total_memories: 987 })
    fireEvent.click(screen.getByLabelText('删除向量记忆 mem_1'))
    expect(api.deleteVectorMemory).not.toHaveBeenCalled()
    fireEvent.click(await screen.findByTestId('vector-delete-confirm'))
    await waitFor(() => expect(api.deleteVectorMemory).toHaveBeenCalledWith('mem_1'))
    await waitFor(() => expect(screen.queryByText('用户偏好：回答先给结论，再给依据')).toBeNull())
    expect((await screen.findByTestId('memory-page-notice')).textContent).toContain('已删除')
  })

  it('外部记忆导入面板默认不渲染，可展开/收起', async () => {
    render(<MemoryPage />)
    await screen.findByText('988')
    expect(screen.queryByTestId('import-panel-stub')).toBeNull()
    fireEvent.click(screen.getByTestId('memory-import-toggle'))
    expect(await screen.findByTestId('import-panel-stub')).toBeTruthy()
    fireEvent.click(screen.getByTestId('memory-import-toggle'))
    await waitFor(() => expect(screen.queryByTestId('import-panel-stub')).toBeNull())
  })
})
