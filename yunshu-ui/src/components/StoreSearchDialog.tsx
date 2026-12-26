/**
 * 商店发现（2026-12-20 转化器二期）—— ClawHub / GitHub 搜索 → 把 download_url 填回「URL 来源」。
 *
 * 这里只读搜索，不下载、不安装；选中后复制 URL，仍走既有 preview → 安全体检 → 草稿 → 人工登记。
 */
import { useState } from 'react'
import { Loader2, Search } from 'lucide-react'
import { Button, Checkbox, Input, ModalBase, Notice, Select } from '@/components/ui'
import { ErrorBox, hubGet } from '@/pages/hub/components/ui'
import { INGESTION_STORE_SEARCH } from '@/api/endpoints'

export type StoreResult = {
  store: string
  id: string
  name: string
  author?: string
  description?: string
  url?: string
  download_url?: string
  downloads?: number
  official?: boolean
  version?: string
  trust?: string
  installability?: string
}

type SearchResp = { data?: { count?: number; results?: StoreResult[]; errors?: { source?: string; error?: string }[] } }
type Props = { open: boolean; onClose: () => void; onPick: (url: string) => void; onPickMany?: (urls: string[]) => void }

export default function StoreSearchDialog({ open, onClose, onPick, onPickMany }: Props) {
  const [q, setQ] = useState('')
  const [source, setSource] = useState('all')
  const [loading, setLoading] = useState(false)
  const [searched, setSearched] = useState(false)
  const [results, setResults] = useState<StoreResult[]>([])
  const [errors, setErrors] = useState<{ source?: string; error?: string }[]>([])
  const [error, setError] = useState('')
  // 2026-12-20 批量多来源：勾多条 → 一次填进 URL 来源（每行一个）；仍逐条预览 → 只落草稿
  const [selected, setSelected] = useState<string[]>([])

  const runSearch = async () => {
    const term = q.trim()
    if (!term) return
    setLoading(true); setError(''); setSearched(false)
    try {
      const params = new URLSearchParams({ q: term, source, limit: '8' })
      const r = await hubGet<SearchResp>(INGESTION_STORE_SEARCH + '?' + params.toString())
      const d = r?.data
      setResults(Array.isArray(d?.results) ? d.results : [])
      setErrors(Array.isArray(d?.errors) ? d.errors : [])
      setSelected([])
      setSearched(true)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e)); setResults([]); setErrors([]); setSelected([])
    } finally { setLoading(false) }
  }

  return (
    <ModalBase open={open} onClose={onClose} title="商店发现" ariaLabel="商店发现"
      width="max-w-3xl" scrollable closeButton>
      <div className="flex flex-col gap-3">
        <div className="text-caption text-slate-400">
          从公开技能商店搜能力（ClawHub / GitHub）；结果只读。选中后把下载链接填到「URL 来源」，仍走预览 → 安全体检 → 草稿 → 人工登记；可勾选多条 → 批量填进 URL 来源（每行一个）。
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Input size="sm" className="min-w-[220px] flex-1" value={q} aria-label="搜索技能商店"
            placeholder="搜什么能力？例如 pdf / code review / skill"
            onChange={(e) => setQ(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter') void runSearch() }} />
          <Select size="sm" className="w-40" value={source} aria-label="商店来源" hidePlaceholder
            onChange={(v) => setSource(v)}
            options={[
              { value: 'all', label: '全部商店' },
              { value: 'clawhub', label: 'ClawHub' },
              { value: 'github', label: 'GitHub' },
            ]} />
          <Button type="button" variant="accent" size="sm" disabled={loading || !q.trim()}
            onClick={() => void runSearch()} aria-label="搜索商店">
            {loading ? <Loader2 size={12} className="animate-spin" /> : <Search size={12} />} 搜索
          </Button>
        </div>
        {error && <ErrorBox message={error} />}
        {errors.length > 0 && (
          <Notice tone="warning" size="sm">
            {errors.map((e) => (e.source || '商店') + '：' + (e.error || '搜索失败')).join('；')}
          </Notice>
        )}
        {searched && results.length === 0 && !error && (
          <div className="text-caption text-slate-500">没有搜到结果，换个关键词或来源再试。</div>
        )}
        {results.length > 0 && (
          <div className="flex flex-wrap items-center gap-2">
            <span className="mr-auto text-micro text-slate-500">可勾选多条 → 一次填进「URL 来源」（每行一个）；仍逐条走预览 → 安全体检 → 草稿 → 人工登记。</span>
            <span className="text-micro text-slate-400">已选 {selected.length} 条</span>
            {onPickMany && (
              <Button type="button" variant="accent" size="xs" disabled={selected.length === 0} hint="把已勾选的候选批量设为 URL 来源并关闭弹窗；会回填导入预览，尚未写入"
                onClick={() => {
                  const urls = results.filter((r) => selected.includes(r.id) && r.download_url).map((r) => r.download_url as string)
                  if (urls.length === 0) return
                  onPickMany(urls)
                  onClose()
                }}
                aria-label="批量选为 URL 来源">
                批量选为 URL 来源（{selected.length}）
              </Button>
            )}
          </div>
        )}
        {results.length > 0 && (
          <ul className="flex flex-col gap-1.5">
            {results.map((r) => (
              <li key={r.id} className="rounded-md border border-slate-800 bg-slate-950/40 p-2">
                <div className="flex flex-wrap items-center gap-1.5">
                  <Checkbox size="sm" aria-label={'批量选择商店结果 ' + r.name} disabled={!r.download_url}
                    checked={selected.includes(r.id)}
                    onChange={() => setSelected((prev) => prev.includes(r.id) ? prev.filter((x) => x !== r.id) : [...prev, r.id])} />
                  <span className="text-caption text-slate-200">{r.name}</span>
                  <span className="rounded border border-slate-700 px-1 text-micro text-slate-400">{r.store}</span>
                  {r.official && <span className="text-micro text-emerald-300">官方</span>}
                  {r.author && <span className="text-micro text-slate-500">{r.author}</span>}
                  {typeof r.downloads === 'number' && <span className="text-micro text-slate-500">{r.downloads} 下载/星</span>}
                  {r.version && <span className="text-micro text-slate-500">v{r.version}</span>}
                </div>
                {r.description && <div className="mt-0.5 text-micro text-slate-500">{r.description}</div>}
                <div className="mt-1 flex flex-wrap items-center gap-2">
                  <Button type="button" variant="default" size="xs" disabled={!r.download_url}
                    onClick={() => { if (r.download_url) onPick(r.download_url); onClose() }}
                    aria-label={'选为 URL 来源 ' + r.name}>选为 URL 来源</Button>
                  {r.url && <span className="max-w-[420px] truncate font-mono text-micro text-slate-600">{r.url}</span>}
                </div>
              </li>
            ))}
          </ul>
        )}
        {!searched && !loading && !error && (
          <div className="text-caption text-slate-600">搜索只返回元数据；真正下载 / 入库仍要你在能力获取页确认。</div>
        )}
      </div>
    </ModalBase>
  )
}
