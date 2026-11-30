/**
 * GeneralSettingsDialog 行为测试（2026-11-28，2026-11-30 收窄）
 * ------------------------------------------------------------------
 * 【2026-11-30 Owner 调整】取消「通用」分区：对话模式/权限/工作细节/折叠/显示开关
 * 本来就在对话工具条上，设置里再放一遍是重复入口。本文件只钉：
 * ① 分区只剩「快捷键 / 关于」；② Esc 关闭；③ 关于页消费 /api/version。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

import GeneralSettingsDialog from './GeneralSettingsDialog'

const fetchMock = vi.fn()

// apiClient.request 读的是 res.text()（不是 res.json），mock 必须同时给出 text
function jsonResponse(body: unknown, status = 200) {
  const raw = JSON.stringify(body)
  return { ok: status < 400, status, text: async () => raw, json: async () => body }
}

function versionPayload() {
  return {
    code: 200,
    data: {
      backend: {
        commit: 'ff133a287aca0864ad03f4a4fb3006bbc10a0da9',
        commit_subject: 'feat(e3-4): 语音输入',
        committed_at: '2026-11-28T13:10:18+08:00',
        dirty: false,
      },
      frontend: {
        bundle: 'index-CmCuhlu3.js',
        build_commit: 'ff133a287aca0864ad03f4a4fb3006bbc10a0da9',
        built_at: '2026-11-28T13:20:00+08:00',
      },
      process: { pid: 45036, python: '3.12.0', started_at: '2026-11-28T13:21:00+08:00' },
    },
  }
}

beforeEach(() => {
  fetchMock.mockReset()
  fetchMock.mockImplementation(async () => jsonResponse(versionPayload()))
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function renderDialog(overrides: Partial<React.ComponentProps<typeof GeneralSettingsDialog>> = {}) {
  const onClose = vi.fn()
  const onSectionChange = vi.fn()
  render(
    <GeneralSettingsDialog
      open
      section="shortcuts"
      onSectionChange={onSectionChange}
      onClose={onClose}
      {...overrides}
    />,
  )
  return { onClose, onSectionChange }
}

describe('通用设置 · 外壳', () => {
  it('只剩两个分区（通用/外观都已取消），点击分区交给受控回调', () => {
    const { onSectionChange } = renderDialog()
    expect(screen.getByRole('tab', { name: '快捷键' })).toBeTruthy()
    expect(screen.getByRole('tab', { name: '关于' })).toBeTruthy()
    // 2026-11-30：通用分区取消（功能在对话工具条）
    expect(screen.queryByRole('tab', { name: '通用' })).toBeNull()
    // 2026-11-28：外观分区取消（界面主题在顶栏、对话外观在对话工具条）
    expect(screen.queryByRole('tab', { name: '外观' })).toBeNull()

    fireEvent.click(screen.getByRole('tab', { name: '关于' }))
    expect(onSectionChange).toHaveBeenCalledWith('about')
  })

  it('Esc 关闭（ModalBase 捕获阶段）', () => {
    const { onClose } = renderDialog()
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(onClose).toHaveBeenCalledTimes(1)
  })
})

describe('通用设置 · 关于', () => {
  it('消费 /api/version，展示短 commit 与 bundle', async () => {
    renderDialog({ section: 'about' })
    expect((await screen.findAllByText('ff133a287')).length).toBeGreaterThan(0)
    expect(screen.getByText('index-CmCuhlu3.js')).toBeTruthy()
    await waitFor(() => {
      const called = fetchMock.mock.calls.some((call) => String(call[0]).includes('/api/version'))
      expect(called).toBe(true)
    })
  })
})
