/**
 * 会话导入对话框（E4-5 第四批 + 2026-12-29 合并本机来源）：上传文件或扫描本机来源 → 只读预览 → 显式确认导入。
 *
 * 【为什么先预览】导入是往会话库里**追加**会话与消息：先看清楚"几个会话、多少条、
 * 哪些已经导过（重复）"，再点确认；预览本身零写入（后端 apply 分支另有写开关）。
 *
 * 【本机来源】DSH / Claude Code / Trae 自动扫描本机（只读），与上传入口落同一条写入路径
 * （会话库 data/sessions，可打开/可继续对话）；Trae 本地只能读到用户提问轨迹。
 *
 * 【失败姿态】格式不支持 / 写路径关 / 并发冲突都只显示后端给的稳定中文短句，
 * 不把 HTTP 细节糊在界面上；开关关闭时如实显示"未启用"，不假装成功。
 */
import { useEffect, useRef, useState } from 'react';
import { Upload } from 'lucide-react';
import { Badge, Button, Checkbox, Input, ModalBase, Notice, Tabs } from '@/components/ui';
import { SESSIONS_IMPORT, SESSIONS_IMPORT_LOCAL, SESSIONS_IMPORT_SOURCES } from '@/api/endpoints';
import { authHeader } from '../../../lib/apiToken';

export interface ImportPreviewRow {
  title: string;
  messages: number;
  chars: number;
  first_ts: string;
  last_ts: string;
  fingerprint: string;
  duplicate: boolean;
}

export interface ImportPreview {
  ok?: boolean;
  code?: string;
  error?: string;
  write_enabled?: boolean;
  filename?: string;
  format?: string;
  session_count?: number;
  duplicates?: number;
  sessions?: ImportPreviewRow[];
  stats?: Record<string, number>;
  allowed_formats?: string[];
  local?: boolean;
  source?: string;
  label?: string;
  note?: string;
  pending_count?: number;
  batch_limit?: number;
}

export interface ImportResult {
  ok?: boolean;
  code?: string;
  error?: string;
  filename?: string;
  created?: { id: string; title: string; messages: number }[];
  created_count?: number;
  skipped_duplicates?: number;
  local?: boolean;
  source?: string;
  pending_count?: number;
  remaining_count?: number;
  batch_limit?: number;
}

export interface ImportSource {
  id: string;
  label: string;
  available: boolean;
  sessions?: number;
  detail?: string;
  note?: string;
}

export interface ImportSources {
  ok?: boolean;
  code?: string;
  error?: string;
  write_enabled?: boolean;
  sources?: ImportSource[];
  batch_limit?: number;
}

/** 上传一个文件走导入端点（multipart；默认只预览）。 */
export async function postSessionImport(
  file: File,
  mode: 'preview' | 'apply',
  confirm = false,
): Promise<ImportPreview | ImportResult> {
  const form = new FormData();
  form.append('file', file);
  form.append('mode', mode);
  if (confirm) form.append('confirm', '1');
  const res = await fetch(SESSIONS_IMPORT, {
    method: 'POST',
    headers: authHeader(),
    body: form,
  });
  const body = (await res.json().catch(() => null)) as ImportPreview | ImportResult | null;
  if (!body) throw new Error('服务返回无法解析');
  return body;
}

/** 探测本机来源（DSH / Claude / Trae；只读）。 */
export async function fetchSessionImportSources(): Promise<ImportSources> {
  const res = await fetch(SESSIONS_IMPORT_SOURCES, { headers: authHeader() });
  const body = (await res.json().catch(() => null)) as ImportSources | null;
  if (!body) throw new Error('服务返回无法解析');
  return body;
}

