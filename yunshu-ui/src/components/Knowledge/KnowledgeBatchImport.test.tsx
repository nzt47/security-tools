/** 知识库批量导入面板（QuickNote 163②）—— multipart 提交、dry_run 预览、结果回显 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

vi.mock('@/lib/apiToken', () => ({ authHeader: () => ({ Authorization: 'Bearer test-token' }) }))

import KnowledgeBatchImport from './KnowledgeBatchImport'

afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals() })

function mockFetch(body: unknown, ok = true) {
  const fn = vi.fn().mockResolvedValue({ ok, status: ok ? 200 : 400, json: async () => body })
  vi.stubGlobal('fetch', fn)
  return fn
}

function pickFile(input: HTMLElement, files: File[]) {
  Object.defineProperty(input, 'files', { configurable: true, value: files })
  fireEvent.change(input)
}

describe('KnowledgeBatchImport', () => {
  it('选择文档开始导入：multipart 含 files/topic/type/tags，完成后回调刷新', async () => {
    const fetchMock = mockFetch({ ok: true, imported: 1, skipped: 0, failed: 0, batch_id: 'b123',
      results: [{ filename: 'doc.md', status: 'imported', slug: 'doc' }] })
    const onImported = vi.fn()
    render(<KnowledgeBatchImport onImported={onImported} />)
    const file = new File(['# 文档\n正文'], 'doc.md', { type: 'text/markdown' })
    pickFile(screen.getByLabelText('选择知识文件（可多选）'), [file])
    fireEvent.change(screen.getByLabelText('批量导入主题类'), { target: { value: 'ops' } })
    fireEvent.change(screen.getByLabelText('批量导入标签'), { target: { value: 'a,b' } })
    fireEvent.click(screen.getByRole('button', { name: '开始导入' }))
    await waitFor(() => expect(fetchMock).toHaveBeenCalled())
    const [url, opts] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/knowledge/import/batch')
    expect(opts.method).toBe('POST')
    const form = opts.body as FormData
    expect(form.get('topic')).toBe('ops')
    expect(form.get('type')).toBe('concepts')
    expect(form.get('tags')).toBe('a,b')
    expect(form.getAll('files')).toHaveLength(1)
    await waitFor(() => expect(onImported).toHaveBeenCalled())
    expect((await screen.findByTestId('batch-import-summary')).textContent).toContain('导入完成：成功 1 / 跳过 0 / 失败 0')
    expect(screen.getByTestId('batch-import-summary').textContent).toContain('b123')
  })

  it('仅预览：带 dry_run=1 且不触发刷新回调', async () => {
    const fetchMock = mockFetch({ ok: true, dry_run: true, imported: 1, skipped: 0, failed: 0, batch_id: null,
      results: [{ filename: 'doc.md', status: 'would_import', slug: 'doc' }] })
    const onImported = vi.fn()
    render(<KnowledgeBatchImport onImported={onImported} />)
    pickFile(screen.getByLabelText('选择知识文件（可多选）'), [new File(['正文'], 'doc.txt', { type: 'text/plain' })])
    fireEvent.click(screen.getByRole('checkbox'))
    fireEvent.click(screen.getByRole('button', { name: '预览校验' }))
    await waitFor(() => expect(fetchMock).toHaveBeenCalled())
    const form = fetchMock.mock.calls[0][1].body as FormData
    expect(form.get('dry_run')).toBe('1')
    expect(onImported).not.toHaveBeenCalled()
    expect((await screen.findByTestId('batch-import-summary')).textContent).toContain('预览：成功 1 / 跳过 0 / 失败 0')
  })

  it('未选文件时提交给出提示，不发请求', async () => {
    const fetchMock = mockFetch({ ok: true })
    render(<KnowledgeBatchImport />)
    expect((screen.getByRole('button', { name: '开始导入' }) as HTMLButtonElement).disabled).toBe(true)
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('后端返回错误时展示 error 文案', async () => {
    mockFetch({ ok: false, error: '非法 topic: nope' }, false)
    render(<KnowledgeBatchImport />)
    pickFile(screen.getByLabelText('选择知识文件（可多选）'), [new File(['正文'], 'a.md')])
    fireEvent.click(screen.getByRole('button', { name: '开始导入' }))
    expect(await screen.findByText(/非法 topic: nope/)).toBeTruthy()
  })
})
