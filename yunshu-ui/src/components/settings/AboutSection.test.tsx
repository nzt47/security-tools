/**
 * AboutSection · 「打开配置文件」行为测试（2026-11-30）
 * ------------------------------------------------------------------
 * 钉两件事：
 *  ① 按钮真的 POST 到 /api/cp/config-file/open（不是 GET、不是别的路径）；
 *  ② 后端拒绝时把**后端给的中文原因**显示出来（不吞成 "HTTP 403"）。
 * 为什么值得一条测试：这条链路的后端只"打开窗口、不回读内容"，前端拿不到任何内容可断言，
 * 唯一能钉的就是"调用发生了 / 失败被如实显示"。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

import AboutSection from './AboutSection'
// 路径字面量只住在 endpoints.ts（口径 §11 / endpoints.ts 文件头纪律 ①）——
// 测试里也引用常量，不写字面量，否则契约对拍的"散落字面量"计数会被测试文件带高。
import { CP_OPEN_CONFIG_FILE } from '@/api/endpoints'

const fetchMock = vi.fn()

// apiClient.request 读 res.text()（不是 res.json），mock 必须同时给出 text
function jsonResponse(body: unknown, status = 200) {
  const raw = JSON.stringify(body)
  return { ok: status < 400, status, text: async () => raw, json: async () => body }
}

const VERSION = {
  code: 200,
  data: {
    backend: { commit: 'a32292fab3523e0c476e31f60bcf3a992e6ec6d4', commit_subject: 'x', committed_at: '2026-11-30T18:57:09+08:00' },
    frontend: { bundle: 'index-BVuy_nTi.js', build_commit: 'a32292fab3523e0c476e31f60bcf3a992e6ec6d4', built_at: '2026-11-30T19:00:00+08:00' },
    process: { pid: 51072, python: '3.12.0', started_at: '2026-11-30T19:46:43+08:00' },
  },
}

function mockApi(open: () => unknown) {
  fetchMock.mockImplementation(async (url: string) => {
    if (String(url).includes('/api/version')) return jsonResponse(VERSION)
    return open()
  })
}

beforeEach(() => {
  fetchMock.mockReset()
  mockApi(() => jsonResponse({ ok: true, file: '.env' }))
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('关于 · 打开配置文件', () => {
  it('点击后用 POST 调 /api/cp/config-file/open 并提示已打开', async () => {
    render(<AboutSection />)
    const button = await screen.findByRole('button', { name: /打开配置文件/ })
    fireEvent.click(button)
    await waitFor(() => {
      const call = fetchMock.mock.calls.find((c) => String(c[0]).includes(CP_OPEN_CONFIG_FILE))
      expect(call).toBeTruthy()
      expect((call?.[1] as RequestInit | undefined)?.method).toBe('POST')
    })
    expect(await screen.findByText(/已用系统默认程序打开 \.env/)).toBeTruthy()
  })

  it('后端拒绝时显示后端给的原因（不吞成 HTTP 403）', async () => {
    mockApi(() => jsonResponse({ ok: false, code: 'not_local', message: '只允许在本机打开配置文件' }, 403))
    render(<AboutSection />)
    fireEvent.click(await screen.findByRole('button', { name: /打开配置文件/ }))
    expect(await screen.findByText(/只允许在本机打开配置文件/)).toBeTruthy()
  })
})
