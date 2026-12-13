/**
 * BusySendMenu —— 「繁忙时的发送行为」下拉（2026-12-13，对齐 DSH 的 settings.enter）
 * -----------------------------------------------------------------------------
 * 智能体正在跑的时候，Enter 与发送按钮按这里的模式走；**⌘/Ctrl+Enter 走另一个模式**。
 *   ⏳ 排队发送（默认）= 不打断本轮，进停靠栏，本轮结束后按顺序自动发出；
 *   ⚡ 插话发送      = 立刻中止本轮并发送（已生成内容保留，但不完整）。
 * 选项与说明的唯一来源是 useChatPrefsStore 的 BUSY_SEND_MODES（与 MessageInput 共用）。
 */
import { ChevronDown } from 'lucide-react'
import { Button, MenuPanel, RowButton, useMenu } from '@/components/ui'
import { BUSY_SEND_MODES, useChatPrefsStore, type BusySendMode } from '../../../stores/useChatPrefsStore'

export function BusySendMenu() {
  const busySend = useChatPrefsStore((s) => s.busySend)
  const setBusySend = useChatPrefsStore((s) => s.setBusySend)
  const menu = useMenu<HTMLButtonElement>()
  const current = BUSY_SEND_MODES[busySend]

  return (
    <div className="relative">
      <Button
        ref={menu.anchorRef}
        size="xs"
        variant="default"
        active={menu.open}
        onClick={menu.toggle}
        aria-expanded={menu.open}
        aria-haspopup="menu"
        data-testid="busy-send-menu"
        hint={`繁忙时按 Enter 的行为：当前「${current.label}」—— ${current.hint}`}
        className={busySend === 'steer' ? 'border-amber-600/60 text-amber-300' : undefined}
      >
        <span>{current.icon}</span>
        <span>繁忙时：{current.label}</span>
        <ChevronDown size={10} className={menu.open ? 'rotate-180 transition-transform' : 'transition-transform'} />
      </Button>

      {menu.open && (
        <MenuPanel anchorRef={menu.anchorRef} onClose={menu.close} width={340} label="繁忙时的发送行为">
          <div className="mb-1.5 px-1 text-micro uppercase tracking-wider text-slate-500">
            繁忙时的发送行为
          </div>
          <div className="mb-2 px-1 text-caption leading-relaxed text-slate-500">
            智能体正在跑的时候：Enter / 发送按钮用这里的模式，⌘/Ctrl+Enter 用另一个。
          </div>
          {(Object.keys(BUSY_SEND_MODES) as BusySendMode[]).map((m) => {
            const item = BUSY_SEND_MODES[m]
            const active = m === busySend
            return (
              <RowButton
                key={m}
                data-testid={`busy-send-${m}`}
                role="menuitemradio"
                aria-checked={active}
                selected={active}
                onClick={() => {
                  setBusySend(m)
                  menu.close()
                }}
                className="mb-1 rounded-lg border border-slate-800 px-2 py-1.5"
              >
                <span className="flex items-center gap-1.5">
                  <span>{item.icon}</span>
                  <b className="font-medium text-slate-200">{item.label}</b>
                  {active && <span className="ml-auto text-micro text-cyan-300">✓ 当前</span>}
                </span>
                <span className="mt-0.5 block text-caption leading-relaxed text-slate-500">{item.hint}</span>
              </RowButton>
            )
          })}
        </MenuPanel>
      )}
    </div>
  )
}
