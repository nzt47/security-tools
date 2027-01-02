/**
 * hubDownload 流式进度契约（2027-01-02，Owner 报「下载反应很慢、连点下了几个」）
 * 锁：① 传 onProgress 且响应可流式读取时按 chunk 累加并报 0→中间→最终进度，最后把分块交给 downloadFile；
 *     ② 不传 onProgress 时保持原 res.blob() 路径（其他导出入口行为不变）；
 *     ③ 非 2xx 抛带后端原因的 Error，不触发落盘。
 */
import { afterEach, describe, expect, it, vi } from 'vitest'

const sys = vi.hoisted(() => ({ downloadFile: vi.fn() }))
vi.mock('../../../utils/system', () => ({ downloadFile: sys.downloadFile }))
vi.mock('../../../lib/apiToken', () => ({ getApiToken: () => 'tok' }))

import { hubDownload } from './ui'

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  sys.downloadFile.mockReset()
})

/** 不依赖全局 Response/ReadableStream（jsdom 里不一定有），只搭 hubDownload 真正用到的形状 */
function fakeRes(opts: { chunks?: Uint8Array[]; headers?: Record<string, string>; ok?: boolean; status?: number; body?: unknown }) {
  const headers = opts.headers || {}
  let i = 0
  const chunks = opts.chunks || []
  return {
    ok: opts.ok !== false,
    status: opts.status ?? 200,
    headers: { get: (k: string) => headers[k.toLowerCase()] ?? null },
    body: opts.body !== undefined ? opts.body : {
      getReader: () => ({
        read: async () => (i < chunks.length ? { done: false, value: chunks[i++] } : { done: true, value: undefined }),
        releaseLock: () => {},
      }),
    },
    blob: async () => new Blob(chunks, { type: headers['content-type'] || '' }),
    json: async () => ({ error: '还没构建' }),
  } as unknown as Response
}

describe('hubDownload', () => {
  it('传 onProgress：流式读取、报 0→中间→最终进度，并把分块交给 downloadFile', async () => {
    const fetchMock = vi.fn(async () => fakeRes({
      chunks: [new Uint8Array(4), new Uint8Array(6)],
      headers: {
        'content-length': '10', 'content-type': 'application/gzip',
        'content-disposition': 'attachment; filename="pack.tar.gz"',
      },
    }))
    vi.stubGlobal('fetch', fetchMock)
    const seen: Array<[number, number | null]> = []
    let t = 0
    vi.spyOn(Date, 'now').mockImplementation(() => { t += 200; return t })
    await hubDownload('/api/x/download', 'fallback.tar.gz', (loaded, total) => seen.push([loaded, total]))
    expect(fetchMock).toHaveBeenCalledWith('/api/x/download', { headers: { Authorization: 'Bearer tok' } })
    expect(seen[0]).toEqual([0, 10])
    expect(seen).toContainEqual([4, 10])
    expect(seen[seen.length - 1]).toEqual([10, 10])
    expect(sys.downloadFile).toHaveBeenCalledTimes(1)
    const [name, parts, mime] = sys.downloadFile.mock.calls[0] as [string, BlobPart[], string]
    expect(name).toBe('pack.tar.gz')
    expect(parts).toHaveLength(2)
    expect(mime).toBe('application/gzip')
  })

  it('不传 onProgress：走 res.blob() 原路径，downloadFile 收到一个 Blob', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => fakeRes({
      chunks: [new Uint8Array([97, 98])],
      headers: { 'content-type': 'application/gzip' },
    })))
    await hubDownload('/api/x/download', 'fallback.tar.gz')
    expect(sys.downloadFile).toHaveBeenCalledTimes(1)
    const [name, parts, mime] = sys.downloadFile.mock.calls[0] as [string, BlobPart[], string]
    expect(name).toBe('fallback.tar.gz')
    expect(parts).toHaveLength(1)
    expect(parts[0]).toBeInstanceOf(Blob)
    expect(mime).toBe('application/gzip')
  })

  it('非 2xx：抛出带后端原因的错误且不落盘', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => fakeRes({ ok: false, status: 409 })))
    await expect(hubDownload('/api/x/download', 'f.tar.gz', () => {})).rejects.toThrow(/还没构建（HTTP 409）/)
    expect(sys.downloadFile).not.toHaveBeenCalled()
  })
})
