/** 记忆管理联机帮助（2026-12-31 QuickNote 165）—— 六个 Tab 操作指南与经验库来源说明 */
import { describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach } from 'vitest'
import MemoryHelp from './MemoryHelp'

afterEach(cleanup)

describe('MemoryHelp', () => {
  it('列出六个 Tab 的操作指南，并说明经验不是页面自动生成、可手工导入', () => {
    render(<MemoryHelp open onClose={() => {}} />)
    for (const t of ['记忆结构', '向量记忆', '知识库系统', '经验库', '全库检索', '记忆运维']) {
      // 页头副标题也列出六个 Tab 名 ⇒ 会出现多次，用 getAllByText
      expect(screen.getAllByText(new RegExp(t)).length).toBeGreaterThanOrEqual(1)
    }
    for (const re of [/经验不是页面自动生成的/, /手工引入其他智能体的经验/, /experience_cli extract/, /general 是默认公共类/]) {
      expect(screen.getAllByText(re).length).toBeGreaterThanOrEqual(1)
    }
  })

  it('点「知道了」回调 onClose', () => {
    const onClose = vi.fn()
    render(<MemoryHelp open onClose={onClose} />)
    fireEvent.click(screen.getByRole('button', { name: '知道了' }))
    expect(onClose).toHaveBeenCalled()
  })

  it('open=false 不渲染', () => {
    render(<MemoryHelp open={false} onClose={() => {}} />)
    expect(screen.queryByText(/记忆管理 · 使用手册/)).toBeNull()
  })
})
