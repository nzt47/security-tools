/**
 * 右坞（code 面板）的跨组件状态（2026-12-15）
 * ------------------------------------------------------------------
 * 右坞的 Tab 仍是 DockPanel 的本地状态；这里只放「外部要求右坞打开某篇文档」：
 * ContextManagerBar 等面板点文档链接 → openDoc(path) → DockPanel 切到「文档」并加载该路径。
 * 首次挂载时 requestId=0、path=null（不改变右坞默认落在终端的行为）。
 */
import { create } from 'zustand'

interface DockDocState {
  /** 外部请求在右坞打开的文档（仓库相对路径）；null = 无请求 */
  docPath: string | null
  /** 每次新的打开请求递增；DockPanel 用它区分「再次打开同一篇」 */
  docRequestId: number
  openDoc: (path: string) => void
  clearDoc: () => void
}

export const useDockStore = create<DockDocState>((set) => ({
  docPath: null,
  docRequestId: 0,
  openDoc: (path) => set((s) => ({
    docPath: String(path || '').trim() || null,
    docRequestId: s.docRequestId + 1,
  })),
  clearDoc: () => set({ docPath: null }),
}))
