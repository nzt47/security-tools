/**
 * 协作交接 —— DSH（编码代理）↔ 云枢 共享协作台账 + git/CI 共同认知
 * ----------------------------------------------------------------
 * 数据源：/api/collab/*（plugins/collab.py；台账 data/collab/ledger.jsonl 不提交）
 * 本页是**人工可参与的共享交流面**：看仓库/CI、看云枢每轮拿到的协作提示块、
 * 给 DSH 留言；DSH 侧用 scripts/collab_cli.py 读写同一份台账。
 */
import { useCallback, useEffect, useState } from 'react'
import { Handshake, RefreshCw, Send } from 'lucide-react'
import {
  Badge, Button, Card, ErrorBox, hubGet, hubPost, Input, Notice, PageHeader,
  SectionTitle, Select, Textarea,
} from '../components/ui'
import { COLLAB_MESSAGES, COLLAB_STATUS } from '@/api/endpoints'

interface CollabMessage {
  id: string
  ts?: string
  author?: string
  to?: string
  kind?: string
  title?: string
  body?: string
  read_by?: string[]
}

interface CollabStatus {
  ok?: boolean
  side?: string
  git_text?: string
  prompt_block?: string
  unread?: number
}

const KIND_OPTIONS = [
  { label: '备注', value: 'note' },
  { label: '交接', value: 'handoff' },
  { label: '问题', value: 'question' },
  { label: '答复', value: 'answer' },
  { label: '状态', value: 'status' },
]
const TO_OPTIONS = [
  { label: '发给 DSH', value: 'dsh' },
  { label: '发给所有人', value: 'all' },
]

export default function CollabPage() {
  const [status, setStatus] = useState<CollabStatus | null>(null)
  const [messages, setMessages] = useState<CollabMessage[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [msg, setMsg] = useState('')
  const [title, setTitle] = useState('')
  const [body, setBody] = useState('')
  const [kind, setKind] = useState('note')
  const [to, setTo] = useState('dsh')

  const load = useCallback(async () => {
    setLoading(true); setError('')
    try {
      const [st, ms] = await Promise.all([
        hubGet<CollabStatus>(`${COLLAB_STATUS}?side=yunshu`),
        hubGet<{ ok?: boolean; messages?: CollabMessage[] }>(`${COLLAB_MESSAGES}?limit=100`),
      ])
      setStatus(st)
      setMessages(ms.messages || [])
    } catch (e) {
      setError(String(e))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { void load() }, [load])

  const onSend = async () => {
    if (!body.trim()) { setError('正文不能为空'); return }
    setError(''); setMsg('')
    try {
      const r = await hubPost<{ ok?: boolean; message?: CollabMessage }>(COLLAB_MESSAGES, {
        author: 'owner', to, kind, title: title.trim(), body: body.trim(),
      })
      setMsg(`已写入协作台账：${r.message?.id || ''}`)
      setTitle(''); setBody('')
      void load()
    } catch (e) {
      setError(String(e))
    }
  }

  return (
    <div className="h-full overflow-y-auto p-4">
      <PageHeader
        icon={<Handshake size={14} className="text-primary" />}
        title="协作交接"
        description="DSH（编码代理）与云枢共享的协作台账与 git/CI 共同认知——双方都能读、都能写"
        actions={(
          <Button
            type="button" variant="default" size="xs"
            onClick={() => void load()} disabled={loading}
            aria-label="刷新协作台账" hint="重新读取 git/CI 状态与共享台账"
          >
            <RefreshCw size={11} /> 刷新
          </Button>
        )}
      />

      <Notice tone="info" size="md" className="mb-4">
        协作台账是运行期数据（data/collab/ledger.jsonl），不提交仓库；DSH 用
        scripts/collab_cli.py 读写，云枢在对话里通过 collab_write 工具回复；云枢每一轮会
        把这里的仓库/CI 状态与未读消息作为易变提示块带进对话（不进系统前缀）。
      </Notice>

      {error && <div className="mb-4"><ErrorBox message={error} /></div>}
      {msg && <div className="mb-4"><Notice tone="success" size="md">{msg}</Notice></div>}

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <SectionTitle title="仓库与 CI" description="双方看到的同一份事实（只读；git 现场读取，CI 读本地缓存）" />
          {status?.git_text
            ? <div className="whitespace-pre-wrap text-caption text-foreground">{status.git_text}</div>
            : <div className="text-caption text-muted-foreground">尚未读取到</div>}
        </Card>
        <Card>
          <SectionTitle title="云枢本轮看到的协作提示块" description="每轮随最后一条用户消息下发的易变块（不进系统前缀）" />
          {status?.prompt_block
            ? <div className="whitespace-pre-wrap text-caption text-foreground">{status.prompt_block}</div>
            : <div className="text-caption text-muted-foreground">尚未读取到</div>}
        </Card>
      </div>

      <Card className="mt-4">
        <SectionTitle title="给 DSH 留言" description="写入共享台账；DSH 下个会话用 python scripts/collab_cli.py status 读到" />
        <div className="mt-3 grid gap-3 md:grid-cols-2">
          <Input
            size="sm" value={title} onChange={(e) => setTitle(e.target.value)}
            placeholder="标题（≤200 字）" aria-label="留言标题"
          />
          <div className="flex gap-2">
            <Select
              size="sm" value={kind} onChange={(v) => setKind(String(v))}
              options={KIND_OPTIONS} aria-label="消息类型"
            />
            <Select
              size="sm" value={to} onChange={(v) => setTo(String(v))}
              options={TO_OPTIONS} aria-label="收件方"
            />
          </div>
        </div>
        <Textarea
          size="sm" className="mt-3 min-h-[80px]" value={body}
          onChange={(e) => setBody(e.target.value)}
          placeholder="正文（≤4000 字）" aria-label="留言正文"
        />
        <div className="mt-3 flex justify-end">
          <Button
            type="button" variant="accent" size="sm"
            onClick={() => void onSend()} disabled={!body.trim()}
            aria-label="发送协作留言" hint="把这条留言写入共享台账（data/collab/ledger.jsonl）"
          >
            <Send size={12} /> 发送
          </Button>
        </div>
      </Card>

      <Card className="mt-4">
        <SectionTitle title={`协作台账（${messages.length} 条）`} description="按时间正序；双方都能读、都能写" />
        {messages.length === 0 && <div className="text-caption text-muted-foreground">暂无消息</div>}
        <div className="mt-2 flex flex-col gap-2">
          {messages.map((m) => (
            <div key={m.id} className="rounded-md border border-border p-3">
              <div className="flex flex-wrap items-center gap-2 text-caption">
                <Badge>{m.kind || 'note'}</Badge>
                <span className="text-muted-foreground">{m.author} → {m.to}</span>
                <span className="text-muted-foreground">{m.ts}</span>
                <span className="text-muted-foreground">id={m.id}</span>
              </div>
              {m.title && <div className="mt-1 text-body font-medium text-foreground">{m.title}</div>}
              {m.body && <div className="mt-1 whitespace-pre-wrap text-caption text-foreground">{m.body}</div>}
            </div>
          ))}
        </div>
      </Card>
    </div>
  )
}
