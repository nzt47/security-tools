/**
 * 批量导入知识文档 / 图像（2026-12-31 QuickNote 163②）
 * ------------------------------------------------------------------
 * POST /api/knowledge/import/batch（multipart：files[] + topic/type/tags/source/dry_run）。
 * 文档转知识卡片（md/txt/json/csv/pdf/docx/pptx/xlsx），图像落 knowledge/assets 并生成引用卡片。
 * 勾「仅预览」= dry_run：只校验与去重预检，不写库。导入完成回调 onImported 让父页刷新列表。
 */
import { useRef, useState } from 'react'
import { CheckCircle2, FileUp, Loader2 } from 'lucide-react'
import { Button, Checkbox, Input, Notice, Select } from '@/components/ui'
import { TOPIC_VOCABULARY } from '@/lib/topics'
import { authHeader } from '@/lib/apiToken'
import { KNOWLEDGE_BATCH_IMPORT } from '@/api/endpoints'

export interface BatchImportItem {
  filename: string
  status: string
  slug?: string
  title?: string
  kind?: string
  topic?: string
  chars?: number
  reason?: string
  asset?: string
}

export interface BatchImportResponse {
  ok?: boolean
  error?: string
  batch_id?: string | null
  dry_run?: boolean
  imported?: number
  skipped?: number
  failed?: number
  results?: BatchImportItem[]
}

const ACCEPT = '.md,.markdown,.txt,.json,.csv,.pdf,.docx,.pptx,.xlsx,.png,.jpg,.jpeg,.webp,.gif,.bmp'

export default function KnowledgeBatchImport({ onImported }: { onImported?: () => void }) {
  const inputRef = useRef<HTMLInputElement>(null)
  const [files, setFiles] = useState<File[]>([])
  const [topic, setTopic] = useState('general')
  const [type, setType] = useState('concepts')
  const [tags, setTags] = useState('')
  const [source, setSource] = useState('')
  const [dryRun, setDryRun] = useState(false)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const [result, setResult] = useState<BatchImportResponse | null>(null)

  const submit = async () => {
    if (!files.length) { setErr('请先选择要导入的文件'); return }
    setBusy(true); setErr(''); setResult(null)
    try {
      const form = new FormData()
      files.forEach((f) => form.append('files', f, f.name))
      form.append('topic', topic)
      form.append('type', type)
      if (tags.trim()) form.append('tags', tags.trim())
      if (source.trim()) form.append('source', source.trim())
      if (dryRun) form.append('dry_run', '1')
      const res = await fetch(KNOWLEDGE_BATCH_IMPORT, {
        method: 'POST', headers: authHeader(), body: form,
      })
      const body = (await res.json().catch(() => null)) as BatchImportResponse | null
      if (!res.ok || !body || body.ok === false) {
        setErr((body && body.error) || ('导入失败（HTTP ' + res.status + '）'))
        return
      }
      setResult(body)
      if (!dryRun) {
        setFiles([])
        if (inputRef.current) inputRef.current.value = ''
        onImported?.()
      }
    } catch (e) {
      setErr('导入失败：' + (e instanceof Error ? e.message : String(e)))
    } finally { setBusy(false) }
  }

  return (
    <div className="mt-4 rounded-xl border border-slate-800 bg-slate-900/40 p-3" data-testid="knowledge-batch-import">
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <FileUp size={13} className="text-cyan-400" />
        <span className="text-body font-semibold text-slate-200">批量导入知识文档 / 图像</span>
        <span className="text-micro text-slate-500">
          md/txt/json/csv/pdf/docx/pptx/xlsx/png/jpg/webp/gif · 单次 ≤30 个 · 单文件 ≤10MB
        </span>
      </div>
      <p className="mb-2 text-caption text-slate-500">
        文档按所选主题类/类型创建知识卡片；图像原样保存到 knowledge/assets 并生成引用卡片
        （当前不做 OCR/视觉摘要）。同内容同主题/类型按 sha256 去重跳过；勾「仅预览」只校验不写库。
      </p>
      {err && <Notice tone="danger" size="sm" className="mb-2">{err}</Notice>}
      <Input
        ref={inputRef}
        variant="bare"
        type="file"
        multiple
        accept={ACCEPT}
        aria-label="选择知识文件（可多选）"
        onChange={(e) => { setFiles(Array.from(e.target.files || [])); setErr('') }}
      />
      {files.length > 0 && (
        <div className="mt-1 text-xs text-slate-500">
          已选 {files.length} 个：{files.map((f) => f.name).slice(0, 6).join('、')}{files.length > 6 ? ' …' : ''}
        </div>
      )}
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <Select
          value={topic} onChange={(v) => setTopic(v)} aria-label="批量导入主题类" size="sm" hidePlaceholder
          options={TOPIC_VOCABULARY.map((t) => ({ label: t.label, value: t.id }))}
        />
        <Select
          value={type} onChange={(v) => setType(v)} aria-label="批量导入卡片类型" size="sm" hidePlaceholder
          options={[{ label: '概念', value: 'concepts' }, { label: '实体', value: 'entities' }, { label: '洞见', value: 'insights' }]}
        />
        <Input size="sm" className="w-44" value={tags} onChange={(e) => setTags(e.target.value)}
          placeholder="标签（逗号分隔，可空）" aria-label="批量导入标签" />
        <Input size="sm" className="w-48" value={source} onChange={(e) => setSource(e.target.value)}
          placeholder="来源（缺省 batch_import:<文件名>）" aria-label="批量导入来源" />
        <Checkbox size="sm" checked={dryRun} onChange={(e) => setDryRun(e.target.checked)} label="仅预览（不写入）" />
        <Button type="button" variant="primary" size="xs" onClick={() => void submit()} disabled={busy || !files.length}>
          {busy ? <Loader2 size={11} className="animate-spin" /> : <FileUp size={11} />}
          {busy ? '处理中…' : dryRun ? '预览校验' : '开始导入'}
        </Button>
      </div>
      {result && (
        <div className="mt-2 text-xs">
          <div className={result.failed ? 'text-amber-300' : 'text-emerald-300'} data-testid="batch-import-summary">
            <CheckCircle2 size={11} className="mr-1 inline" />
            {result.dry_run ? '预览' : '导入完成'}：成功 {result.imported ?? 0} / 跳过 {result.skipped ?? 0} / 失败 {result.failed ?? 0}
            {result.batch_id ? ' · 批次 ' + result.batch_id : ''}
          </div>
          <ul className="mt-1 max-h-48 space-y-0.5 overflow-y-auto text-slate-400">
            {(result.results || []).map((r, i) => (
              <li key={i} className="truncate">
                {r.filename} — {r.status}
                {r.slug ? ' → ' + r.slug : ''}
                {r.reason ? '（' + r.reason + '）' : ''}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}
