/**
 * SessionMoreMenu —— 会话页头的「更多」菜单（2026-11-30）
 * ------------------------------------------------------------------
 * 【为什么收】页头原来并排 9 个按钮（母体 / 子代理 / 后台任务 / 自检 / 工作空间 /
 * 技能要求 / 历史问话 / 交接文档 / 分享），其中「工作空间」「技能要求」是低频入口，
 * 却和「分享」抢同一行。Owner 2026-11-30：把用不着的收进「更多」，要用时随时能取出来。
 *
 * 口径：
 *  · 只挪入口，不改行为——三项仍调原来的回调（打开抽屉 / 打开技能草稿 / 开关交接面板）；
 *  · 「工作空间」在无会话时禁用（与原先 sessionId && … 的判据一致）；
 *  · 低频项保留完整 title 说明，挪进菜单不丢可发现性。
 */
import { ChevronDown, FileText, FolderOpen, Lightbulb } from 'lucide-react'
import { Button, MenuPanel, RowButton, useMenu } from '@/components/ui'

export interface SessionMoreMenuProps {
  /** 当前会话（空串/未选中时「工作空间」禁用） */
  sessionId: string
  onOpenWorkspace: () => void
  onOpenSkillGen: () => void
  onToggleHandoff: () => void
  /** 交接文档面板当前是否展开（菜单里如实显示 开/关） */
  handoffOpen: boolean
}

export function SessionMoreMenu({
  sessionId,
  onOpenWorkspace,
  onOpenSkillGen,
  onToggleHandoff,
  handoffOpen,
}: SessionMoreMenuProps) {
  const menu = useMenu<HTMLButtonElement>()

  return (
    <div className="relative">
      <Button
        ref={menu.anchorRef}
        type="button"
        size="toolbar"
        variant="default"
        active={menu.open}
        onClick={menu.toggle}
        aria-haspopup="menu"
        aria-expanded={menu.open}
        hint="更多：工作空间 / 技能要求 / 交接文档（低频入口，收在这里）"
        data-testid="session-more-toggle"
      >
        <ChevronDown size={11} />
        更多
      </Button>

      {menu.open && (
        <MenuPanel anchorRef={menu.anchorRef} onClose={menu.close} align="right" width={240} label="更多">
          <RowButton
            role="menuitem"
            disabled={!sessionId}
            title="任务工作空间：查看/打开当前会话的工作目录"
            onClick={() => {
              menu.close()
              onOpenWorkspace()
            }}
            className="mb-1 rounded-lg border border-slate-800 px-2 py-1.5"
            data-testid="session-more-workspace"
          >
            <span className="flex items-center gap-1.5">
              <FolderOpen size={12} />
              <b className="font-medium text-slate-200">工作空间</b>
            </span>
          </RowButton>

          <RowButton
            role="menuitem"
            title="把对话中出现的可用能力要求直接生成技能草稿（自动评审-评估；预填最近一条用户消息）"
            onClick={() => {
              menu.close()
              onOpenSkillGen()
            }}
            className="mb-1 rounded-lg border border-slate-800 px-2 py-1.5"
            data-testid="session-more-skillgen"
          >
            <span className="flex items-center gap-1.5">
              <Lightbulb size={12} />
              <b className="font-medium text-slate-200">技能要求</b>
            </span>
          </RowButton>

          <RowButton
            role="menuitem"
            title="手动交接：用 LLM 把当前会话压缩成交接摘要（Markdown，含脱敏；可写交接意图、预览/复制、落盘临时目录、手动开新会话）。自动换会话是另一条路径（L3 结构化交接 → 自动切换），见下方上下文面板"
            onClick={() => {
              menu.close()
              onToggleHandoff()
            }}
            className="rounded-lg border border-slate-800 px-2 py-1.5"
            data-testid="session-more-handoff"
          >
            <span className="flex items-center gap-1.5">
              <FileText size={12} />
              <b className="font-medium text-slate-200">交接文档</b>
              <span className="ml-auto text-micro text-slate-500">{handoffOpen ? '关' : '开'}</span>
            </span>
          </RowButton>
        </MenuPanel>
      )}
    </div>
  )
}
