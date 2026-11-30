/**
 * GeneralSettingsDialog —— 通用设置（2026-11-28，借鉴 DSH「通用」分区）
 * ------------------------------------------------------------------
 * 【它解决什么】云枢的全局入口此前散在各处。本弹窗只做「收拢入口」：
 *   · 内容全部镜像**既有**只读数据（快捷键表 / 版本读数）；
 *   · 不新增持久化键、不新增路由、不新增环境变量 ⇒ 不触发 registry / 路由派生纪律。
 *
 * 【2026-11-28 Owner 调整】取消「外观」分区：界面主题搬到顶栏 ThemeMenu；
 *   对话外观走对话工具条的「外观」菜单。
 *
 * 【2026-11-30 Owner 调整】取消「通用」分区：其中的
 *   对话模式 / 权限档位 / 工作细节 / 折叠时机 / 折叠保留 / 显示思考 / 显示工具
 *   **全部本来就在对话工具条上**（模式、权限、细节、💭、🔧），在设置里再来一遍是重复入口。
 *   ⇒ 本弹窗只留「快捷键 / 关于」。
 */
import { type ReactNode } from 'react'
import { Button, ModalBase, Tabs } from '@/components/ui'
import AboutSection from './AboutSection'
import { SHORTCUT_ITEMS } from './shortcuts'

export type SettingsSectionId = 'shortcuts' | 'about'

/** 分区表（顺序即导航顺序；与 Tabs 的 items 一一对应） */
export const SETTINGS_SECTIONS: { id: SettingsSectionId; label: string }[] = [
  { id: 'shortcuts', label: '快捷键' },
  { id: 'about', label: '关于' },
]

/** 一行快捷键：左动作（可选作用域），右按键（本文件内唯一形态） */
function ShortcutRow({ action, scope, keys }: { action: string; scope?: string; keys: string[] }) {
  return (
    <div className="flex items-center justify-between gap-6 py-3">
      <div className="min-w-0">
        <div className="text-ui text-foreground">{action}</div>
        {scope ? <div className="mt-0.5 text-caption text-muted-foreground">仅在{scope}</div> : null}
      </div>
      <div className="flex shrink-0 items-center gap-1">
        {keys.map((key) => (
          <kbd
            key={key}
            className="rounded-sm border border-border bg-muted px-1.5 py-0.5 font-mono text-micro text-foreground"
          >
            {key}
          </kbd>
        ))}
      </div>
    </div>
  )
}

/** 分区内容（只为把 switch 拆小；便于以后加分区时不动外壳） */
function SectionBody({ section }: { section: SettingsSectionId }): ReactNode {
  if (section === 'shortcuts') {
    return (
      <div className="divide-y divide-border">
        {SHORTCUT_ITEMS.map((item) => (
          <ShortcutRow key={item.action} action={item.action} scope={item.scope} keys={item.keys} />
        ))}
      </div>
    )
  }
  return <AboutSection />
}

export interface GeneralSettingsDialogProps {
  open: boolean
  /** 当前分区（受控：快捷键 Ctrl+/ 需要直接打开「快捷键」） */
  section: SettingsSectionId
  onSectionChange: (section: SettingsSectionId) => void
  onClose: () => void
}

export default function GeneralSettingsDialog({
  open,
  section,
  onSectionChange,
  onClose,
}: GeneralSettingsDialogProps) {
  return (
    <ModalBase
      open={open}
      onClose={onClose}
      title="通用设置"
      width="max-w-2xl"
      closeButton
      scrollable
      testId="general-settings-dialog"
      footer={(
        <Button type="button" variant="ghost" onClick={onClose}>关闭</Button>
      )}
    >
      <div className="space-y-4">
        <Tabs
          items={SETTINGS_SECTIONS.map((item) => ({ value: item.id, label: item.label }))}
          value={section}
          onChange={(value) => onSectionChange(value as SettingsSectionId)}
          aria-label="设置分区"
        />
        <SectionBody section={section} />
      </div>
    </ModalBase>
  )
}