/** 扫描本机来源走导入端点（JSON；默认只预览）。 */
export async function postLocalSessionImport(
  source: string,
  mode: 'preview' | 'apply',
  confirm = false,
  limit?: number,
): Promise<ImportPreview | ImportResult> {
  const payload: Record<string, unknown> = { source, mode };
  if (confirm) payload.confirm = true;
  if (limit && limit > 0) payload.limit = limit;
  const res = await fetch(SESSIONS_IMPORT_LOCAL, {
    method: 'POST',
    headers: { ...authHeader(), 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const body = (await res.json().catch(() => null)) as ImportPreview | ImportResult | null;
  if (!body) throw new Error('服务返回无法解析');
  return body;
}

type ImportTab = 'upload' | 'local';

export function SessionImportDialog({
  open,
  onClose,
  onImported,
}: {
  open: boolean;
  onClose: () => void;
  onImported?: (sessionIds: string[]) => void;
}) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [tab, setTab] = useState<ImportTab>('upload');
  const [file, setFile] = useState<File | null>(null);
  const [sources, setSources] = useState<ImportSource[]>([]);
  const [sourcesLoaded, setSourcesLoaded] = useState(false);
  const [sourcesBusy, setSourcesBusy] = useState(false);
  const [source, setSource] = useState('');
  const [limit, setLimit] = useState(20);
  const [preview, setPreview] = useState<ImportPreview | null>(null);
  const [result, setResult] = useState<ImportResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (open) return;
    setTab('upload');
    setFile(null);
    setSources([]);
    setSourcesLoaded(false);
    setSourcesBusy(false);
    setSource('');
    setLimit(20);
    setPreview(null);
    setResult(null);
    setBusy(false);
    setConfirmed(false);
    setError('');
  }, [open]);

  useEffect(() => {
    if (!open || tab !== 'local' || sourcesLoaded) return;
    let alive = true;
    setSourcesBusy(true);
    setError('');
    fetchSessionImportSources()
      .then((body) => {
        if (!alive) return;
        if (body.ok === false) {
          setError(body.error || '探测本机来源失败');
          return;
        }
        const list = body.sources ?? [];
        setSources(list);
        const first = list.find((item) => item.available);
        if (first) setSource((prev) => prev || first.id);
      })
      .catch((e) => {
        if (alive) setError(e instanceof Error ? e.message : '探测本机来源失败');
      })
      .finally(() => {
        if (alive) {
          setSourcesBusy(false);
          setSourcesLoaded(true);
        }
      });
    return () => { alive = false; };
  }, [open, tab, sourcesLoaded]);

  function switchTab(next: ImportTab) {
    if (next === tab) return;
    setTab(next);
    setPreview(null);
    setResult(null);
    setConfirmed(false);
    setError('');
    if (next === 'upload') setFile(null);
  }

  function resetPreview() {
    setPreview(null);
    setResult(null);
    setConfirmed(false);
    setError('');
  }

  async function pick(next: File) {
    setFile(next);
    resetPreview();
    setBusy(true);
    try {
      const body = await postSessionImport(next, 'preview');
      if (body.ok === false) {
        setError(body.error || '预览失败');
        return;
      }
      setPreview(body as ImportPreview);
    } catch (e) {
      setError(e instanceof Error ? e.message : '预览失败');
    } finally {
      setBusy(false);
    }
  }

  async function previewLocal() {
    if (!source) return;
    resetPreview();
    setBusy(true);
    try {
      const body = await postLocalSessionImport(source, 'preview');
      if (body.ok === false) {
        setError(body.error || '扫描失败');
        return;
      }
      setPreview(body as ImportPreview);
    } catch (e) {
      setError(e instanceof Error ? e.message : '扫描失败');
    } finally {
      setBusy(false);
    }
  }

  async function apply() {
    if (tab === 'upload' && !file) return;
    if (tab === 'local' && !source) return;
    setBusy(true);
    setError('');
    try {
      const body = tab === 'upload'
        ? await postSessionImport(file as File, 'apply', true)
        : await postLocalSessionImport(source, 'apply', true, limit);
      if (body.ok === false) {
        setError(body.error || '导入失败');
        return;
      }
      setResult(body as ImportResult);
      const ids = ((body as ImportResult).created ?? []).map((row) => row.id);
      onImported?.(ids);
    } catch (e) {
      setError(e instanceof Error ? e.message : '导入失败');
    } finally {
      setBusy(false);
    }
  }

  const rows = preview?.sessions ?? [];
  const writeEnabled = preview?.write_enabled === true;
  const currentSource = sources.find((item) => item.id === source);
  const previewForTarget = tab === 'upload'
    ? !!file && !!preview && preview.local !== true
    : !!source && !!preview && preview.local === true && preview.source === source;
  const canApply = writeEnabled && previewForTarget && !busy && confirmed && !result && !sourcesBusy;

  return (
    <ModalBase
      open={open}
      onClose={onClose}
      title="导入会话"
      width="max-w-2xl"
      testId="session-import-dialog"
      closeButton
      scrollable
      footer={
        <div className="flex items-center justify-end gap-2">
          <Button variant="ghost" size="sm" onClick={onClose}>
            关闭
          </Button>
          <Button
            variant="primary"
            size="sm"
            data-testid="session-import-apply"
            disabled={!canApply}
            onClick={() => void apply()}
          >
            {busy && !result ? '导入中…' : '确认导入'}
          </Button>
        </div>
      }
    >
      <div className="flex flex-col gap-3">
        <Tabs
          aria-label="导入方式"
          variant="segmented"
          size="xs"
          value={tab}
          onChange={(value) => switchTab(value as ImportTab)}
          items={[
            { value: 'upload', label: '上传文件', testId: 'session-import-tab-upload' },
            { value: 'local', label: '扫描本机来源', testId: 'session-import-tab-local' },
          ]}
        />
        <p className="text-caption text-muted-foreground">
          {tab === 'upload'
        ? '支持云枢会话导出（yunshu.session.v1）、DeepSeek 会话导出（deepseek.export.v1）、DSH 会话日志（dsh.session.v1）、Claude Code 会话日志（claude.session.v1）与 Trae 会话导出（trae.export.v1，.md），文件为 .json / .zip / .jsonl / .jsonl.zstd / .md。'
            : '直接扫描本机 DSH / Claude Code / Trae 来源并写入会话库（与上传导入同一条路径）；Trae 本地只能读到用户提问轨迹。DSH 首次全量扫描可能较慢（约 1–2 分钟）。'}
          默认只预览，不会写任何会话。
        </p>
        {tab === 'upload' ? (
          <div className="flex items-center gap-2">
            <Input
              ref={inputRef}
              variant="bare"
              type="file"
        accept=".json,.zip,.jsonl,.jsonl.zstd,.jsonl.zst,.md"
              aria-label="选择会话导出文件"
              data-testid="session-import-file"
              inputClassName="text-caption"
              onChange={(e) => {
                const next = e.target.files?.[0];
                if (next) void pick(next);
              }}
              disabled={busy}
            />
            <Button
              variant="ghost"
              size="sm"
              onClick={() => inputRef.current?.click()}
              disabled={busy}
            >
              <Upload size={13} className="mr-1" />
              选择文件
            </Button>
          </div>
        ) : (
          <div className="flex flex-col gap-2">
            {sourcesBusy ? (
              <span className="text-caption text-muted-foreground">探测本机来源中…</span>
            ) : (
              <Tabs
                aria-label="本机来源"
                variant="pill"
                size="xs"
                value={source}
                onChange={(value) => {
                  setSource(value);
                  resetPreview();
                }}
                items={sources.map((item) => ({
                  value: item.id,
                  testId: `session-import-source-${item.id}`,
                  disabled: !item.available || busy || !!result,
                  title: [item.detail, item.note].filter(Boolean).join(' · '),
                  label: item.label,
                  count: item.id !== 'trae' && item.sessions ? item.sessions : undefined,
                }))}
              />
            )}
            {currentSource?.note ? (
              <span className="text-micro text-muted-foreground">{currentSource.note}</span>
            ) : null}
            <div className="flex items-center gap-2">
              <label className="inline-flex items-center gap-1 text-caption text-muted-foreground"
                title="每次最多导入几个待导入会话（默认 20、最多 50）；导入后剩余可再次「扫描并预览」继续">
                每次最多导入
                <Input
                  variant="bare"
                  type="number"
                  min={1}
                  max={50}
                  value={limit}
                  disabled={busy || !!result}
                  aria-label="每次最多导入会话数"
                  data-testid="session-import-limit"
                  inputClassName="w-16 rounded border border-slate-700 bg-slate-900 px-1 py-0.5 text-caption"
                  onChange={(e) => {
                    const n = Number(e.target.value) || 1;
                    setLimit(Math.max(1, Math.min(50, n)));
                  }}
                />
                个
              </label>
              <Button
                variant="default"
                size="sm"
                data-testid="session-import-local-preview"
                disabled={busy || !source || !currentSource?.available}
                onClick={() => void previewLocal()}
              >
                {busy && !preview && !result ? '扫描中…' : '扫描并预览'}
              </Button>
            </div>
          </div>
        )}

        {error ? (
          <Notice tone="danger" size="sm" data-testid="session-import-error">
            {error}
          </Notice>
        ) : null}

        {result ? (
          <Notice tone="success" size="sm" data-testid="session-import-result">
            已导入 {(result.created ?? []).length} 个会话
            {result.skipped_duplicates ? `（跳过重复 ${result.skipped_duplicates} 个）` : ''}
            {result.pending_count !== undefined && result.remaining_count
              ? `；本次待导入 ${result.pending_count} 个，剩余 ${result.remaining_count} 个可再次「扫描并预览」后导入（每次最多 ${result.batch_limit ?? 50} 个）`
              : ''}
          </Notice>
        ) : null}

        {preview ? (
          <div className="flex flex-col gap-2" data-testid="session-import-preview">
            <div className="flex flex-wrap items-center gap-2 text-caption text-muted-foreground">
              <Badge tone="neutral" size="sm" className="font-mono">
                {preview.format || '未知格式'}
              </Badge>
              <span data-testid="session-import-counts">
                {preview.session_count ?? 0} 个会话 · {preview.duplicates ?? 0} 个已导入
                {preview.local ? ` · ${preview.pending_count ?? 0} 个待导入` : ''}
              </span>
            </div>
            {preview.note ? (
              <span className="text-micro text-muted-foreground">{preview.note}</span>
            ) : null}
            {!writeEnabled ? (
              <Notice tone="warning" size="sm" data-testid="session-import-write-disabled">
                写路径未开启（CP_SESSION_IMPORT_WRITE_ENABLED=0）—— 当前只能预览
              </Notice>
            ) : (
              <Checkbox
                data-testid="session-import-confirm"
                label="我确认把这些会话写入会话库（重复的会自动跳过）"
                checked={confirmed}
                onChange={(e) => setConfirmed(e.target.checked)}
                disabled={busy || !!result}
              />
            )}
            <ul className="flex max-h-64 flex-col gap-1 overflow-auto pr-1">
              {rows.map((row) => (
                <li
                  key={row.fingerprint}
                  data-testid="session-import-row"
                  className="flex items-center gap-2 rounded-md border border-slate-800/70 bg-slate-900/40 px-2 py-1"
                >
                  <span className="min-w-0 flex-1 truncate text-caption text-slate-200" title={row.title}>
                    {row.title}
                  </span>
                  {row.duplicate ? (
                    <Badge tone="warning" size="sm">
                      已导入
                    </Badge>
                  ) : null}
                  <span className="shrink-0 font-mono text-micro text-slate-500">
                    {row.messages} 条
                  </span>
                </li>
              ))}
            </ul>
          </div>
        ) : null}
      </div>
    </ModalBase>
  );
}
