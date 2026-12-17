/**
 * WorkDetailMenu —— 对话工具条上的「细节」菜单（2026-11-30）
 * ------------------------------------------------------------------
 * 【为什么搬到这里】「工作细节（四档）/ 折叠时机 / 折叠保留」原先只在
 * 顶栏 → 通用设置 → 通用 里；而它们与「💭 思考 / 🔧 工具」是**同一件事的两半**
 * （总闸管"要不要渲染"，档位管"怎么收"），分在两处会让人来回找。
 * Owner 2026-11-30：通用设置里的「通用」并进对话框工具条 ⇒ 本菜单承载这三项，
 * 「通用设置」只留「快捷键 / 关于」。
 *
 * 口径：
 *  · 选项与说明的**唯一来源**仍是 useChatPrefsStore 的三张表（本文件不复制文案）；
 *  · 只改 store（LocalStorage 持久化），不新增持久化键 / 路由 / env；
 *  · 「💭 思考 / 🔧 工具」总闸不在这里——它就在工具条左边，避免同一开关两处出现。
 */
import { ChevronDown } from 'lucide-react'
import { Button, MenuPanel, RowButton, useMenu } from '@/components/ui'
import {
  COLLAPSE_TIMINGS,
  FOLDED_REPLIES,
  TRANSCRIPT_VIEW_MODES,
  useChatPrefsStore,
  type CollapseTiming,
  type FoldedReplies,
  type TranscriptViewMode,
} from '../../../stores/useChatPrefsStore'

/** 一组单选（标题 + 若干行）；三组同形，故只写一次 */
function Group<T extends string>({
  title,
  table,
  value,
  onPick,
}: {
  title: string
  table: Record<T, { label: string; hint: string }>
  value: T
  onPick: (next: T) => void
}) {
  return (
    <div className="mb-2">
      <div className="mb-1 px-1 text-micro uppercase tracking-wider text-slate-500">{title}</div>
      {(Object.keys(table) as T[]).map((key) => {
        const item = table[key]
        const active = key === value
        return (
          <RowButton
            key={key}
            role="menuitemradio"
            aria-checked={active}
            selected={active}
            onClick={() => onPick(key)}
            className="mb-1 rounded-lg border border-slate-800 px-2 py-1"
          >
            <span className="flex items-center gap-1.5">
              <b className="font-medium text-slate-200">{item.label}</b>
              {active && <span className="ml-auto text-micro text-cyan-300">✓ 当前</span>}
            </span>
            <span className="mt-0.5 block text-caption leading-relaxed text-slate-500">{item.hint}</span>
          </RowButton>
        )
      })}
    </div>
  )
}

export function WorkDetailMenu() {
  const transcriptView = useChatPrefsStore((s) => s.transcriptView)
  const setTranscriptView = useChatPrefsStore((s) => s.setTranscriptView)
  const collapseTiming = useChatPrefsStore((s) => s.collapseTiming)
  const setCollapseTiming = useChatPrefsStore((s) => s.setCollapseTiming)
  const foldedReplies = useChatPrefsStore((s) => s.foldedReplies)
  const setFoldedReplies = useChatPrefsStore((s) => s.setFoldedReplies)
  const menu = useMenu<HTMLButtonElement>()

  const current = TRANSCRIPT_VIEW_MODES[transcriptView]

  return (
    <div className="relative">
      <Button
        ref={menu.anchorRef}
        size="toolbar"
        variant="default"
        active={menu.open}
        onClick={menu.toggle}
        aria-expanded={menu.open}
        aria-haspopup="menu"
        title={`工作细节：${current.label} —— ${current.hint}（折叠时机 / 折叠保留也在这里）`}
        data-testid="work-detail-toggle"
      >
        <span>🗂 细节：{current.label}</span>
        <ChevronDown size={11} className={menu.open ? 'rotate-180 transition-transform' : 'transition-transform'} />
      </Button>

      {menu.open && (
        <MenuPanel anchorRef={menu.anchorRef} onClose={menu.close} width={360} label="工作细节">
          <div className="max-h-[70vh] overflow-y-auto pr-0.5">
            <Group<TranscriptViewMode>
              title="工作细节（四档密度）"
              table={TRANSCRIPT_VIEW_MODES}
              value={transcriptView}
              onPick={setTranscriptView}
            />
            <Group<CollapseTiming>
              title="折叠时机"
              table={COLLAPSE_TIMINGS}
              value={collapseTiming}
              onPick={setCollapseTiming}
            />
            <Group<FoldedReplies>
              title="折叠保留"
              table={FOLDED_REPLIES}
              value={foldedReplies}
              onPick={setFoldedReplies}
            />
          </div>
          <div className="mt-1 px-1 text-micro leading-relaxed text-slate-600">
            「💭 思考 / 🔧 工具」是总闸：关掉整块不渲染；这里的档位只管“怎么收”，两者正交。
          </div>
        </MenuPanel>
      )}
    </div>
  )
}
