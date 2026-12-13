/**
 * navStore.jumpTo —— 摘要「去看」的落地动作（2026-12-13）
 * -------------------------------------------------------
 * 钉住三件事：① 写地址栏时把 ?tab= 一起写进去；② 同叶切页签也要让目标页重挂载（jumpNonce+1）；
 * ③ 不带页签时清掉旧的 tab。
 */
import { afterEach, describe, expect, it } from 'vitest'
import { useWorkbenchNav } from './navStore'

/** 用相对地址写 history：jsdom 的 origin 与测试里写死的 http://localhost 不同源会抛 SecurityError */
const setHash = (h: string) => window.history.replaceState(null, '', h)

afterEach(() => {
  setHash('#/workbench?panel=session')
  useWorkbenchNav.setState({ activeKey: 'session', jumpNonce: 0 })
})

describe('navStore · jumpTo', () => {
  it('写到另一个面板并带上页签', () => {
    setHash('#/workbench?panel=session')
    useWorkbenchNav.getState().jumpTo('governance/board', { tab: 'roi' })
    expect(useWorkbenchNav.getState().activeKey).toBe('governance/board')
    expect(useWorkbenchNav.getState().jumpNonce).toBe(1)
    const hash = decodeURIComponent(window.location.hash)
    expect(hash).toContain('panel=governance/board')
    expect(hash).toContain('tab=roi')
  })

  it('同叶切页签也自增 nonce（否则页面不会重挂载、页签不变）', () => {
    setHash('#/workbench?panel=governance/board&tab=pipeline')
    useWorkbenchNav.setState({ activeKey: 'governance/board', jumpNonce: 0 })
    useWorkbenchNav.getState().jumpTo('governance/board', { tab: 'roi' })
    expect(useWorkbenchNav.getState().activeKey).toBe('governance/board')
    expect(useWorkbenchNav.getState().jumpNonce).toBe(1)
    expect(decodeURIComponent(window.location.hash)).toContain('tab=roi')
  })

  it('不带页签时清掉旧的 tab（避免跳到叶级却停在上次的页签）', () => {
    setHash('#/workbench?panel=governance/board&tab=roi')
    useWorkbenchNav.setState({ activeKey: 'governance/board', jumpNonce: 0 })
    useWorkbenchNav.getState().jumpTo('governance/board')
    expect(decodeURIComponent(window.location.hash)).not.toContain('tab=')
  })
})
