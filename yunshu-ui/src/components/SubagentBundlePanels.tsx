/**
 * 分身身份与运行：bundle 种子 / 导入 / 离线运行 / 三种包的对照（2026-12-06 从带走页搬来）
 * ------------------------------------------------------------------
 * 搬家的原因：这些能力讲的是**一个分身的身份**（bundle）与运行方式，不是「带走云枢」。
 * 留在「带走 / 自复制」页会让人以为还要打第二个包；现在挂在「分身」视图底部，
 * 页内 key 不变 ⇒ 深链 ?panel=workshop/agents 照旧。
 *
 * 判定权威仍在后端：
 *   · 导出 GET /api/subagent/<name>/bundle（过密钥闸，不含密钥值）；
 *   · 导入 POST /api/subagent/import（结构/版本/引用式密钥由 validate_bundle 裁定，非法 400 不建容器）；
 *   · 离线运行与 offline_ready 是后端 environment 段的**覆盖判定**，前端只展示不复算。
 */
import { useState } from 'react'
import type { ChangeEvent, KeyboardEvent } from 'react'
import { ClipboardCopy, Loader2, RefreshCw, Upload } from 'lucide-react'
import { Button, Input, Table, Textarea } from './ui'
import { Card, ErrorBox } from '@/pages/hub/components/ui'
import type { TableColumn } from './ui'
import { ApiError, request } from '@/lib/apiClient'
import { SUBAGENT_BUNDLE_BY_NAME, SUBAGENT_IMPORT } from '@/api/endpoints'

interface BundleEnvelope {
  bundle?: unknown
  data?: { bundle?: unknown }
}

interface BundleEnvironment {
  source?: string
  source_status?: string
  offline_ready?: boolean
  satisfied_locally?: boolean
  reason?: string
  counts?: Record<string, number>
  python?: { required?: string; running?: string; status?: string }
  artifacts?: { mode?: string; count?: number }
  items?: { name?: string; required?: string; installed?: string | null; status?: string }[]
}

interface ImportCheck {
  satisfied?: boolean
  missing?: string[]
  version_mismatch?: string[]
  python_ok?: boolean
  offline_ready?: boolean
  reason?: string
}

interface ImportEnvelope {
  ok?: boolean
  subagent?: { name?: string }
  imported?: { bundle_id?: string; backend?: string }
  error?: string
  error_code?: string
  problems?: string[]
  environment?: BundleEnvironment
  environment_check?: ImportCheck
  data?: ImportEnvelope
}

function bundleEnvironment(value: unknown): BundleEnvironment | undefined {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return undefined
  const env = (value as { environment?: unknown }).environment
  return env && typeof env === 'object' ? (env as BundleEnvironment) : undefined
}

/** 三种"包"的对照（口径来源：docs/ui/带走与自复制说明.md §八） */
interface CompareRow {
  capability: string
  real: string
  offline: string
  bundle: string
}

const COMPARE_ROWS: CompareRow[] = [
  { capability: '产物', real: '整套云枢 tar.gz', offline: '一个分身的离线包 tar.gz', bundle: 'bundle.json（几十 KB）' },
  { capability: '目标机前提', real: '从零开始（只跑 install 脚本）', offline: '已经装好云枢代码', bundle: '已经装好云枢本体' },
  { capability: '代码 + 前端产物', real: '带', offline: '不带', bundle: '不带' },
  { capability: '运行期数据（历史/记忆/审计）', real: '带（按目录勾选）', offline: '不带', bundle: '不带' },
  { capability: 'wheelhouse + requirements.lock', real: 'full 默认带；clone 按需', offline: '带（构建时联网下载）', bundle: '不带' },
  { capability: 'CPython 运行时', real: 'full 默认带；clone 按需', offline: '可选（随包带运行时）', bundle: '不带' },
  { capability: '安装方式', real: 'install.ps1/.sh + 首跑自检', offline: 'install_offline.ps1/.sh', bundle: '导入端点建分身' },
  { capability: '典型场景', real: '换机器 / 整机迁移', offline: '给已有云枢补分身或补依赖', bundle: '搬一个分身的身份/装配' },
]

