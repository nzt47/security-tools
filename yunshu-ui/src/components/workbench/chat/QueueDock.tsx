/**
 * QueueDock —— 繁忙时排队消息的停靠栏（2026-12-13，对齐 DSH 的 QueueDock）
 * ----------------------------------------------------------------------
 * 默认行为是「排队发送」：智能体正在跑的时候按 Enter，消息进这里，**本轮结束后按顺序自动发出**。
 * 每一行都可以「插话发送」（中止本轮，把这条立刻送进去）或「删除」（不发）。
 *
 * 三条口径：
 *  1. 排队 ≠ 已发送：这里列的是**还没轮到**的消息，所以标题必须写清"本轮结束后自动发出"；
 *  2. 插话是破坏性动作（会中止本轮，已生成内容保留但不完整）⇒ 按钮用醒目色 + 提示写清后果；
 *  3. 用户点了「停止生成」后队列**不会**自己继续（store 的 stopRequested），
 *     此时标题改说「已停止」，插话按钮变成"现在就发这一条"的唯一出口。
 */
import { Button } from '@/components/ui';
import { useLayoutStore } from '../../../stores/useLayoutStore';

export function QueueDock() {
  const queued = useLayoutStore((s) => s.queued);
  const streaming = useLayoutStore((s) => s.streaming);
  const steerQueued = useLayoutStore((s) => s.steerQueued);
  const steerAllQueued = useLayoutStore((s) => s.steerAllQueued);
  const removeQueued = useLayoutStore((s) => s.removeQueued);

  if (queued.length === 0) return null;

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
      {queued.map((q, idx) => (
        <div className="wb-queue-row" key={q.id} data-testid="queue-row">
          <span className="shrink-0 font-mono text-micro text-slate-500">{idx + 1}</span>
          <span className="min-w-0 flex-1 truncate text-caption text-slate-300" title={q.text}>
            {q.text.replace(/\s+/g, ' ')}
          </span>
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
        </div>
      ))}
    </div>
  );
}
