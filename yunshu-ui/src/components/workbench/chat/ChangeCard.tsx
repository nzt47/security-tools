/**
 * ChangeCard —— 本轮变更文件卡（E1-3b）
 * ------------------------------------------------
 * 位置：会话页消息区末尾（交付卡上方）。数据：store.changes（GET /api/changes）。
 *
 * 语义：一轮里改过哪些文件、逐文件 diff（**复用 E0-3 检查点**，不新增采集）。
 * 检查点是 workspace 级的 → 后端回 `scope`：`workspace` 时卡上明确写出来，
 * 不假装"这些改动都属于本会话"。diff 逐文件截断，截断就标出来，不静默丢。
 */
import { useState } from 'react';
import { ChevronDown, ChevronRight, GitCompare } from 'lucide-react';
import { Badge, Button, Card } from '@/components/ui';
import type { ChangedFile, ChangesState } from '@/lib/changesApi';

const STATUS_LABEL: Record<string, string> = {
  M: '修改', A: '新增', '?': '未跟踪', D: '删除', R: '重命名', C: '复制', U: '冲突',
};

function statusText(status: string): string {
  const key = (status || '').trim().charAt(0).toUpperCase();
  return STATUS_LABEL[key] || status || '变更';
}

function FileRow({ file }: { file: ChangedFile }) {
  const [open, setOpen] = useState(false);
  const hasDiff = !!file.diff;
  return (
    <li className="rounded border border-slate-800/60">
      <div className="flex items-center gap-2 px-2 py-1">
        <Button
          type="button" size="xs" variant="ghost"
          onClick={() => setOpen((v) => !v)}
          aria-label={open ? '收起 diff' : '展开 diff'}
          data-testid={`change-toggle-${file.path}`}
          className="shrink-0 p-0.5"
        >
          {open ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
        </Button>
        <Badge tone={file.new_file ? 'success' : 'neutral'} size="sm">{statusText(file.status)}</Badge>
        <span className="min-w-0 flex-1 truncate font-mono text-micro text-slate-300" title={file.path}>
          {file.path}
        </span>
        <span className="shrink-0 font-mono text-micro text-emerald-400">+{file.added}</span>
        <span className="shrink-0 font-mono text-micro text-rose-400">-{file.removed}</span>
        {file.binary && <Badge tone="warning" size="sm">二进制</Badge>}
      </div>
      {open && (
        <div className="border-t border-slate-800/60 px-2 py-1">
          {hasDiff ? (
            <pre
              data-testid={`change-diff-${file.path}`}
              className="max-h-64 overflow-auto whitespace-pre-wrap break-all font-mono text-micro text-slate-400"
            >
              {file.diff}
            </pre>
          ) : (
            <p className="text-micro text-slate-500">
              {file.new_file
                ? '新增文件：`git diff` 里没有块，检查点已整文件捕获内容。'
                : '该文件没有可显示的 diff（二进制或未捕获）。'}
            </p>
          )}
          {file.truncated && <p className="text-micro text-amber-500/80">diff 已截断（只显示前一段）</p>}
        </div>
      )}
    </li>
  );
}

/** 一次最多铺开多少行：检查点单次最多 50 个文件，全铺出来会把会话区顶掉 */
const MAX_ROWS = 12;

export function ChangeCard({
  changes,
  scope = 'workspace',
  onScopeChange,
  onRestore,
}: {
  changes: ChangesState;
  /** 请求口径（E1-3 余项）：session=只看本会话；workspace=看全部 */
  scope?: 'session' | 'workspace';
  onScopeChange?: (next: 'session' | 'workspace') => void;
  /** 回退到此检查点（仅本会话触发的快照可回退）；传了才显示按钮 */
  onRestore?: () => Promise<{ message?: string } | void>;
}) {
  const [restoring, setRestoring] = useState(false);
  const [restoreNote, setRestoreNote] = useState('');
  const cp = changes.checkpoint;
  const restorable = (changes.files || []).some((f) => f.captured && !f.binary);
  const handleRestore = async () => {
    if (!onRestore || !cp) return;
    if (!window.confirm('把本会话检查点捕获过的文件还原到该检查点？会先备份当前文件；未捕获/二进制/超大文件会跳过，不会删除之后新建的文件。')) return;
    setRestoring(true);
    setRestoreNote('');
    try {
      const res = await onRestore();
      if (res && res.message) setRestoreNote(res.message);
    } catch (e) {
      setRestoreNote('回退失败：' + (e instanceof Error ? e.message : '未知错误'));
    } finally {
      setRestoring(false);
    }
  };
  const files = changes.files || [];
  const toggle = onScopeChange ? (
    <div className="ml-auto flex items-center gap-1" data-testid="change-scope-toggle">
      <Button
        size="xs"
        variant={scope === 'session' ? 'primary' : 'default'}
        data-testid="change-scope-session"
        onClick={() => onScopeChange('session')}
      >
        只看本会话
      </Button>
      <Button
        size="xs"
        variant={scope === 'workspace' ? 'primary' : 'default'}
        data-testid="change-scope-workspace"
        onClick={() => onScopeChange('workspace')}
      >
        看全部
      </Button>
    </div>
  ) : null;
  if (!cp) {
    // 「只看本会话」且本会话还没有快照：给一句说明（而不是整卡消失，让人以为坏了）
    if (scope !== 'session' || !onScopeChange) return null;
    return (
      <Card data-testid="change-card-empty" className="mt-1 border-slate-700/60 bg-slate-900/40 p-2.5">
        <div className="flex flex-wrap items-center gap-2">
          <GitCompare size={13} className="shrink-0 text-sky-400" />
          <h3 className="text-ui font-medium text-slate-200">本轮变更</h3>
          {toggle}
        </div>
        <p className="mt-1 text-micro text-slate-600" data-testid="change-empty-session">
          {changes.note || '本会话还没有检查点'}
        </p>
      </Card>
    );
  }
  if (files.length === 0) return null;
  const shown = files.slice(0, MAX_ROWS);
  return (
    <Card data-testid="change-card" className="mt-1 border-slate-700/60 bg-slate-900/40 p-2.5">
      <div className="flex flex-wrap items-center gap-2">
        <GitCompare size={13} className="shrink-0 text-sky-400" />
        <h3 className="text-ui font-medium text-slate-200">本轮变更</h3>
        <Badge tone="neutral" size="sm">{files.length} 个文件</Badge>
        <span className="font-mono text-micro text-emerald-400" data-testid="change-added">+{changes.counts.added}</span>
        <span className="font-mono text-micro text-rose-400" data-testid="change-removed">-{changes.counts.removed}</span>
        <span className="truncate text-micro text-slate-500">
          {cp.trigger_tool ? `触发：${cp.trigger_tool}` : ''}
          {cp.created_at ? ` · ${String(cp.created_at).replace('T', ' ')}` : ''}
        </span>
        {changes.scope === 'session' && onRestore && (
          <Button
            type="button" size="xs" variant="default"
            data-testid="change-restore"
            loading={restoring}
            disabled={!restorable}
            hint="把该检查点捕获过的文件还原为检查点内容；当前内容先备份，未捕获/二进制文件跳过，不删除之后新建的文件"
            onClick={() => void handleRestore()}
          >
            回退到此检查点
          </Button>
        )}
        {toggle}
      </div>
      <ul className="mt-1.5 flex flex-col gap-1">
        {shown.map((f) => <FileRow key={f.path} file={f} />)}
      </ul>
      {files.length > shown.length && (
        <p className="mt-1 text-micro text-slate-600" data-testid="change-more">
          另有 {files.length - shown.length} 个文件未列出（检查点单次最多 50 个文件）
        </p>
      )}
      {changes.scope !== 'session' && (
        <p className="mt-1 text-micro text-slate-600" data-testid="change-scope-note">
          {changes.note || '工作区级快照：可能包含本会话之外的改动'}
        </p>
      )}
      {changes.counts.truncated > 0 && (
        <p className="mt-1 text-micro text-amber-500/80">
          {changes.counts.truncated} 个文件的 diff 被截断
        </p>
      )}
      {restoreNote && (
        <p className="mt-1 text-micro text-slate-400" data-testid="change-restore-note">{restoreNote}</p>
      )}
    </Card>
  );
}

export default ChangeCard;
