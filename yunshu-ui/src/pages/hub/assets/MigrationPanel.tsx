/**
 * 资产迁移 —— 导出 / 恢复 / 删除备份（3 条）
 * ------------------------------------------------------------------
 *   GET    /api/assets/export               导出全部资产为 JSON（浏览器下载）
 *   POST   /api/assets/restore              从指定备份恢复
 *   DELETE /api/assets/backup/<backup_id>   删除指定备份
 *
 * 【为什么恢复要输 backup_id 并勾确认】恢复是**整体覆盖**（按类别写回 assets/*.json）。
 * 一旦选错备份，当前资产就被换掉了 —— 这类动作不能做成"点一下试试"。
 * 备份列表在页面上半部分（后端的备份列表接口），这里只做"拿 id 执行"。
 */
import { useState } from 'react'
import { Download, Loader2, RotateCcw, Trash2 } from 'lucide-react'
import { Button, Checkbox, CodeBlock, hubDelete, hubDownload, hubPost, Input, Notice } from '../components/ui'
import { ASSETS_EXPORT, ASSETS_RESTORE, assetBackupById } from '@/api/endpoints'


export default function AssetsMigration() {
  const [busy, setBusy] = useState('')
  const [err, setErr] = useState('')
  const [msg, setMsg] = useState('')
  const [backupId, setBackupId] = useState('')
  const [confirmRestore, setConfirmRestore] = useState(false)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [detail, setDetail] = useState<Record<string, unknown> | null>(null)

  const fail = (label: string, e: unknown) => setErr(label + '：' + (e instanceof Error ? e.message : String(e)))

  const restore = async () => {
    setBusy('restore'); setErr(''); setMsg(''); setDetail(null)
    try {
      const r = await hubPost<{ ok?: boolean; error?: string; message?: string; result?: unknown }>(ASSETS_RESTORE, { backup_id: backupId.trim() })
      if (r?.ok === false) { setErr('恢复失败：' + (r.error || 'ok=false')); return }
      setMsg(r?.message ?? '已从备份恢复')
      setDetail((r?.result as Record<string, unknown>) ?? null)
      setConfirmRestore(false)
    } catch (e) { fail('恢复失败', e) } finally { setBusy('') }
  }

  const removeBackup = async () => {
    setBusy('delete'); setErr(''); setMsg(''); setDetail(null)
    try {
      const r = await hubDelete<{ ok?: boolean; error?: string; message?: string }>(assetBackupById(backupId.trim()))
      if (r?.ok === false) { setErr('删除备份失败：' + (r.error || 'ok=false')); return }
      setMsg(r?.message ?? ('备份 ' + backupId + ' 已删除'))
      setConfirmDelete(false)
    } catch (e) { fail('删除备份失败（不存在时后端 404）', e) } finally { setBusy('') }
  }

  /**
   * 导出必须带令牌取回：受保护路由是 Authorization 头鉴权，<a href download> 不带令牌 ⇒ 401。
   * 文件名优先取响应头 Content-Disposition（后端是 assets_export_<ts>.json），取不到用兜底名。
   */
  const exportAssets = async () => {
    setBusy('export'); setErr(''); setMsg(''); setDetail(null)
    try {
      await hubDownload(ASSETS_EXPORT, 'assets_export.json')
      setMsg('资产导出已开始下载')
    } catch (e) { fail('导出失败', e) } finally { setBusy('') }
  }

  const loading = busy !== ''

  return (
    <div className="mt-4 rounded-xl border border-slate-800 bg-slate-900/40 p-3">
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <Download size={13} className="text-cyan-400" />
        <h3 className="text-body font-semibold text-slate-200">备份与迁移</h3>
        <span className="text-micro text-slate-500">导出全部资产 / 从备份恢复 / 删除指定备份</span>
        <div className="ml-auto">
          <Button type="button" variant="default" size="xs" onClick={() => void exportAssets()}
            disabled={loading} loading={busy === 'export'} aria-label="导出全部资产">
            {busy === 'export' ? null : <Download size={11} />} 导出 JSON
          </Button>
        </div>
      </div>

      {err && <Notice tone="danger" size="sm" className="mb-2">{err}</Notice>}
      {msg && <Notice tone="success" size="sm" className="mb-2">{msg}</Notice>}

      <div className="mb-2 flex flex-wrap items-center gap-2">
        <Input
          size="sm" className="w-64"
          value={backupId}
          onChange={(e) => setBackupId(e.target.value)}
          placeholder="backup_id（见上方备份列表）"
          aria-label="备份 id"
        />
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <Checkbox checked={confirmRestore} onChange={(e) => setConfirmRestore(e.target.checked)} label="我确认用该备份覆盖当前资产" aria-label="确认恢复资产" />
        <Button type="button" variant="accent" size="xs" onClick={() => void restore()} disabled={loading || !confirmRestore || backupId.trim() === ''} aria-label="恢复资产">
          {busy === 'restore' ? <Loader2 size={11} className="animate-spin" /> : <RotateCcw size={11} />} 恢复
        </Button>
        <Checkbox checked={confirmDelete} onChange={(e) => setConfirmDelete(e.target.checked)} label="我确认删除该备份" aria-label="确认删除备份" />
        <Button type="button" variant="danger-outline" size="xs" onClick={() => void removeBackup()} disabled={loading || !confirmDelete || backupId.trim() === ''} aria-label="删除备份">
          {busy === 'delete' ? <Loader2 size={11} className="animate-spin" /> : <Trash2 size={11} />} 删除备份
        </Button>
      </div>

      {detail && <CodeBlock maxH={160} className="mt-2">{JSON.stringify(detail, null, 2)}</CodeBlock>}
    </div>
  )
}
