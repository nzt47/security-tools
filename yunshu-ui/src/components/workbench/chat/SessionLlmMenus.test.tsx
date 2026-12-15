/**
 * SessionLlmMenus 测试（2026-12-15）
 * ------------------------------------------------------------------
 * 锁：① 默认展示后端回的生效模型/推理等级，不自己造默认；
 * ② 模型菜单列出实例并按提供方分组；选择 → PUT /api/sessions/<id>/llm {instance_id} 并更新触发按钮；
 * ③ 推理等级菜单选择 → PUT {reasoning_effort}；
 * ④ 未选会话时两个按钮禁用；失败时菜单保持打开且就地报错。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

const h = vi.hoisted(() => ({
  state: null as any,
  getLlm: vi.fn(async () => h.state),
  setLlm: vi.fn(async (_id: string, patch: any) => {
    if (patch.instance_id !== undefined) {
      h.state = {
        ...h.state,
        instance_id: patch.instance_id,
        effective: patch.instance_id
          ? { ...h.state.effective, instance_id: patch.instance_id, instance_name: 'deepseek-pro', model: 'deepseek-flash' }
          : { ...h.state.effective, instance_id: 'i-flash', instance_name: 'deepseek-flash', model: 'deepseek-flash' },
      }
    }
    if (patch.reasoning_effort !== undefined) {
      h.state = { ...h.state, reasoning_effort: patch.reasoning_effort }
    }
    return h.state
  }),
}))

vi.mock('../../../lib/sessionApi', () => ({
  sessionApi: {
    getLlm: (...a: unknown[]) => h.getLlm(...(a as [])),
    setLlm: (...a: unknown[]) => h.setLlm(...(a as [string, any])),
  },
}))

import { SessionLlmMenus } from './SessionLlmMenus'

beforeEach(() => {
  h.state = {
    ok: true, session_id: 's1', instance_id: null, reasoning_effort: null,
    effective: { source: 'instance', provider: 'deepseek', model: 'deepseek-flash', instance_id: 'i-flash', instance_name: 'deepseek-flash' },
    default_instance_id: 'i-flash',
    instances: [
      { id: 'i-flash', name: 'deepseek-flash', provider: 'DeepSeek', model: 'deepseek-flash', enabled: true, is_default: true },
      { id: 'i-pro', name: 'deepseek-pro', provider: 'deepseek', model: 'deepseek-flash', enabled: true, is_default: false },
    ],
    effort_options: [
      { id: null, name: '默认', hint: '跟随模型默认' },
      { id: 'low', name: '低', hint: '延迟敏感' },
      { id: 'high', name: '高', hint: '平衡' },
      { id: 'max', name: '最大', hint: '质量优先' },
      { id: 'off', name: '关闭', hint: '不思考' },
    ],
  }
  h.getLlm.mockClear()
  h.setLlm.mockClear()
})

afterEach(cleanup)

describe('SessionLlmMenus · 模型与推理等级（DSH 同款）', () => {
  it('默认显示后端回的生效模型与推理等级', async () => {
    render(<SessionLlmMenus sessionId="s1" />)
    const modelBtn = await screen.findByRole('button', { name: '模型：deepseek-flash' })
    expect(modelBtn).toBeTruthy()
    expect(screen.getByRole('button', { name: '推理等级：默认' })).toBeTruthy()
    expect(h.getLlm).toHaveBeenCalledWith('s1')
  })

  it('模型菜单列出实例；选择 → PUT instance_id 并更新触发按钮', async () => {
    render(<SessionLlmMenus sessionId="s1" />)
    fireEvent.click(await screen.findByRole('button', { name: '模型：deepseek-flash' }))
    const opt = await screen.findByText('deepseek-pro')
    fireEvent.click(opt)
    await waitFor(() => expect(h.setLlm).toHaveBeenCalledWith('s1', { instance_id: 'i-pro' }))
    await waitFor(() => expect(screen.getByRole('button', { name: '模型：deepseek-pro' })).toBeTruthy())
  })

  it('推理等级菜单选择 max → PUT reasoning_effort 并更新按钮', async () => {
    render(<SessionLlmMenus sessionId="s1" />)
    fireEvent.click(await screen.findByRole('button', { name: '推理等级：默认' }))
    fireEvent.click(await screen.findByText('最大'))
    await waitFor(() => expect(h.setLlm).toHaveBeenCalledWith('s1', { reasoning_effort: 'max' }))
    await waitFor(() => expect(screen.getByRole('button', { name: '推理等级：最大' })).toBeTruthy())
  })

  it('未选会话：两个按钮禁用', async () => {
    render(<SessionLlmMenus sessionId={null} />)
    expect((screen.getByTestId('session-model-menu') as HTMLButtonElement).disabled).toBe(true)
    expect((screen.getByTestId('session-reasoning-menu') as HTMLButtonElement).disabled).toBe(true)
    expect(h.getLlm).not.toHaveBeenCalled()
  })

  it('保存失败：菜单不关闭且就地显示错误', async () => {
    h.setLlm.mockRejectedValueOnce(new Error('模型实例已停用'))
    render(<SessionLlmMenus sessionId="s1" />)
    fireEvent.click(await screen.findByRole('button', { name: '模型：deepseek-flash' }))
    fireEvent.click(await screen.findByText('deepseek-pro'))
    expect(await screen.findByText('模型实例已停用')).toBeTruthy()
    expect(screen.getByRole('menu', { name: '模型选择' })).toBeTruthy()
  })
})
