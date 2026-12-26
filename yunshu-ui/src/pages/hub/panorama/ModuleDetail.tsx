/**
 * 模块节点详情 / 干预 —— 2 条
 * ------------------------------------------------------------------
 *   GET  /api/modules/<module_id>/detail   状态/指标/可执行动作/近期审计
 *   POST /api/modules/<module_id>/actions  {action, reason, params} 统一干预入口
 *
 * 【为什么干预要点两次、还要填原因】后端把这类动作记为审计事件（_audit），
 * 且部分动作是重启/清空级别。一次点击就生效的钮，在排障现场最容易被误触。
 * 故：点动作 → 展开确认条（可填原因）→ 再点「确认执行」。
 *
 * 【为什么把"后端声明的动作"当数据渲染】动作清单来自 detail.actions（后端
 * node_actions），前端**不自造**动作名：紧急动作的 params 在服务端固定（const:），
 * 前端能改的只有 reason。
 */
import { useCallback, useEffect, useState } from 'react'
import { AlertTriangle, Loader2, Play, RefreshCw, X } from 'lucide-react'
import { Button, CodeBlock, hubGet, hubPost, Input, Notice } from '../components/ui'
import { MODULES_ACTIONS, modulesDetail } from '@/api/endpoints'

/* 【2026-11-18】模块动作按钮改用 Button variant={danger-outline|default}，这两个自造常量删除。 */


interface NodeAction {
  action?: string
  label?: string
  description?: string
  danger?: boolean | string
  note?: string
  method?: string
  url?: string
}

interface ModuleDetailPayload {
  module_id?: string
  name?: string
  domain?: string
  path?: string
  type?: string
  description?: string
  status?: string
  status_detail?: string
  metrics?: Record<string, unknown>
  actions?: NodeAction[]
  recent_actions?: Record<string, unknown>[]
  error?: string
}

function actionHint(a: NodeAction): string {
  const what = String(a.description || a.note || '').trim()
  const danger = a.danger === true || a.danger === 'high' ? '高危动作' : a.danger === 'medium' ? '中风险动作' : '低风险动作'
  const api = [a.method, a.url].map((x) => String(x || '').trim()).filter(Boolean).join(' ') || '后端动作接口'
  return (what ? what + '；' : '') + danger + '：点击后先展开确认条（可填原因），确认执行才会调用 ' + api + ' 并写入审计。'
}

