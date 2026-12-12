/**
 * 资产管理列表页 —— 本地条目可编辑、子系统条目只读
 *
 * 锁三件（2026-12-08 加编辑能力时补）：
 *   ① 子系统条目（source=system）不出现「编辑/删除」，只显示「系统」；
 *   ② 「编辑」把条目内容灌进多行输入框，保存走 PUT（不是再 POST 一条新的）；
 *   ③ 新增仍走 POST。
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

const api = vi.hoisted(() => ({
  hubGet: vi.fn(), hubPost: vi.fn(), hubPut: vi.fn(), hubDelete: vi.fn(), hubDownload: vi.fn(),
}))
vi.mock('../components/ui', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  hubGet: api.hubGet,
  hubPost: api.hubPost,
  hubPut: api.hubPut,
  hubDelete: api.hubDelete,
  hubDownload: api.hubDownload,
}))

import AssetsPage from './index'

const MEMORY_TRUTH = {
  buffer: {
    count: 18,
    source: 'data/messages.jsonl',
    basis: '对话缓冲（messages 条数）',
    note: '摘要压缩后清空重建；与「记忆管理」同源',
  },
  long_term: {
    count: 5,
    vector_count: 848,
    source: 'data/memory/long_term.db · long_term_memory；data/memory/agent_memory_vec.db',
    basis: '长期记忆（long_term 条数 / 向量条数）',
  },
  legacy_json: { count: 1659, source: 'data/memory/agent_memory.json', basis: '旧 JSON（迁移前源，非运行时真源）' },
}
const OVERVIEW = {
  overview: { memory: 2, prompts: 0, tools: 0, skills: 0, habits: 0, inspires: 0, hobbies: 0, interactions: 0, total: 2 },
  memory_truth: MEMORY_TRUTH,
}
const MEMORY = {
  items: [
    { id: 'sys_1', title: '系统记忆', description: 'user', source: 'system' },
    { id: 'local_1', title: '本地补录', description: 'message', source: 'local' },
  ],
  count: 2,
  total: 2,
}

function mockRoutes() {
  api.hubGet.mockImplementation((url: string) => {
    if (url === '/api/assets/overview') return Promise.resolve(OVERVIEW)
    if (url === '/api/assets/memory') return Promise.resolve(MEMORY)
    if (url === '/api/assets/backup/list') return Promise.resolve({ backups: [] })
    return Promise.resolve({})
  })
}

afterEach(() => {
  cleanup()
  Object.values(api).forEach((fn) => fn.mockReset())
})

describe('AssetsPage', () => {
  it('子系统条目只读、本地条目可编辑，保存走 PUT 同一个 id', async () => {
    mockRoutes()
    api.hubPut.mockResolvedValue({ ok: true, item: { id: 'local_1' } })
    render(<AssetsPage />)

    // 等列表上屏
    expect(await screen.findByText('本地补录')).toBeTruthy()
    // 「记忆数据」标题必须自证口径：这是对话缓冲，不是长期记忆库（Owner 反馈 #53）
    expect(screen.getByText(/对话记忆缓冲/)).toBeTruthy()
    expect(screen.getByText('系统记忆')).toBeTruthy()
    // 系统条目只显示「系统」，可编辑/删除的按钮只有一个（本地那条）
    expect(screen.getAllByText('系统').length).toBe(1)
    const editButtons = screen.getAllByRole('button', { name: '编辑' })
    expect(editButtons.length).toBe(1)

    fireEvent.click(editButtons[0])
    // 页内还有备份面板的输入框 ⇒ 按 placeholder 定位这个多行草稿框
    const box = screen.getByPlaceholderText(/修改条目内容/) as HTMLTextAreaElement
    expect(box.value).toBe('本地补录')

    fireEvent.change(box, { target: { value: '改后的内容' } })
    fireEvent.click(screen.getByRole('button', { name: '保存' }))
    await waitFor(() => expect(api.hubPut).toHaveBeenCalledWith('/api/assets/memory/local_1', { title: '改后的内容' }))
    // 编辑保存绝不能变成"再 POST 一条"
    expect(api.hubPost).not.toHaveBeenCalled()
  })

  it('记忆两栏分开列：对话缓冲 / 长期记忆（long_term + 向量）各自标来源', async () => {
    mockRoutes()
    render(<AssetsPage />)
    await screen.findByText('本地补录')

    // 左栏 = 对话缓冲（18），右栏 = 长期记忆（5 条 + 848 向量）：三个数来自三处真源
    expect(screen.getByText('对话缓冲（messages 条数）')).toBeTruthy()
    expect(screen.getByText('18')).toBeTruthy()
    expect(screen.getByText('长期记忆（long_term 条数 / 向量条数）')).toBeTruthy()
    expect(screen.getByText('5')).toBeTruthy()
    expect(screen.getByText('848')).toBeTruthy()
    // 两栏来源必须分别写出（同源就等于又退回"一张卡一个数"）
    expect(screen.getByText(/来源：data\/messages\.jsonl/)).toBeTruthy()
    expect(screen.getByText(/来源：data\/memory\/long_term\.db/)).toBeTruthy()
    // 旧 JSON 只是旁注：明确标成"非运行时真源"
    expect(document.body.textContent).toContain('1659')
  })

  it('取不到真源时显示「—」，不折算 0', async () => {
    api.hubGet.mockImplementation((url: string) => {
      if (url === '/api/assets/overview') {
        return Promise.resolve({
          overview: { memory: 0 },
          memory_truth: {
            buffer: { count: null, source: 'data/messages.jsonl', basis: '对话缓冲（messages 条数）' },
            long_term: {
              count: null,
              vector_count: null,
              source: 'data/memory/long_term.db · long_term_memory；data/memory/agent_memory_vec.db',
              basis: '长期记忆（long_term 条数 / 向量条数）',
            },
            legacy_json: { count: null, source: 'data/memory/agent_memory.json', basis: '旧 JSON（迁移前源，非运行时真源）' },
          },
        })
      }
      if (url === '/api/assets/memory') return Promise.resolve(MEMORY)
      if (url === '/api/assets/backup/list') return Promise.resolve({ backups: [] })
      return Promise.resolve({})
    })
    render(<AssetsPage />)
    await screen.findByText('本地补录')

    // 两栏 + 旧 JSON 三处都显示「—」（把"读不到"与"0 条"分开）
    expect(screen.getAllByText('—').length).toBeGreaterThanOrEqual(3)
  })

  it('新增仍走 POST；多行内容允许换行（回车不提交）', async () => {
    mockRoutes()
    api.hubPost.mockResolvedValue({ ok: true })
    render(<AssetsPage />)
    await screen.findByText('本地补录')

    const box = screen.getByPlaceholderText(/添加记忆数据条目/) as HTMLTextAreaElement
    fireEvent.change(box, { target: { value: '第一行\n第二行' } })
    fireEvent.keyDown(box, { key: 'Enter' })          // 裸回车 = 换行，不提交
    expect(api.hubPost).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: '添加' }))
    await waitFor(() => expect(api.hubPost).toHaveBeenCalledWith('/api/assets/memory', { title: '第一行\n第二行' }))
  })
})
