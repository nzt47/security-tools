/**
 * 提示词实验室深链解析（「本轮装配 · 查看完整请求」的落点参数）
 * 纯函数：不碰 DOM / 路由，只回答"这条 hash 想去哪个 Tab、定位哪个会话"。
 */
import { describe, expect, it } from 'vitest'
import { readPromptLabDeepLink } from './deepLink'

const TABS = ['factors', 'identity', 'llm-monitor']

describe('提示词实验室深链解析', () => {
  it('读到 tab 与 session（hash 形态）', () => {
    expect(readPromptLabDeepLink('#/workbench?panel=prompt-lab&tab=llm-monitor&session=s-1', TABS))
      .toEqual({ tab: 'llm-monitor', session: 's-1' })
  })

  it('没有 query 时返回空（宁可停在默认 Tab，也不落到不存在的分支）', () => {
    expect(readPromptLabDeepLink('#/workbench', TABS)).toEqual({ tab: '', session: '' })
  })

  it('非法 tab 丢弃，但 session 保留（并能解码）', () => {
    expect(readPromptLabDeepLink('#/workbench?tab=nope&session=s%202', TABS))
      .toEqual({ tab: '', session: 's 2' })
  })

  it('空 session 当没带', () => {
    expect(readPromptLabDeepLink('#/workbench?tab=llm-monitor&session=', TABS))
      .toEqual({ tab: 'llm-monitor', session: '' })
  })

  it('异常输入不抛', () => {
    expect(readPromptLabDeepLink('', TABS)).toEqual({ tab: '', session: '' })
    expect(readPromptLabDeepLink('#/workbench?%', TABS)).toEqual({ tab: '', session: '' })
  })
})
