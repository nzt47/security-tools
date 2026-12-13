/**
 * 统一工作台导航状态（Zustand）
 * ------------------------------------------------
 * 管理当前选中的导航项；ContentPanel 据此渲染对应功能页。
 * 导航选中项不做持久化（会话级状态，刷新回默认）。
 */
import { create } from 'zustand'
import { DEFAULT_NAV_KEY, searchForNavKey } from './hubNav'

interface WorkbenchNavState {
  /** 当前选中导航 key（如 'session'、'panorama/sensors'、'admin/users'） */
  activeKey: string
  /**
   * 「外部跳转到某个面板/页签」的自增计数（2026-12-13）。
   * ContentPanel 把它放进 key ⇒ 目标页**强制重挂载**，挂载时才会重新读 URL 里的 ?tab=。
   * 为什么需要：叶子内切页签是 replaceState（不触发 hashchange、不重新挂载），
   * 光改地址栏页面不会动；而"摘要→去看"要的正是"切到那个页签"。
   */
  jumpNonce: number
  setActiveKey: (key: string) => void
  /** 跳到某面板（可带页签）：写地址栏 + 触发重挂载 */
  jumpTo: (key: string, opts?: { tab?: string }) => void
}

/** 把 panel (+tab) 写进 hash 的 query（replaceState，不产生历史记录） */
function writeNavHash(key: string, tab: string): void {
  if (typeof window === 'undefined') return
  try {
    const raw = window.location.hash || ''
    const base = raw.split('?')[0] || '#/workbench'
    const current = raw.includes('?') ? '?' + raw.split('?')[1] : ''
    const next = searchForNavKey(current, key)
    const params = new URLSearchParams(next.replace(/^\?/, ''))
    const t = String(tab || '').trim()
    if (t) params.set('tab', t)
    else params.delete('tab')
    const query = params.toString()
    window.history.replaceState({}, '', base + (query ? '?' + query : ''))
  } catch {
    /* 无 history 的测试环境：只保留内存态 */
  }
}

export const useWorkbenchNav = create<WorkbenchNavState>((set) => ({
  activeKey: DEFAULT_NAV_KEY,
  jumpNonce: 0,
  setActiveKey: (key) => set({ activeKey: key }),
  jumpTo: (key, opts) => {
    const tab = String(opts?.tab || '').trim()
    // 顺序要紧：先写地址栏（挂载时 readUrlTab 才读得到），再改 state 触发重挂载
    writeNavHash(key, tab)
    set((s) => ({ activeKey: key, jumpNonce: s.jumpNonce + 1 }))
  },
}))
