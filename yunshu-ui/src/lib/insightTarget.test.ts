/**
 * insightTarget —— 摘要的「归属」文案与深链（2026-12-13）
 * ------------------------------------------------------
 * 钉住：页签中文名、`叶子 › 页签` 的拼法、深链形状（与后端 _deep_link 逐字同形）、
 * 以及"没有页签就只说叶子"（叶级读数不硬凑一个 TAB）。
 */
import { describe, expect, it } from 'vitest'
import {
  INSIGHT_TAB_LABELS, insightHref, insightPanelLabel, insightTabLabel,
  insightTargetText, isAppLink,
} from './insightTarget'

describe('insightTarget · 归属与跳转', () => {
  it('页签中文名与页面 TABS 一致（关键几个）', () => {
    expect(insightTabLabel('governance/board', 'roi')).toBe('成本 ROI')
    expect(insightTabLabel('governance/board', 'pipeline')).toBe('消化流水线')
    expect(insightTabLabel('panorama/health', 'alerts')).toBe('告警')
  })

  it('拼成「叶子 › 页签」', () => {
    expect(insightTargetText('governance/board', 'roi')).toBe('治理看板 › 成本 ROI')
    expect(insightPanelLabel('governance/board')).toBe('治理看板')
  })

  it('没有页签只显示叶子（叶级读数不硬凑 TAB）', () => {
    expect(insightTargetText('governance/board', '')).toBe('治理看板')
  })

  it('未知页签原样显示 key（不猜、不吞）', () => {
    expect(insightTargetText('governance/board', 'no-such-tab')).toBe('治理看板 › no-such-tab')
  })

  it('深链与后端同形（panel 的 / 要编码）', () => {
    expect(insightHref('governance/board', 'roi')).toBe('#/workbench?panel=governance%2Fboard&tab=roi')
    expect(insightHref('governance/board', '')).toBe('#/workbench?panel=governance%2Fboard')
  })

  it('只认 #/ 开头的 app 内链接（旧日志里可能是 GitHub）', () => {
    expect(isAppLink('#/workbench?panel=x')).toBe(true)
    expect(isAppLink('https://github.com/a/b')).toBe(false)
    expect(isAppLink(undefined)).toBe(false)
  })

  it('登记表里的每个面板都是真导航项（防止拼错 key 静默退化成 key 原文）', () => {
    for (const panel of Object.keys(INSIGHT_TAB_LABELS)) {
      expect(insightPanelLabel(panel)).not.toBe(panel)
    }
  })
})
