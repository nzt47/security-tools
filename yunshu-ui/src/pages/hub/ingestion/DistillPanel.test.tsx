/**
 * 过程蒸馏（能力获取 Tab）—— 2 条端点
 * 锁：健康读取；query/paths 至少一个（本地先拦）；提交参数形状。
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

const api = vi.hoisted(() => ({ hubGet: vi.fn(), hubPost: vi.fn() }))
vi.mock('../components/ui', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  hubGet: api.hubGet,
  hubPost: api.hubPost,
}))

import DistillPanel from './DistillPanel'

afterEach(() => {
  cleanup()
  api.hubGet.mockReset()
  api.hubPost.mockReset()
  delete (Element.prototype as unknown as Record<string, unknown>).scrollIntoView
})

function gets() {
  api.hubGet.mockImplementation(async (url: string) => {
    if (url === '/api/process-distill/health') {
      return { ok: true, llm_configured: true, artifacts: ['workflow', 'skill'] }
    }
    return {}
  })
}

describe('DistillPanel', () => {
  it('读取蒸馏可用性并显示', async () => {
    gets()
    render(<DistillPanel />)
    await waitFor(() => expect(api.hubGet).toHaveBeenCalledWith('/api/process-distill/health'))
    expect(await screen.findByText(/"llm_configured": true/)).toBeTruthy()
  })

  it('query 与 paths 都空时本地拦住', async () => {
    gets()
    render(<DistillPanel />)
    await screen.findByLabelText('蒸馏 query')
    // 【2026-12-24 CI flake 实伤】健康检查（busy='load'）返回前「执行蒸馏」按钮是 disabled 的；
    //   测试原先一找到输入框就点，微任务竞速下点击被 disabled 吞掉 ⇒ 错误文案永远不出现
    //   （本机 5/5 过，CI 偶发红）。先等健康读取完成、按钮可用，再点，钉住这个前置条件。
    await waitFor(() => expect(
      screen.getByRole('button', { name: '执行蒸馏' }),
    ).not.toBeDisabled())
    fireEvent.click(screen.getByRole('button', { name: '执行蒸馏' }))
    expect(await screen.findByText(/至少提供一个/)).toBeTruthy()
    expect(api.hubPost).not.toHaveBeenCalled()
  })

  it('带 query/paths 时 POST 正确载荷', async () => {
    gets()
    api.hubPost.mockResolvedValue({ ok: true, artifacts: [] })
    render(<DistillPanel />)
    await screen.findByLabelText('蒸馏 query')
    fireEvent.change(screen.getByLabelText('蒸馏 query'), { target: { value: '把排障流程固化成工作流' } })
    fireEvent.change(screen.getByLabelText('蒸馏素材路径'), { target: { value: 'docs/a.md, docs/b.md' } })
    fireEvent.click(screen.getByRole('button', { name: '执行蒸馏' }))
    await waitFor(() => expect(api.hubPost).toHaveBeenCalledWith('/api/process-distill/distill', {
      query: '把排障流程固化成工作流', paths: ['docs/a.md', 'docs/b.md'], top_k: 5,
    }))
  })
})