export default function SubagentBundlePanels() {
  const [name, setName] = useState('')
  const [bundle, setBundle] = useState<unknown>(null)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)

  const [importText, setImportText] = useState('')
  const [importError, setImportError] = useState('')
  const [importMessage, setImportMessage] = useState('')
  const [importing, setImporting] = useState(false)
  const [importProblems, setImportProblems] = useState<string[]>([])
  const [importCheck, setImportCheck] = useState<ImportCheck | null>(null)

  const text = bundle === null ? '' : JSON.stringify(bundle, null, 2)
  const env = bundleEnvironment(bundle)

  const exportBundle = async () => {
    const target = name.trim()
    if (!target) { setError('请先填写要导出的分身名称'); return }
    setBusy(true); setError(''); setMessage(''); setBundle(null)
    try {
      const res = await request<unknown>(SUBAGENT_BUNDLE_BY_NAME(target))
      const envelope = (res || {}) as BundleEnvelope
      const payload = envelope.data ?? envelope
      if (!payload || payload.bundle === undefined) {
        throw new Error('导出响应缺少 bundle 字段（后端契约未对齐）')
      }
      setBundle(payload.bundle)
      setMessage('已导出「' + target + '」的 bundle（不含任何密钥值）')
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  const copy = async () => {
    if (!text) return
    try {
      await navigator.clipboard.writeText(text)
      setMessage('bundle JSON 已复制到剪贴板')
    } catch {
      setMessage('复制失败（浏览器未授权剪贴板）')
    }
  }

  const onEnter = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Enter') void exportBundle()
  }

  const onPickFile = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files && e.target.files[0]
    if (!file) return
    setImportError(''); setImportMessage('')
    try {
      const content = await file.text()
      setImportText(content)
      setImportMessage('已读取 ' + file.name + '（点「导入」提交）')
    } catch (err) {
      setImportError(err instanceof Error ? err.message : String(err))
    }
  }

  const importBundle = async () => {
    const raw = importText.trim()
    if (!raw) { setImportError('请先选择或粘贴 bundle JSON'); return }
    let parsed: unknown
    try {
      parsed = JSON.parse(raw)
    } catch {
      setImportError('不是合法 JSON：请确认贴入的是导出的 bundle 文本')
      return
    }
    setImporting(true); setImportError(''); setImportMessage('')
    setImportProblems([]); setImportCheck(null)
    try {
      const res = await request<ImportEnvelope>(SUBAGENT_IMPORT, {
        method: 'POST',
        body: { bundle: parsed },
      })
      const payload = (res && (res.data ?? res)) as ImportEnvelope
      const imported = payload.imported || {}
      const who = (payload.subagent && payload.subagent.name) || '新分身'
      setImportMessage(
        '已导入 ' + who + '（bundle_id=' + (imported.bundle_id || '?')
        + '，backend=' + (imported.backend || '?') + '）',
      )
      setImportCheck(payload.environment_check || null)
    } catch (e) {
      if (e instanceof ApiError) {
        const detail = (e.details || {}) as { problems?: unknown }
        if (Array.isArray(detail.problems)) {
          setImportProblems(detail.problems.map((x) => String(x)))
        }
      }
      setImportError(e instanceof Error ? e.message : String(e))
    } finally {
      setImporting(false)
    }
  }

  const columns: TableColumn<CompareRow>[] = [
    {
      key: 'capability', header: '能力', width: '150px',
      render: (r) => <span className="text-caption text-slate-300">{r.capability}</span>,
    },
    {
      key: 'real', header: '两种真包（full / clone）', width: '240px',
      render: (r) => <span className="text-caption leading-5 text-slate-400">{r.real}</span>,
    },
    {
      key: 'offline', header: '离线包（分身 → 离线包）', width: '240px',
      render: (r) => <span className="text-caption leading-5 text-slate-400">{r.offline}</span>,
    },
    {
      key: 'bundle', header: 'bundle 种子', width: '220px',
      render: (r) => <span className="text-caption leading-5 text-slate-400">{r.bundle}</span>,
    },
  ]

  return (
    <div className="space-y-4" data-testid="subagent-bundle-panels">
      <Card title="种子：导出分身配置（bundle，几十 KB）">
        <p className="mb-2 text-caption text-slate-500">
          只搬「一个分身的身份/装配/引用式密钥/启动协议」，<strong>不含代码、环境与数据</strong>；
          到新环境要先有云枢本体。真正带走云枢请到「带走 / 自复制」视图。
        </p>
        <p className="text-sm leading-6 text-slate-400">
          把一个分身的身份、装配、引用式密钥与启动协议导出为一个 JSON 包
          （<code className="rounded-sm bg-slate-800 px-1 text-xs text-cyan-400">GET /api/subagent/&lt;name&gt;/bundle</code>）。
          导出前整包过一次密钥闸：任何长期密钥形态都会被<strong>拒绝导出</strong>（只存引用，不存值）。
        </p>
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <Input value={name} onChange={(e) => setName(e.target.value)} onKeyDown={onEnter} data-testid="replicate-name" placeholder="分身名称（如 sa-1）" size="md" className="w-64" />
          <Button type="button" onClick={exportBundle} disabled={busy} data-testid="replicate-export" variant="primary" size="sm">
            {busy ? <Loader2 size={14} className="animate-spin" /> : <Upload size={14} />} 导出
          </Button>
          {text && (
            <Button type="button" onClick={copy} data-testid="replicate-copy" variant="default" size="sm">
              <ClipboardCopy size={13} /> 复制 JSON
            </Button>
          )}
        </div>
        {error && <div className="mt-3" data-testid="replicate-error"><ErrorBox message={error} /></div>}
        {message && (
          <div className="mt-3 rounded-lg border border-emerald-800/60 bg-emerald-950/30 px-3 py-2 text-xs text-emerald-300" data-testid="replicate-message">
            {message}
          </div>
        )}
        {text && (
          <pre data-testid="replicate-json" className="mt-3 max-h-72 overflow-auto rounded-lg border border-slate-800 bg-slate-950/60 p-3 text-caption leading-5 text-slate-300">
            {text}
          </pre>
        )}
        {env && (
          <div className="mt-3 flex flex-wrap items-center gap-2 text-micro text-slate-500" data-testid="replicate-env">
            <span>环境段：</span>
            <span>offline_ready={String(env.offline_ready === true)}</span>
            {env.counts && (
              <span>
                声明 {env.counts.declared ?? '?'} / 覆盖 ok {env.counts.ok ?? '?'}
              </span>
            )}
            {env.artifacts?.mode && <span>artifacts={env.artifacts.mode}</span>}
          </div>
        )}
      </Card>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="导入可带走 bundle">
          <p className="text-sm leading-6 text-slate-400">
            选择或粘贴一个 bundle JSON → 调
            <code className="mx-1 rounded-sm bg-slate-800 px-1 text-xs text-cyan-400">POST {SUBAGENT_IMPORT}</code>
            。bundle 的合法性（结构 / 版本 / 引用式密钥 / 后端词表）<strong>一律由后端裁定</strong>：
            非法即 400 且不建容器，前端只如实展示错误与 problems。
          </p>
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <Input
              variant="bare"
              type="file"
              accept="application/json,.json"
              onChange={onPickFile}
              data-testid="replicate-import-file"
              className="w-auto"
              inputClassName="text-xs text-slate-400 file:mr-2 file:rounded-lg file:border-0 file:bg-slate-700 file:px-3 file:py-1.5 file:text-xs file:text-slate-100"
            />
            <Button type="button" onClick={importBundle} disabled={importing} data-testid="replicate-import" variant="primary" size="sm">
              {importing ? <Loader2 size={14} className="animate-spin" /> : <Upload size={14} />} 导入
            </Button>
          </div>
          <Textarea
            value={importText}
            onChange={(e) => setImportText(e.target.value)}
            data-testid="replicate-import-text"
            placeholder="或直接粘贴 bundle JSON 文本"
            className="mt-3 h-28 font-mono text-caption leading-5"
          />
          {importError && (
            <div className="mt-3" data-testid="replicate-import-error"><ErrorBox message={importError} /></div>
          )}
          {importMessage && (
            <div
              className="mt-3 rounded-lg border border-emerald-800/60 bg-emerald-950/30 px-3 py-2 text-xs text-emerald-300"
              data-testid="replicate-import-message"
            >{importMessage}</div>
          )}
          {importProblems.length > 0 && (
            <div
              className="mt-3 rounded-lg border border-rose-900/60 bg-rose-950/30 px-3 py-2 text-xs text-rose-300"
              data-testid="replicate-import-problems"
            >
              <div className="font-medium">后端逐条问题（problems）</div>
              <ul className="mt-1 list-disc space-y-0.5 pl-4">
                {importProblems.map((p, i) => <li key={i}>{p}</li>)}
              </ul>
            </div>
          )}
          {importCheck && (
            <div
              className="mt-3 rounded-lg border border-slate-800 bg-slate-900/40 px-3 py-2 text-caption leading-5 text-slate-400"
              data-testid="replicate-import-envcheck"
            >
              到达端对拍：satisfied={String(importCheck.satisfied === true)}
              ／python_ok={String(importCheck.python_ok === true)}
              ／offline_ready=false
              {(importCheck.missing?.length ?? 0) > 0
                ? '；缺失：' + (importCheck.missing || []).join('、') : ''}
              {(importCheck.version_mismatch?.length ?? 0) > 0
                ? '；版本不符：' + (importCheck.version_mismatch || []).join('、') : ''}
            </div>
          )}
        </Card>

        <Card title="离线运行（部分接线）">
          <div className="flex items-start gap-3">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-slate-500/15 text-slate-400"><RefreshCw size={18} /></div>
            <p className="text-sm leading-6 text-slate-400">
              bundle 的 <code className="rounded-sm bg-slate-800 px-1 text-xs text-cyan-400">runtime.backend</code>
              现映射四档：<code className="rounded-sm bg-slate-800 px-1 text-xs text-cyan-400">inproc</code> /
              <code className="rounded-sm bg-slate-800 px-1 text-xs text-cyan-400">subprocess</code> /
              <code className="rounded-sm bg-slate-800 px-1 text-xs text-cyan-400">local</code>（断网可跑，需本机 Ollama）/
              <code className="rounded-sm bg-slate-800 px-1 text-xs text-cyan-400">container</code>（隔离运行，镜像内对端见
              <code className="rounded-sm bg-slate-800 px-1 text-xs text-cyan-400">docker/subagent-peer</code>），
              共用同一份 task_file-jsonl 协议。wheelhouse 需运维在联网机用
              <code className="rounded-sm bg-slate-800 px-1 text-xs text-cyan-400">scripts/build_offline_pack.py</code>
              预构建，<code className="rounded-sm bg-slate-800 px-1 text-xs text-cyan-400">environment.offline_ready</code>
              为<strong>覆盖判定</strong>（声明依赖缺 wheel 即 false）。
            </p>
          </div>
        </Card>
      </div>

      <Card title="能力对照：三种包分别带什么">
        <p className="mb-2 text-caption text-slate-500" data-testid="subagent-compare-hint">
          三种东西经常被当成一件事；差别是<strong>带不带代码/数据/依赖</strong>。下面按「两种真包 / 离线包 / bundle」三段对照。
          口径来源：docs/ui/带走与自复制说明.md §八。
        </p>
        <div data-testid="subagent-compare">
          <Table
            columns={columns}
            dataSource={COMPARE_ROWS}
            rowKey={(r) => r.capability}
            bordered={false}
            minWidth={820}
            colWidths={{ capability: 150, real: 230, offline: 230, bundle: 210 }}
            className="rounded-md border border-border"
          />
        </div>
      </Card>
    </div>
  )
}
