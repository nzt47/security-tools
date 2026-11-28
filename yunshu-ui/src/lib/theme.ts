/**
 * theme —— 界面主题：亮 / 暗 / 跟随系统（2026-11-28）
 * ------------------------------------------------------------------
 * 与旧 ThemeToggle 的区别：值多了 'system'，并且亮色靠 html.light 下的
 * 调色板镜像（styles/light-theme.css）整体换肤，不是逐组件判断。
 *
 * 约定：
 *  · 深色是默认（html 上没有 class）；浅色 = html.light；
 *  · 持久化键沿用既有的 yunshu-theme（'light' | 'dark' | 'system'，旧的 light/dark 直接兼容）；
 *  · 只有一个模块级 resolved 状态 + 订阅表，React 用 useSyncExternalStore 订阅，
 *    避免为"主题"再造一个 zustand store；
 *  · 'system' 用 matchMedia 订阅系统变化，失焦/切回页面时不需要额外轮询。
 */
import { useSyncExternalStore } from 'react'
import { STORAGE_KEYS } from '@/utils/storage'

export type ThemeMode = 'light' | 'dark' | 'system'
export type ResolvedTheme = 'light' | 'dark'

const MEDIA_QUERY = '(prefers-color-scheme: dark)'
const listeners = new Set<() => void>()
let mode: ThemeMode = 'dark'
let resolved: ResolvedTheme = 'dark'
let media: MediaQueryList | null = null
let mediaBound = false

/** 读取持久化的主题模式（旧值 light/dark 原样兼容；非法值回落 dark） */
export function readThemeMode(): ThemeMode {
  let raw: string | null = null
  try {
    raw = localStorage.getItem(STORAGE_KEYS.THEME)
  } catch {
    raw = null
  }
  return raw === 'light' || raw === 'dark' || raw === 'system' ? raw : 'dark'
}

/** 系统当前是否深色（无 matchMedia 的环境按深色默认，和改版前一致） */
function systemPrefersDark(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return true
  return window.matchMedia(MEDIA_QUERY).matches
}

function resolve(next: ThemeMode): ResolvedTheme {
  if (next === 'light') return 'light'
  if (next === 'dark') return 'dark'
  return systemPrefersDark() ? 'dark' : 'light'
}

function emit(): void {
  for (const listener of listeners) listener()
}

/** 把解析结果落到 <html>（不写存储、不通知订阅） */
function paint(next: ResolvedTheme): void {
  if (typeof document === 'undefined') return
  const root = document.documentElement
  root.classList.toggle('light', next === 'light')
  root.style.colorScheme = next
}

/** 绑定系统主题变化（只绑一次；仅当模式是 system 时生效） */
function bindSystemListener(): void {
  if (mediaBound || typeof window === 'undefined' || typeof window.matchMedia !== 'function') return
  mediaBound = true
  media = window.matchMedia(MEDIA_QUERY)
  if (typeof media.addEventListener !== 'function') return
  media.addEventListener('change', () => {
    if (mode !== 'system') return
    const next = resolve('system')
    if (next === resolved) return
    resolved = next
    paint(next)
    emit()
  })
}

/** 应用并持久化主题模式；返回解析后的实际主题 */
export function applyTheme(next: ThemeMode): ResolvedTheme {
  mode = next
  resolved = resolve(next)
  bindSystemListener()
  paint(resolved)
  try {
    localStorage.setItem(STORAGE_KEYS.THEME, next)
  } catch {
    /* 隐私模式：主题只在本页生效，不抛出 */
  }
  emit()
  return resolved
}

/** 启动时调用：只应用、不回写存储（避免每次刷新都写一次盘） */
export function bootTheme(): ResolvedTheme {
  mode = readThemeMode()
  resolved = resolve(mode)
  bindSystemListener()
  paint(resolved)
  return resolved
}

/** 当前生效主题（非 React 环境用） */
export function getResolvedTheme(): ResolvedTheme {
  return resolved
}

/** 当前选择（light/dark/system） */
export function getThemeMode(): ThemeMode {
  return mode
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

/** React 侧订阅：返回实际生效的 light / dark */
export function useResolvedTheme(): ResolvedTheme {
  return useSyncExternalStore(subscribe, getResolvedTheme, () => 'dark')
}
