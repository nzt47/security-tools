/** 智能体可读主题面板（QuickNote 163①）——只读呈现各线 topics 白名单 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'

vi.mock('@/pages/hub/components/ui', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>()
  return { ...actual, hubGet: vi.fn() }
})

import { hubGet } from '@/pages/hub/components/ui'
import KnowledgeVisibilityPanel from './KnowledgeVisibilityPanel'

afterEach(() => { cleanup(); vi.restoreAllMocks() })

describe('KnowledgeVisibilityPanel', () => {
  it('列出启用线的可读主题类（中文标签），隐藏停用线', async () => {
    vi.mocked(hubGet).mockResolvedValue({ ok: true, lines: [
      { id: 'dev', name: '通用研发 Agent', enabled: true, topics: ['general', 'engineering'] },
      { id: 'ops', name: '运维值守 Agent', enabled: true, topics: ['general', 'ops'] },
      { id: 'off', name: '停用线', enabled: false, topics: ['product'] },
    ] })
    render(<KnowledgeVisibilityPanel />)
    const panel = await screen.findByTestId('kb-visibility-panel')
    expect(panel.textContent).toContain('通用研发 Agent：通用 / 工程')
    expect(panel.textContent).toContain('运维值守 Agent：通用 / 运维')
    expect(panel.textContent).not.toContain('停用线')
  })

  it('接口失败时不渲染、不报错', async () => {
    vi.mocked(hubGet).mockRejectedValue(new Error('HTTP 500'))
    const { container } = render(<KnowledgeVisibilityPanel />)
    await waitFor(() => expect(hubGet).toHaveBeenCalled())
    expect(container.textContent).toBe('')
  })
})
