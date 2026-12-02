/**
 * AlarmSourcesPanel —— 消息中心「来源」开关（2026-12-02 A 档四类 + 2026-12-03 B 档四类）
 * ------------------------------------------------------------------
 * 平台来源（A 档：自主运行通知 / 后台任务失败 / 零 token 维护作业 / P5 每日报告；
 * B 档：审批待办 / 反馈待处理 / 子代理运行失败 / 上下文压缩失败）在此之前只能靠人翻日志；
 * 接进报警器台账后，这里给**每个 kind 一个开关 + 一个最小严重度**（清单来自后端 describe）。
 *
 * 【为什么不放在 src/pages/**】reports/ui_reachability.json 按页面文件集派生，
 * 多一个 .tsx 就漂移（口径 §11：组件放 src/components/）。
 * 【为什么改完立即保存】这是"少打扰/多看见"的偏好，不是长表单；每次改动各自落盘，
 * 失败就把错误如实显示出来（不吞成"已保存"）。
 */
import { useCallback, useEffect, useState } from 'react'
import { Card, Select, Switch, SectionTitle } from '@/components/ui'
import { ALARMS_SOURCES } from '@/api/endpoints'
import { hubGet, hubPost } from '@/pages/hub/components/ui'

/** 来源（后端 describe() 的形状；label/description 都从后端来，前端不维护文案表） */
interface AlarmSource {
  id: string
  label: string
  description: string
  enabled: boolean
  min_severity: string
  default_min_severity?: string
}

/**
 * 取 sources 数组：报警器读面是 {code, message, data} 信封，而 hubGet 只 res.json()
 * （不拆信封）⇒ 直接读 d.sources 会恒为空、整块静默消失（2026-12-02 真机踩到）。
 * 两种形状都认，取不到就是空数组（块自己会隐藏，不报假错）。
 */
function pickSources(payload: unknown): AlarmSource[] {
  const o = payload as { sources?: AlarmSource[]; data?: { sources?: AlarmSource[] } } | null
  const arr = o?.data?.sources ?? o?.sources
  return Array.isArray(arr) ? arr : []
}

const SEVERITY_OPTIONS = [
  { value: 'info', label: '提示及以上' },
  { value: 'warning', label: '警告及以上' },
  { value: 'critical', label: '仅严重' },
]

export default function AlarmSourcesPanel() {
  const [items, setItems] = useState<AlarmSource[]>([])
  const [error, setError] = useState('')
  const [busy, setBusy] = useState('')

  const load = useCallback(async () => {
    try {
      const d = await hubGet<unknown>(ALARMS_SOURCES)
      setItems(pickSources(d))
      setError('')
    } catch (e) {
      setError(String(e))
    }
  }, [])

  useEffect(() => { void load() }, [load])

  const patch = async (id: string, body: Record<string, unknown>) => {
    setBusy(id)
    try {
      const d = await hubPost<unknown>(ALARMS_SOURCES, { [id]: body })
      const next = pickSources(d)
      if (next.length > 0) setItems(next)
      setError('')
    } catch (e) {
      setError(String(e))
      void load()   // 写失败就以服务端为准回读（不留在"看起来改了"的状态）
    } finally {
      setBusy('')
    }
  }

  if (items.length === 0 && !error) return null

  return (
    <div className="mb-4" data-testid="alarm-sources">
      <SectionTitle
        title="来源"
        description="哪些平台事件该进消息中心；低于所选严重度的不上报（裁决类动作不进消息中心）"
      />
      <Card>
        <div className="divide-y divide-border">
          {items.map((s) => (
            <div key={s.id} className="flex flex-wrap items-center gap-3 px-4 py-2.5" data-testid={'alarm-source-' + s.id}>
              <Switch
                checked={!!s.enabled}
                disabled={busy === s.id}
                onCheckedChange={(v) => void patch(s.id, { enabled: !!v })}
                label={'启用来源 ' + s.label}
              />
              <span className="min-w-[7rem] text-sm text-foreground">{s.label}</span>
              <span className="flex-1 text-xs text-muted-foreground">{s.description}</span>
              <Select
                options={SEVERITY_OPTIONS}
                value={s.min_severity}
                disabled={busy === s.id || !s.enabled}
                onChange={(v) => void patch(s.id, { min_severity: v })}
                aria-label={'最小严重度 ' + s.label}
                className="w-32"
              />
            </div>
          ))}
        </div>
      </Card>
      {error && <div className="mt-2 text-xs text-danger" data-testid="alarm-sources-error">{error}</div>}
    </div>
  )
}
