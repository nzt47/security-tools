/**
 * QueueDock —— 繁忙时排队消息的停靠栏（2026-12-13，对齐 DSH 的 QueueDock）
 * ----------------------------------------------------------------------
 * 默认行为是「排队发送」：智能体正在跑的时候按 Enter，消息进这里，**本轮结束后按顺序自动发出**。
 * 每一行三个动作（与 DSH 的 queue.edit / queue.remove / queue.steer 同构）：
 *   **编辑**（就地改文本，Enter 保存 / Esc 取消，不改变顺序、不立刻发出）
 *   **删除**（不发）
 *   **插话发送**（中止本轮，把这条立刻送进去）
 *
 * 三条口径：
 *  1. 排队 ≠ 已发送：这里列的是**还没轮到**的消息，所以标题必须写清"本轮结束后自动发出"；
 *  2. 插话是破坏性动作（会中止本轮，已生成内容保留但不完整）⇒ 按钮用醒目色 + 提示写清后果；
 *  3. 用户点了「停止生成」后队列**不会**自己继续（store 的 stopRequested），
 *     此时标题改说「已停止」，插话按钮变成"现在就发这一条"的唯一出口。
 *
 * 【为什么编辑不放在菜单里】DSH 的做法是行内直接改（`queue.edit` / `queue.save` / `queue.cancelEdit`）：
 *   排队消息常常是"补一句说明"，为改一个字去开菜单等于三步换一步。行内编辑失败也不会丢原文本
 *   （取消即还原，见 `editingId` 与 `draft` 分开存）。
 */
import { useEffect, useState } from 'react';
import { Button, Textarea } from '@/components/ui';
import { useLayoutStore } from '../../../stores/useLayoutStore';

export function QueueDock() {
  const queued = useLayoutStore((s) => s.queued);
  const streaming = useLayoutStore((s) => s.streaming);
  const steerQueued = useLayoutStore((s) => s.steerQueued);
  const steerAllQueued = useLayoutStore((s) => s.steerAllQueued);
  const removeQueued = useLayoutStore((s) => s.removeQueued);
  const editQueued = useLayoutStore((s) => s.editQueued);
  // 正在编辑的行 + 草稿：草稿与队列分开存 ⇒ 取消就是丢弃草稿，原文本一个字都不动。
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draft, setDraft] = useState('');

  // 编辑中的那条被发走/删掉（或换会话清空队列）⇒ 退出编辑态，别让草稿悬空
  useEffect(() => {
    if (editingId && !queued.some((q) => q.id === editingId)) {
      setEditingId(null);
      setDraft('');
    }
  }, [queued, editingId]);

  if (queued.length === 0) return null;

  const startEdit = (id: string, text: string) => {
    setEditingId(id);
    setDraft(text);
  };
  const cancelEdit = () => {
    setEditingId(null);
    setDraft('');
  };
  const commitEdit = () => {
    if (editingId) editQueued(editingId, draft);
    cancelEdit();
  };

  return (
    <div className="wb-queue-dock" data-testid="queue-dock">
      <div className="wb-queue-dock-head">
        <span className="min-w-0 flex-1 truncate text-micro text-slate-400">
          {queued.length} 条排队消息 · {streaming ? '本轮结束后按顺序自动发出' : '已停止：点「发送」现在发这一条'}
        </span>
        {queued.length > 1 ? (
          <Button
            type="button"
            size="xs"
            variant="default"
            onClick={() => steerAllQueued()}
            hint="中止本轮，并把队列里的消息按顺序依次发送（顺序不变）"
          >
            全部插话
          </Button>
        ) : null}
      </div>
      {queued.map((q, idx) => {
        const editing = editingId === q.id;
        return (
          <div className="wb-queue-row" key={q.id} data-testid="queue-row">
            <span className="shrink-0 font-mono text-micro text-slate-500">{idx + 1}</span>
            {editing ? (
              <Textarea
                size="sm"
                className="min-w-0 flex-1"
                rows={2}
                value={draft}
                autoFocus
                aria-label="编辑排队消息"
                data-testid="queue-edit-input"
                onChange={(e) => setDraft(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault();
                    commitEdit();
                  } else if (e.key === 'Escape') {
                    e.preventDefault();
                    cancelEdit();
                  }
                }}
              />
            ) : (
              <span className="min-w-0 flex-1 truncate text-caption text-slate-300" title={q.text}>
                {q.text.replace(/\s+/g, ' ')}
              </span>
            )}
            {editing ? (
              <>
                <Button
                  type="button"
                  size="xs"
                  variant="primary"
                  onClick={commitEdit}
                  hint="保存这条排队消息（不会立刻发出，仍按原顺序等本轮结束；Enter 同效）"
                  className="shrink-0"
                  data-testid="queue-edit-save"
                >
                  保存
                </Button>
                <Button
                  type="button"
                  size="xs"
                  variant="plain"
                  onClick={cancelEdit}
                  hint="放弃这次编辑，原文本一个字都不改（Esc 同效）"
                  className="shrink-0"
                  data-testid="queue-edit-cancel"
                >
                  取消
                </Button>
              </>
            ) : (
              <>
                <Button
                  type="button"
                  size="xs"
                  variant="plain"
                  onClick={() => startEdit(q.id, q.text)}
                  hint="就地编辑这条排队消息（Enter 保存、Esc 取消；不改变顺序，也不会立刻发出）"
                  className="shrink-0"
                  data-testid="queue-edit"
                >
                  编辑
                </Button>
                <Button
                  type="button"
                  size="xs"
                  variant="plain"
                  onClick={() => removeQueued(q.id)}
                  hint="从队列里删除这条（不会发出）"
                  className="shrink-0"
                >
                  删除
                </Button>
                <Button
                  type="button"
                  size="xs"
                  variant={streaming ? 'danger' : 'primary'}
                  onClick={() => steerQueued(q.id)}
                  hint={
                    streaming
                      ? '中止本轮并立刻发送这条（已生成的内容会保留但不完整）'
                      : '现在发送这条（当前没有在生成）'
                  }
                  className="shrink-0"
                >
                  {streaming ? '插话发送' : '发送'}
                </Button>
              </>
            )}
          </div>
        );
      })}
    </div>
  );
}
