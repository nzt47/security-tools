/**
 * 消息输入框：Enter 发送 / Shift+Enter 换行 / 自动增高
 *
 * 【E3-3 · 2026-11-27】新增引用条：点某条消息的「引用」后，这里显示一行摘要；
 * 发送时由 ChatPanel 把原文拼成 Markdown 引用块前缀（本组件不碰消息内容）。
 *
 * 【2026-12-13 · 繁忙时的发送行为（对齐 DSH settings.enter）】智能体正在跑的时候，
 * 输入框**不再禁用**，而是按设置分两种模式：
 *   · Enter / 发送按钮 = 「繁忙时」模式（默认排队发送：不打断本轮，本轮结束后按顺序发出）；
 *   · ⌘/Ctrl+Enter = 另一个模式（默认设置下就是插话发送：立刻中止本轮）。
 * 为什么把安全的那一个当默认：繁忙时最常做的是"补一句说明"，而"打断"不可逆
 * （丢掉半截回答）—— 破坏性动作必须由人主动按，不能是顺手一回车。
 */
import { useEffect, useRef, useState } from 'react';
import { CornerDownLeft, ListOrdered, X, Zap } from 'lucide-react';
import { Button, Textarea } from '@/components/ui';
import { BUSY_SEND_MODES, type BusySendMode } from '../../../stores/useChatPrefsStore';
import { FileMentionMenu, applyMention, extractMentionQuery } from './FileMentionMenu';
import { SessionMentionMenu, applySessionMention, extractSessionQuery } from './SessionMentionMenu';

/** primary = 当前「繁忙时」模式；alternate = 另一个模式（⌘/Ctrl+Enter）。空闲时两者等价。 */
export type SendKind = 'primary' | 'alternate';

interface Props {
  value: string;
  onChange: (v: string) => void;
  onSend: (kind?: SendKind) => void;
  /** 智能体正在跑：输入框仍可用，Enter 走「繁忙时」模式 */
  busy?: boolean;
  /** 繁忙时 Enter / 发送按钮的模式（来自偏好设置；缺省排队） */
  busyMode?: BusySendMode;
  disabled?: boolean;
  /** 待引用的消息原文（空 = 无引用） */
  quoted?: string;
  onClearQuote?: () => void;
}

export function MessageInput({
  value, onChange, onSend, busy, busyMode = 'queue', disabled, quoted, onClearQuote,
}: Props) {
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  // 【E3-3】@ 文件引用：只认「末尾正在输入的 @片段」；关掉后同一片段不再弹（改字再弹）
  const mentionQuery = extractMentionQuery(value);
  const [mentionClosedFor, setMentionClosedFor] = useState<string | null>(null);
  const showMention = mentionQuery !== null && mentionQuery.trim().length >= 2
    && mentionClosedFor !== mentionQuery;
  // 【E3-3】# 会话引用：与 @ 文件引用并存，但同一时刻只弹一个（末尾只能是其中之一）
  const sessionQuery = extractSessionQuery(value);
  const [sessionClosedFor, setSessionClosedFor] = useState<string | null>(null);
  const showSessionMention = sessionQuery !== null && sessionQuery.trim().length >= 1
    && sessionClosedFor !== sessionQuery;

  const current = BUSY_SEND_MODES[busyMode];
  const alternate = BUSY_SEND_MODES[busyMode === 'queue' ? 'steer' : 'queue'];
  const showBusySend = Boolean(busy) && Boolean(value.trim());

  // 输入后自动增高（封顶约 15 行 ≈ 320px；超高才出现细滚动条）
  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 320)}px`;
  }, [value]);

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      if (disabled || !value.trim()) return;
      // ⌘/Ctrl+Enter = 另一个模式（与 Enter 相反）；空闲时两种模式都只是"发送"
      onSend(e.metaKey || e.ctrlKey ? 'alternate' : 'primary');
    }
  };

  return (
    <div className="wb-input-col">
      {/* 引用条放在 .wb-input-wrap **外面**：那一层是 flex row（textarea + 发送键），
          塞进去会变成第三个行内元素，把输入框挤窄。 */}
      {quoted ? (
        <div className="wb-quote-bar">
          <span className="min-w-0 flex-1 truncate text-caption text-slate-400">
            引用：{quoted.replace(/\s+/g, ' ').slice(0, 80)}
          </span>
          <Button
            type="button"
            variant="plain"
            size="bare"
            aria-label="取消引用"
            hint="取消引用"
            onClick={onClearQuote}
          >
            <X size={12} />
          </Button>
        </div>
      ) : null}
      {showSessionMention && sessionQuery !== null ? (
        <SessionMentionMenu
          query={sessionQuery}
          onPick={(hit) => {
            onChange(applySessionMention(value, hit.title, hit.id));
            setSessionClosedFor(null);
            textareaRef.current?.focus();
          }}
          onClose={() => setSessionClosedFor(sessionQuery)}
        />
      ) : null}
      {showMention && mentionQuery !== null ? (
        <FileMentionMenu
          query={mentionQuery}
          onPick={(path) => {
            onChange(applyMention(value, path));
            setMentionClosedFor(null);
            textareaRef.current?.focus();
          }}
          onClose={() => setMentionClosedFor(mentionQuery)}
        />
      ) : null}
      {/* ①就地说明：繁忙时把两种键位写出来，不让人靠猜（气泡在输入区会被挡住，见封装规范 §3·贰 硬规则 3） */}
      {busy ? (
        <div className="wb-busy-send-hint" data-testid="busy-send-hint">
          Enter：{current.label} · ⌘/Ctrl+Enter：{alternate.label}
        </div>
      ) : null}
      <div className="wb-input-wrap">
        {/* 【2026-11-19】外观/自动长高仍由 .wb-input + 本组件的 useEffect 决定；原语只提供 ref 转发与一致性 */}
        <Textarea
          variant="bare"
          className="wb-input"
          ref={textareaRef}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={handleKeyDown}
          disabled={disabled}
          rows={1}
          placeholder={
            busy
              ? `输入消息：Enter ${current.label}，⌘/Ctrl+Enter ${alternate.label}…`
              : '输入消息，Enter 发送，Shift+Enter 换行…'
          }
        />
        {showBusySend ? (
          <Button
            type="button"
            variant={busyMode === 'steer' ? 'danger' : 'default'}
            size="sm"
            onClick={() => onSend('primary')}
            disabled={disabled}
            hint={`${current.label}：${current.hint}`}
            className="mb-1.5 shrink-0 self-end"
            data-testid="busy-send-button"
          >
            {busyMode === 'steer' ? <Zap size={13} /> : <ListOrdered size={13} />}
            {current.label}
          </Button>
        ) : (
          <Button
            type="button"
            variant="primary"
            size="icon"
            onClick={() => onSend('primary')}
            disabled={disabled || !value.trim()}
            aria-label="发送"
            hint="发送消息"
            className="mb-1.5 shrink-0 self-end"
          >
            <CornerDownLeft size={15} />
          </Button>
        )}
      </div>
    </div>
  );
}
