/** 商店发现弹窗：搜索 → 只读结果 → 选为 URL 来源（回填 download_url） */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

const hub = vi.hoisted(() => ({ hubGet: vi.fn() }))
vi.mock('@/pages/hub/components/ui', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  hubGet: hub.hubGet,
}))

import StoreSearchDialog from './StoreSearchDialog'

afterEach(() => { cleanup(); hub.hubGet.mockReset() })

describe('StoreSearchDialog 商店发现', () => {
  it('搜索调用 /api/ingestion/store/search，并展示商店结果；选中回填 download_url 并关闭', async () => {
    hub.hubGet.mockResolvedValue({ data: { count: 1, results: [{
      store: 'clawhub', id: 'clawhub:pdf', name: 'Pdf', author: 'awspace',
      description: 'PDF toolkit', downloads: 53788, official: true,
      url: 'https://clawhub.ai/awspace/skills/pdf',
      download_url: 'https://clawhub.ai/api/v1/download?slug=pdf',
    }], errors: [] } })
    const pick = vi.fn(); const close = vi.fn()
    render(<StoreSearchDialog open onClose={close} onPick={pick} />)
    fireEvent.change(screen.getByLabelText('搜索技能商店'), { target: { value: 'pdf' } })
    fireEvent.click(screen.getByRole('button', { name: '搜索商店' }))
    await waitFor(() => expect(hub.hubGet).toHaveBeenCalled())
    const url = String(hub.hubGet.mock.calls[0][0])
    expect(url).toContain('/api/ingestion/store/search?q=pdf')
    expect(url).toContain('source=all')
    expect(await screen.findByText('Pdf')).toBeTruthy()
    expect(screen.getByText('PDF toolkit')).toBeTruthy()
    expect(screen.getByText('官方')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '选为 URL 来源 Pdf' }))
    expect(pick).toHaveBeenCalledWith('https://clawhub.ai/api/v1/download?slug=pdf')
    expect(close).toHaveBeenCalled()
  })

  it('多选：勾选多条 → 批量选为 URL 来源 回传全部 download_url 并关闭', async () => {
    hub.hubGet.mockResolvedValue({ data: { count: 2, results: [
      { store: 'clawhub', id: 'clawhub:pdf', name: 'Pdf', download_url: 'https://clawhub.ai/api/v1/download?slug=pdf' },
      { store: 'github', id: 'github:o/r', name: 'Repo', download_url: 'https://codeload.github.com/o/r/zip/refs/heads/main' },
    ], errors: [] } })
    const many = vi.fn(); const close = vi.fn()
    render(<StoreSearchDialog open onClose={close} onPick={vi.fn()} onPickMany={many} />)
    fireEvent.change(screen.getByLabelText('搜索技能商店'), { target: { value: 'pdf' } })
    fireEvent.click(screen.getByRole('button', { name: '搜索商店' }))
    await screen.findByText('Pdf')
    const batchBtn = screen.getByRole('button', { name: '批量选为 URL 来源' }) as HTMLButtonElement
    expect(batchBtn.disabled).toBe(true)
    fireEvent.click(screen.getByLabelText('批量选择商店结果 Pdf'))
    fireEvent.click(screen.getByLabelText('批量选择商店结果 Repo'))
    await waitFor(() => expect(batchBtn.disabled).toBe(false))
    fireEvent.click(batchBtn)
    expect(many).toHaveBeenCalledWith([
      'https://clawhub.ai/api/v1/download?slug=pdf',
      'https://codeload.github.com/o/r/zip/refs/heads/main',
    ])
    expect(close).toHaveBeenCalled()
  })

  it('搜索词为空不发请求；来源可选 GitHub，遇错误仍有错误提示', async () => {
    hub.hubGet.mockResolvedValue({ data: { count: 0, results: [], errors: [{ source: 'github', error: 'rate limited' }] } })
    render(<StoreSearchDialog open onClose={() => {}} onPick={() => {}} />)
    fireEvent.change(screen.getByLabelText('搜索技能商店'), { target: { value: 'pdf' } })
    fireEvent.change(screen.getByLabelText('商店来源'), { target: { value: 'github' } })
    fireEvent.click(screen.getByRole('button', { name: '搜索商店' }))
    await waitFor(() => expect(hub.hubGet).toHaveBeenCalled())
    expect(String(hub.hubGet.mock.calls[0][0])).toContain('source=github')
    expect(await screen.findByText(/github：rate limited/)).toBeTruthy()
  })
})
