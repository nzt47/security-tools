import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import AppRouter from './router'
import './index.css'
import { initObservability } from './observability'
import { bootTheme } from './lib/theme'
import { installFetchAuthGate } from './lib/fetchAuthGate'
import ApiTokenGate from './components/ApiTokenGate'

// ─── 全局 401 API 令牌门禁（Owner 2026-12-16 B）───
// 任意页面同一源请求 401 且明确是「缺少/无效 API 令牌」→ 弹全局令牌输入；保存后自动重试原请求。
installFetchAuthGate()

// ─── 可观测性初始化（Sentry/GlitchTip 错误上报 + rrweb 行为回放）───
// 失败安全：DSN（VITE_SENTRY_DSN）未配置时 initSentry 返回 false 自动禁用，
// 任何初始化异常均被吞掉不阻塞渲染；配置 DSN 后下次构建即自动生效。
// 必须在 createRoot 之前调用，确保 React ErrorBoundary 可捕获根组件错误。
initObservability();

// ─── 主题引导（2026-11-28）：html.light = 浅色；持久化在 yunshu-theme ───
// 与 index.html 的 pre-paint 脚本同源：那边先按 localStorage 贴上 class 防闪白，
// 这边把 system 模式与 matchMedia 订阅接上。
bootTheme();

/**
 * 入口（统一路由收敛：摘除第二套管理后台外壳后）：
 * 单一 HashRouter（AppRouter）管理全部前端入口：
 * - `/`            → 重定向统一工作台
 * - `/workbench`   → 云枢 Mosaic 工作台（唯一主入口；系统管理/数据导出等
 *                    收敛到「系统管理」栏目，见 workbench/hubNav.tsx）
 * - `/prompt-lab`  → 提示词影响因素实验室
 * - `/login`       → 登录页（管理页面 401 拦截器 / AdminGuard 跳转而来）
 * - `/profile`     → 登录流程测试页
 * - `/403`         → 无权限页
 * - `/detached/:panelId` → Electron 独立窗口视图
 * - 旧管理后台路径（/dashboard、/system/*、/export…）经兜底重定向回 /workbench
 *
 * 守卫策略：旧 RequireAuth/MainLayout 管理后台外壳已移除；
 * 工作台内管理页面经 axios 401 拦截器（跳 #/login）与 AdminGuard 维持登录态约束。
 */
import { installMockElectron } from './electron/mockElectron'

// ─── Electron API Mock（缺陷 ③：installMockElectron 此前无调用方，文档所称
// "main.tsx 自动注入"未接线）───────────────────────────────
// 仅开发环境生效：$env:VITE_MOCK_ELECTRON="1"; npm run dev
// → 注入 window.electronAPI（mock），工作台面板工具条出现"独立窗口"按钮，
// 可在同源双标签页联调"面板分离 → #/detached/<panelId> → 跨窗口会话同步"。
// 生产构建 import.meta.env.DEV 静态替换为 false，整段（含 import）被摇树移除。
if (import.meta.env.DEV && import.meta.env.VITE_MOCK_ELECTRON === '1') {
  installMockElectron()
}

// 构建标记外露：控制台与自动化探针可读（展示见 WorkbenchApp 顶栏 build 徽标）
if (typeof __YUNSHU_BUILD__ === 'string') {
  window.__YUNSHU_BUILD__ = __YUNSHU_BUILD__
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    {/* 放在 AppRouter 之前：先挂好 401 提示的订阅，避免首个页面请求的 401 落在订阅之前 */}
    <ApiTokenGate />
    <AppRouter />
  </StrictMode>,
)
