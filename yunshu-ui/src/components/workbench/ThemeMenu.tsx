/**
 * ThemeMenu —— 顶栏「界面主题」切换（2026-11-28）
 * ------------------------------------------------------------------
 * 从「通用设置 → 外观」搬到顶栏（Owner 决定取消外观分区）：
 *   · 图标随当前模式变（亮=太阳 / 暗=月亮 / 跟随系统=按解析结果显示太阳或月亮）；
 *   · 点开是三选一菜单（亮 / 暗 / 跟随系统），选中即生效并持久化；
 *   · 行为（外点关闭 / Esc 捕获阶段 / portal 定位）交给 ui/Menu，不手写。
 */
import { useState } from 'react'
import { Check, Monitor, Moon, Sun } from 'lucide-react'
import { Button, MenuPanel, useMenu } from '@/components/ui'
import { applyTheme, readThemeMode, useResolvedTheme, type ThemeMode } from '@/lib/theme'

const MODES: { id: ThemeMode; label: string; icon: typeof Sun }[] = [
  { id: 'light', label: '亮色', icon: Sun },
  { id: 'dark', label: '暗色', icon: Moon },
  { id: 'system', label: '跟随系统', icon: Monitor },
]

export default function ThemeMenu() {
  const menu = useMenu<HTMLButtonElement>()
  const [mode, setMode] = useState<ThemeMode>(() => readThemeMode())
  const resolved = useResolvedTheme()
  const current = MODES.find((item) => item.id === mode) ?? MODES[1]
  // 跟随系统时按**解析结果**显示太阳/月亮：只显示显示器的话看不出此刻到底是浅还是深
  // （2026-11-29 Owner 观察项）。菜单里「跟随系统」那一项仍用显示器图标，否则看不出选的是系统档。
  const CurrentIcon = mode === 'system' ? (resolved === 'light' ? Sun : Moon) : current.icon

  const choose = (next: ThemeMode) => {
    setMode(next)
    applyTheme(next)
    menu.close()
  }

  return (
    <div className="relative">
      <Button
        ref={menu.anchorRef}
        type="button"
        variant="ghost"
        size="icon-toolbar"
        aria-label={`界面主题：${current.label}（点击切换）`}
        aria-haspopup="menu"
        aria-expanded={menu.open}
        hint= {
          mode === 'system'
            ? `界面主题：跟随系统（当前${resolved === 'light' ? '浅色' : '深色'}）`
            : `界面主题：${current.label}`
        }
        onClick={menu.toggle}
      >
        <CurrentIcon size={11} />
      </Button>
      {menu.open && (
        <MenuPanel anchorRef={menu.anchorRef} onClose={menu.close} align="right" width={176} label="界面主题">
          <div className="flex flex-col gap-0.5">
            {MODES.map((item) => {
              const Icon = item.icon
              const active = item.id === mode
              return (
                <Button
                  key={item.id}
                  type="button"
                  variant="plain"
                  size="bare"
                  role="menuitem"
                  aria-pressed={active}
                  data-active={active || undefined}
                  className="w-full justify-start gap-2 rounded-control px-2 py-1.5 text-ui text-foreground hover:bg-muted data-[active]:text-primary"
                  onClick={() => choose(item.id)}
                  hint={'把界面主题切换为「' + item.label + '」；只影响本机显示'}
                >
                  <Icon size={13} />
                  <span className="flex-1 text-left">{item.label}</span>
                  {active && <Check size={13} />}
                </Button>
              )
            })}
          </div>
        </MenuPanel>
      )}
    </div>
  )
}