export default function ModuleDetail({ moduleId, onClose }: { moduleId: string; onClose: () => void }) {
  const [busy, setBusy] = useState('')
  const [err, setErr] = useState('')
  const [msg, setMsg] = useState('')
  const [data, setData] = useState<ModuleDetailPayload | null>(null)
  const [pending, setPending] = useState('')
  const [reason, setReason] = useState('')
  const [result, setResult] = useState<Record<string, unknown> | null>(null)

  const fail = (label: string, e: unknown) => setErr(label + '：' + (e instanceof Error ? e.message : String(e)))

  const load = useCallback(async () => {
    setBusy('load'); setErr('')
    try {
      const r = await hubGet<ModuleDetailPayload>(modulesDetail(moduleId))
      if (r?.error) { setErr('读取详情失败：' + r.error); return }
      setData(r)
    } catch (e) { fail('读取详情失败', e) } finally { setBusy('') }
  }, [moduleId])

  useEffect(() => { void load() }, [load])

  const run = async (action: string) => {
    setBusy('action:' + action); setErr(''); setMsg(''); setResult(null)
    try {
      const r = await hubPost<Record<string, unknown>>(MODULES_ACTIONS(moduleId), {
        action, reason: reason.trim(), params: {},
      })
      setResult(r)
      const ok = (r as { ok?: boolean })?.ok
      setMsg(ok === false ? ('动作 ' + action + ' 未成功') : ('动作 ' + action + ' 已执行'))
      setPending('')
      setReason('')
      await load()
    } catch (e) { fail('执行动作失败', e) } finally { setBusy('') }
  }

  const loading = busy !== ''
  const actions = data?.actions ?? []

  return (
    <div className="mt-2 rounded-lg border border-slate-700 bg-slate-900/80 p-2.5">
      <div className="mb-1.5 flex flex-wrap items-center gap-2">
        <span className="text-caption font-medium text-slate-200">{data?.name || moduleId}</span>
        <span className="font-mono text-micro text-slate-500">{moduleId}</span>
        {data?.status && <span className="text-micro text-slate-400">状态 {data.status}</span>}
        <div className="ml-auto flex items-center gap-1">
          <Button type="button" variant="default" size="xs" onClick={() => void load()} disabled={loading} aria-label={'刷新模块详情 ' + moduleId}
            hint="只重新拉取本模块的状态 / 指标 / 动作清单（只读）；不会执行任何动作。">
            {busy === 'load' ? <Loader2 size={10} className="animate-spin" /> : <RefreshCw size={10} />} 刷新
          </Button>
          <Button type="button" variant="default" size="xs" onClick={onClose} aria-label={'关闭模块详情 ' + moduleId}
            hint="收起这个模块的详情面板；不改变模块状态，也不会撤销已执行的动作。">
            <X size={10} /> 关闭
          </Button>
        </div>
      </div>

      {err && <Notice tone="danger" size="sm" className="mb-1.5 text-micro">{err}</Notice>}
      {msg && <Notice tone="success" size="sm" className="mb-1.5 text-micro">{msg}</Notice>}

      {data?.description && <div className="mb-1.5 text-caption text-slate-400">{data.description}</div>}
      {data?.status_detail && (
        <div className="mb-1.5 flex items-center gap-1 text-micro text-amber-300">
          <AlertTriangle size={10} /> {data.status_detail}
        </div>
      )}

      {data?.metrics && Object.keys(data.metrics).length > 0 && (
        <CodeBlock maxH={192}>{JSON.stringify(data.metrics, null, 2)}</CodeBlock>
      )}

      <div className="mt-1.5">
        <div className="mb-1 text-micro text-slate-500">可执行动作（来自后端声明的动作清单）</div>
        <div className="flex flex-wrap items-center gap-1">
          {actions.map((a) => {
            const key = String(a.action ?? '')
            if (!key) return null
            return (
              <Button
                key={key}
                type="button"
                variant={a.danger ? 'danger-outline' : 'default'}
                size="xs"
                onClick={() => setPending(pending === key ? '' : key)}
                disabled={loading}
                aria-label={'执行动作 ' + key}
                hint={actionHint(a)}
              >
                <Play size={10} /> {a.label || key}
              </Button>
            )
          })}
          {actions.length === 0 && <span className="text-micro text-slate-600">该节点未声明可执行动作。</span>}
        </div>
      </div>

      {pending && (
        <div className="mt-1.5 flex flex-wrap items-center gap-1.5 rounded-sm border border-amber-900/50 bg-amber-500/5 px-2 py-1.5">
          <span className="text-micro text-amber-300">执行 {pending} 会写入审计；请确认，并可选填原因。</span>
          <Input
            size="sm" className="w-56"
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            placeholder="原因（写入审计）"
            aria-label="动作原因"
          />
          <Button type="button" variant="danger-outline" size="xs" onClick={() => void run(pending)} disabled={loading} aria-label={'确认执行动作 ' + pending}
            hint="立即执行刚才选中的动作并写入审计；点击后不再二次确认，结果会显示在下方。">
            {busy === 'action:' + pending ? <Loader2 size={10} className="animate-spin" /> : null} 确认执行
          </Button>
          <Button type="button" variant="default" size="xs" onClick={() => setPending('')}>取消</Button>
        </div>
      )}

      {result && <CodeBlock maxH={192} className="mt-1.5">{JSON.stringify(result, null, 2)}</CodeBlock>}

      {(data?.recent_actions ?? []).length > 0 && (
        <div className="mt-1.5">
          <div className="mb-1 text-micro text-slate-500">近期审计（最近 10 条）</div>
          <CodeBlock maxH={192}>{JSON.stringify(data?.recent_actions, null, 2)}</CodeBlock>
        </div>
      )}
    </div>
  )
}
