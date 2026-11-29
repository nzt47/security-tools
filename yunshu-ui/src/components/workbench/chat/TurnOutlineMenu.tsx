/**
 * TurnOutlineMenu —— 对话工具条上的「轮次」大纲（2026-11-29）
 * ------------------------------------------------------------------
 * 为什么要有：长会话里要回到"第 3 轮那句提问"只能靠滚。这里把**已加载的**消息按
 * "user 开一轮"切成大纲（轮号 / 用户首句 / 工具数），点一行就复用既有的
 * `setHighlightMsg` 定位 + 闪烁（同引用块回跳），不另造滚动逻辑。
 *
 * 口径：
 *  · 只列**当前已加载**的消息（历史默认最近 50 条）—— 没加载的轮次列出来也跳不过去，
 *    宁可不显示，也不给一个点了没反应的按钮；
 *  · 工具数按助手消息 steps 里 title 以「工具调用：」开头的步骤计（与 ChatPanel 的
 *    「🔧 工具」计数同一判据，避免两个数打架）；
 *  · 这是**客户端投影**：跨整个日志的权威大纲仍是 `GET /api/sessions/<id>/outline`
 *    （交接草稿 handoff_export.py 用的就是服务端那份）。
 */
import { useMemo } from 'react'
import { ListTree } from 'lucide-react'
import { Badge, Button, MenuPanel, useMenu } from '@/components/ui'
import { useLayoutStore } from '../../../stores/useLayoutStore'
import { isToolStep } from './MessageItem'

/** 大纲里最多列多少轮（再长就只列最近的，避免弹层无限高） */
const MAX_ROWS = 30
/** 单行用户首句预览长度 */
const PREVIEW_CHARS = 28

interface RoundRow {
  id: string
  index: number
  preview: string
  tools: number
}

/** 纯函数：把消息切成轮次大纲（供用例直接测） */
export function buildTurnOutline(
  messages: Array<{ id?: string; role?: string; content?: string; steps?: Array<{ title?: string }> }>,
  maxRows: number = MAX_ROWS,
): RoundRow[] {
  const rows: RoundRow[] = []
  let current: RoundRow | null = null
  for (const m of messages) {
    if (m.role === 'user') {
      current = {
        id: String(m.id ?? ''),
        index: rows.length + 1,
        preview: String(m.content ?? '').replace(/\s+/g, ' ').trim().slice(0, PREVIEW_CHARS),
        tools: 0,
      }
      rows.push(current)
      continue
    }
    if (!current) continue
    for (const step of m.steps ?? []) {
      if (isToolStep({ title: String(step?.title ?? '') } as never)) current.tools += 1
    }
  }
  return rows.slice(-maxRows)
}

export function TurnOutlineMenu() {
  const menu = useMenu<HTMLButtonElement>()
  const messages = useLayoutStore((s) => s.messages)
  const rounds = useMemo(() => buildTurnOutline(messages), [messages])

  return (
    <div className="relative">
      <Button
        ref={menu.anchorRef}
        type="button"
        size="xs"
        variant="default"
        aria-haspopup="menu"
        aria-expanded={menu.open}
        disabled={rounds.length === 0}
        title={
          rounds.length > 0
            ? `轮次大纲：本会话已加载 ${rounds.length} 轮，点一行跳到那轮的提问`
            : '轮次大纲（当前会话还没有提问）'
        }
        onClick={menu.toggle}
        data-testid="turn-outline-toggle"
      >
        <ListTree size={11} />
        轮次
        {rounds.length > 0 && <Badge tone="neutral" size="sm" data-testid="turn-outline-count">{rounds.length}</Badge>}
      </Button>
      {menu.open && rounds.length > 0 && (
        <MenuPanel anchorRef={menu.anchorRef} onClose={menu.close} align="left" width={300} label="轮次大纲">
          <div className="max-h-72 overflow-y-auto" data-testid="turn-outline-list">
            {rounds.map((row) => (
              <Button
                key={row.id}
                type="button"
                role="menuitem"
                variant="plain"
                size="bare"
                className="flex w-full items-start justify-start gap-2 rounded-control px-2 py-1.5 text-left text-ui text-foreground hover:bg-muted"
                onClick={() => {
                  if (row.id) useLayoutStore.getState().setHighlightMsg(row.id)
                  menu.close()
                }}
                title={row.preview}
                data-testid={`turn-outline-row-${row.index}`}
              >
                <span className="shrink-0 font-mono text-micro text-slate-500">#{row.index}</span>
                <span className="min-w-0 flex-1 truncate">{row.preview || '（空提问）'}</span>
                {row.tools > 0 && (
                  <span className="shrink-0 text-micro text-slate-500">🔧 {row.tools}</span>
                )}
              </Button>
            ))}
          </div>
        </MenuPanel>
      )}
    </div>
  )
}
