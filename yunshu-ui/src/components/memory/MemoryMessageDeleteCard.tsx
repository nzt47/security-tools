/**
 * 对话缓冲消息删除（按 msg_id；从「向量记忆」页移到「记忆运维」）
 * -----------------------------------------------------------------
 * 它删的是 messages.jsonl 里的一条对话缓冲原始消息（物理删除、不可恢复），
 * **不删向量文档**。向量删除在「记忆运维 → 向量维护」或「向量记忆」页按条目删除。
 * 契约（lib/memoryDeleteApi）：先 dry-run 看 preview，再 confirm=true 真删。
 */
import { useState } from 'react'
import { Button, Card, Input } from '@/pages/hub/components/ui'
import {
  MemoryDeleteError, checkMemoryDelete, confirmMemoryDelete,
  type MemoryDeleteCheck,
} from '@/lib/memoryDeleteApi'

export default function MemoryMessageDeleteCard() {
  const [delId, setDelId] = useState('')
  const [delCheck, setDelCheck] = useState<MemoryDeleteCheck | null>(null)
  const [delBusy, setDelBusy] = useState<'' | 'check' | 'delete'>('')
  const [delMsg, setDelMsg] = useState('')
  const [delErr, setDelErr] = useState('')

  const errText = (e: unknown) => (e instanceof MemoryDeleteError || e instanceof Error ? e.message : String(e))

  const checkDel = async () => {
    if (!delId.trim()) { setDelErr('先填 msg_id'); return }
    setDelBusy('check'); setDelErr(''); setDelMsg(''); setDelCheck(null)
    try {
      const d = await checkMemoryDelete(delId.trim())
      setDelCheck(d)
      setDelMsg('查到了这一条（仅预览，未删除）：' + d.chars + ' 字符')
    } catch (e) {
      setDelErr('查询失败：' + errText(e))
    } finally {
      setDelBusy('')
    }
  }

  const doDelete = async () => {
    if (!delCheck) { setDelErr('先点「查一下」确认是不是这一条'); return }
    setDelBusy('delete'); setDelErr(''); setDelMsg('')
    try {
      const r = await confirmMemoryDelete(delCheck.msg_id)
      setDelMsg('已删除 ' + r.msg_id
        + (typeof r.audit?.seq === 'number' ? ' · 审计 seq ' + r.audit.seq : ''))
      setDelCheck(null)
      setDelId('')
    } catch (e) {
      setDelErr('删除失败：' + errText(e))
    } finally {
      setDelBusy('')
    }
  }

  return (
    <Card title="对话缓冲消息删除（按 msg_id）">
      <p className="mb-3 text-caption leading-5 text-slate-500">
        只删除 <span className="font-mono">对话缓冲 messages.jsonl</span> 里的一条原始消息（
        <span className="text-amber-400">物理删除、不可恢复</span>），
        <span className="text-slate-400">不影响向量文档</span>。
        msg_id 是消息写入时间戳（形如 2026-10-25T00:12:33.123456+00:00）。
        向量记忆请到「向量记忆」页删除。先「查一下」看清内容，再「确认删除」。
      </p>
      <div className="flex gap-2">
        <Input value={delId} onChange={(e) => { setDelId(e.target.value); setDelCheck(null); setDelMsg('') }} onKeyDown={(e) => e.key === 'Enter' && void checkDel()} placeholder="msg_id（消息写入时间戳）" aria-label="对话缓冲消息 msg_id" size="xs" className="flex-1" inputClassName="font-mono" />
        <Button onClick={() => void checkDel()} disabled={delBusy !== '' || !delId.trim()} variant="default" size="sm">
          查一下
        </Button>
      </div>

      {delCheck && (
        <div className="mt-3 rounded-lg border border-amber-900/50 bg-amber-950/20 px-3 py-2 text-xs text-amber-200/90">
          <div className="font-mono text-caption text-amber-300">{delCheck.msg_id}</div>
          <div className="mt-1 text-slate-300">{delCheck.preview}</div>
          <div className="mt-1 text-caption leading-5 text-slate-500">{delCheck.note}</div>
          <Button onClick={() => void doDelete()} disabled={delBusy !== ''} variant="danger" size="xs">
            {delBusy === 'delete' ? '删除中…' : '确认删除（不可恢复）'}
          </Button>
        </div>
      )}
      {delErr && <div className="mt-2 text-caption text-red-300">{delErr}</div>}
      {delMsg && <div className="mt-2 text-caption text-emerald-300">{delMsg}</div>}
    </Card>
  )
}
