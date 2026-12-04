/**
 * 网络配置迁移 —— 导出（脱敏）/ 导入（2 条）
 * ------------------------------------------------------------------
 *   GET  /api/network-config/export   导出配置 JSON（api_key 已脱敏为 ***xxxx）
 *   POST /api/network-config/import   导入配置
 *
 * 【两个必须写清楚的事实】
 *   1. 导出是**脱敏**的：api_key 只剩尾号。所以"导出→导入"不是完整备份，
 *      导入后密钥仍需重新填 —— 页面上直说，比事后让人以为配好了强。
 *   2. 导入是整体替换：会覆盖 llm / mcp / search 等分区。
 */
import { useCallback, useState } from 'react'
import { Download, Loader2, Upload } from 'lucide-react'
import { Button, Checkbox, CodeBlock, hubGet, hubPost, Notice, Textarea } from '../components/ui'
import { NETWORK_CONFIG_EXPORT, NETWORK_CONFIG_IMPORT } from '@/api/endpoints'
import { downloadFile } from '@/utils/system'


export default function NetworkTransfer() {
  const [busy, setBusy] = useState('')
  const [err, setErr] = useState('')
  const [msg, setMsg] = useState('')
  const [text, setText] = useState('')
  const [confirmImport, setConfirmImport] = useState(false)

  const fail = (label: string, e: unknown) => setErr(label + '：' + (e instanceof Error ? e.message : String(e)))

  /** 先拉一次导出内容填进编辑框：让人看清要导入/导出的是什么，而不是盲贴。 */
  const pullExport = useCallback(async () => {
    setBusy('export'); setErr(''); setMsg('')
    try {
      const r = await hubGet<{ config_json?: string; error?: string }>(NETWORK_CONFIG_EXPORT)
      if ((r as { error?: string })?.error) { setErr('导出失败：' + r.error); return }
      setText(r?.config_json ?? '')
      setMsg('已载入当前配置（api_key 已脱敏）')
    } catch (e) { fail('导出失败', e) } finally { setBusy('') }
  }, [])

  const doImport = async () => {
    setBusy('import'); setErr(''); setMsg('')
    let payload: unknown
    try {
      payload = JSON.parse(text || '{}')
    } catch {
      setErr('配置不是合法 JSON —— 没有提交')
      return
    }
    try {
      // 后端字段名是 config_json（字符串），不是已解析的 config 对象；
      // 2026-11-22 前发 { config } 必然 400「缺少 config_json」。
      const r = await hubPost<{ ok?: boolean; error?: string; message?: string }>(
        NETWORK_CONFIG_IMPORT, { config_json: JSON.stringify(payload) })
      if (r?.ok === false) { setErr('导入失败：' + (r.error || 'ok=false')); return }
      setMsg(r?.message ?? '已导入网络配置')
      setConfirmImport(false)
    } catch (e) { fail('导入失败', e) } finally { setBusy('') }
  }

  /**
   * 落盘导出（2026-12-04 修 401）：该路由返回的是 JSON 信封 {ok, config_json}，不是附件
   * ⇒ 不能直接用 hubDownload（会把信封存成文件）。这里用带令牌的 hubGet 取回，
   * 只把 config_json 写成文件。旧实现是 <a href download>：不带 Authorization ⇒ 401。
   */
  const downloadConfig = async () => {
    setBusy('download'); setErr(''); setMsg('')
    try {
      const r = await hubGet<{ config_json?: string; error?: string }>(NETWORK_CONFIG_EXPORT)
      if ((r as { error?: string })?.error) { setErr('下载失败：' + r.error); return }
      downloadFile('network-config.json', [r?.config_json ?? '{}'], 'application/json')
      setMsg('网络配置已开始下载（api_key 已脱敏）')
    } catch (e) { fail('下载失败', e) } finally { setBusy('') }
  }

  const loading = busy !== ''

  return (
    <div className="mt-4 rounded-xl border border-slate-800 bg-slate-900/40 p-3">
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <Upload size={13} className="text-cyan-400" />
        <h3 className="text-body font-semibold text-slate-200">配置迁移</h3>
        <span className="text-micro text-amber-400">导出是脱敏的（api_key 只剩尾号）；导入是整体替换</span>
        <div className="ml-auto flex items-center gap-1.5">
          <Button type="button" variant="default" size="xs" onClick={() => void downloadConfig()}
            disabled={loading} loading={busy === 'download'} aria-label="下载网络配置">
            {busy === 'download' ? null : <Download size={11} />} 下载
          </Button>
          <Button type="button" variant="default" size="xs" onClick={() => void pullExport()} disabled={loading} aria-label="载入当前配置">
            {busy === 'export' ? <Loader2 size={11} className="animate-spin" /> : null} 载入当前配置
          </Button>
        </div>
      </div>

      {err && <Notice tone="danger" size="sm" className="mb-2">{err}</Notice>}
      {msg && <Notice tone="success" size="sm" className="mb-2">{msg}</Notice>}

      <Textarea
        size="sm"
        className="h-40 w-full font-mono"
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder='{"llm": {...}, "mcp": {...}, "search": {...}}'
        aria-label="网络配置 JSON"
      />
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <Checkbox checked={confirmImport} onChange={(e) => setConfirmImport(e.target.checked)} label="我确认用该配置整体替换现有网络配置" aria-label="确认导入配置" />
        <Button type="button" variant="accent" size="xs" onClick={() => void doImport()} disabled={loading || !confirmImport || text.trim() === ''} aria-label="导入网络配置">
          {busy === 'import' ? <Loader2 size={11} className="animate-spin" /> : <Upload size={11} />} 导入
        </Button>
      </div>
      {text && <CodeBlock maxH={160} className="mt-2">{text.slice(0, 2000)}</CodeBlock>}
    </div>
  )
}