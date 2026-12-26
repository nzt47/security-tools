/**
 * 业务看板 + 系统仪表盘 —— 运营指标与质量/记忆/追踪（10 条端点）
 * ------------------------------------------------------------------
 *   业务指标   /api/business/dashboard|definitions|health|metrics/<name>|prometheus
 *   系统仪表盘 /api/dashboard/health|memory|quality|traces|traces/<id>
 *
 * 【为什么并成一页两 Tab】两者都在回答"系统现在怎么样"，但口径不同：
 * 业务指标看的是**产品面**（交互/任务/知识/扩展的计数与价值），
 * 系统仪表盘看的是**运行面**（服务健康、记忆命中率、评审分数分布、追踪）。
 * 分开 Tab 是为了让"我看的是哪一种数"在一眼之内确定。
 *
 * 【prometheus 为什么不走 hubGet】它返回 text/plain 的抓取格式，不是 JSON；
 * 解析失败会被误读成"接口坏了"。故做成下载链接（浏览器直接取）。
 */
import { useCallback, useEffect, useState } from 'react'
import {
  Activity, BarChart3, BookOpen, ExternalLink, Gauge, Loader2, RefreshCw, Search, Server,
} from 'lucide-react'
import { Button, CodeBlock, ErrorBox, hubGet, Input, PageTabsHeader, Select, Tabs, useRevealOnChange } from '../components/ui'
import BoardsHelp from '@/components/BoardsHelp'
import {
  BUSINESS_DASHBOARD,
  BUSINESS_DEFINITIONS,
  BUSINESS_HEALTH,
  BUSINESS_PROMETHEUS,
  DASHBOARD_HEALTH,
  DASHBOARD_MEMORY,
  DASHBOARD_QUALITY,
  DASHBOARD_TRACES,
  businessMetric,
  dashboardTrace,
} from '@/api/endpoints'

const BTN = 'inline-flex items-center gap-1 rounded-md border border-slate-700 px-2 py-1 text-caption text-slate-300 transition-colors hover:bg-slate-800 hover:text-slate-200 disabled:cursor-not-allowed disabled:opacity-50'
const INPUT = 'rounded-md border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-slate-200 outline-hidden focus:border-cyan-600'

interface MetricDef {
  name?: string
  category?: string
  description?: string
  unit?: string
  aggregation?: string
  metric_type?: string
  business_value?: string
}
interface MetricVal {
  data?: Record<string, unknown> | number
  description?: string
  unit?: string
  business_value?: string
}
interface TraceRow { trace_id?: string; name?: string; duration_ms?: number; status?: string }

type Tab = 'business' | 'dashboard'

export default function BusinessBoard() {
  const [tab, setTab] = useState<Tab>('business')
  const [busy, setBusy] = useState('')
  const [err, setErr] = useState('')
  // 【2026-12-05】联机帮助：两个页签看的是两种数，页头给入口（与治理看板同一组件、不同内容）。
  const [helpOpen, setHelpOpen] = useState(false)

  const [bizDashboard, setBizDashboard] = useState<Record<string, Record<string, MetricVal>> | null>(null)
  const [defs, setDefs] = useState<MetricDef[]>([])
  const [cats, setCats] = useState<Record<string, number>>({})
  const [bizHealth, setBizHealth] = useState<Record<string, unknown> | null>(null)
  const [metricName, setMetricName] = useState('')
  const [metricDetail, setMetricDetail] = useState<Record<string, unknown> | null>(null)
  const [catFilter, setCatFilter] = useState('')

  const [svcHealth, setSvcHealth] = useState<Record<string, unknown> | null>(null)
  const [quality, setQuality] = useState<Record<string, unknown> | null>(null)
  const [mem, setMem] = useState<Record<string, unknown> | null>(null)
  const [traces, setTraces] = useState<TraceRow[]>([])
  const [traceId, setTraceId] = useState('')
  const [traceDetail, setTraceDetail] = useState<Record<string, unknown> | null>(null)
  // 详情/查询结果出现时滚到可见（点出来的东西不能落在视口外）
  const metricRef = useRevealOnChange<HTMLDivElement>(Boolean(metricDetail))
  const traceRef = useRevealOnChange<HTMLDivElement>(Boolean(traceDetail))

  const fail = (label: string, e: unknown) => setErr(label + '：' + (e instanceof Error ? e.message : String(e)))

  const loadBusiness = useCallback(async () => {
    setBusy('business'); setErr('')
    try {
      const [dash, dfn, hl] = await Promise.allSettled([
        hubGet<Record<string, Record<string, MetricVal>>>(BUSINESS_DASHBOARD),
        hubGet<{ definitions?: MetricDef[]; categories?: Record<string, number> }>(BUSINESS_DEFINITIONS),
        hubGet<Record<string, unknown>>(BUSINESS_HEALTH),
      ])
      if (dash.status === 'fulfilled') setBizDashboard(dash.value)
      if (dfn.status === 'fulfilled') {
        setDefs(dfn.value?.definitions ?? [])
        setCats(dfn.value?.categories ?? {})
      }
      if (hl.status === 'fulfilled') setBizHealth(hl.value)
    } catch (e) { fail('读取业务指标失败', e) } finally { setBusy('') }
  }, [])

  const loadDashboard = useCallback(async () => {
    setBusy('dashboard'); setErr('')
    try {
      const [h, q, m, t] = await Promise.allSettled([
        hubGet<Record<string, unknown>>(DASHBOARD_HEALTH),
        hubGet<Record<string, unknown>>(DASHBOARD_QUALITY),
        hubGet<Record<string, unknown>>(DASHBOARD_MEMORY),
        hubGet<{ traces?: TraceRow[] }>(DASHBOARD_TRACES + '?limit=20'),
      ])
      if (h.status === 'fulfilled') setSvcHealth(h.value)
      if (q.status === 'fulfilled') setQuality(q.value)
      if (m.status === 'fulfilled') setMem(m.value)
      if (t.status === 'fulfilled') setTraces(t.value?.traces ?? [])
    } catch (e) { fail('读取系统仪表盘失败', e) } finally { setBusy('') }
  }, [])

  const loadMetric = async () => {
    if (!metricName.trim()) return
    setBusy('metric'); setErr(''); setMetricDetail(null)
    try {
      const r = await hubGet<Record<string, unknown>>(businessMetric(metricName.trim()))
      setMetricDetail(r)
    } catch (e) { fail('读取指标详情失败', e) } finally { setBusy('') }
  }

  const loadTrace = async () => {
    if (!traceId.trim()) return
    setBusy('trace'); setErr(''); setTraceDetail(null)
    try {
      const r = await hubGet<Record<string, unknown>>(dashboardTrace(traceId.trim()))
      setTraceDetail(r)
    } catch (e) { fail('读取追踪详情失败', e) } finally { setBusy('') }
  }

  useEffect(() => { void loadBusiness(); void loadDashboard() }, [loadBusiness, loadDashboard])

  const loading = busy !== ''
  const bizCats = Object.keys(bizDashboard ?? {})

  return (
    <div className="flex h-full min-h-0 flex-col">
      {/* 【2026-11-21 统一】原为「紧凑行内标题 + 独立 tab 行」（标题无内边距、页签另起一行）
          ⇒ 与「工具/记忆/分身」等叶子页的 PageTabsHeader 位置/字号不一致。统一页头原语 + folder 页签族。 */}
      <PageTabsHeader
        icon={<BarChart3 size={14} className="text-primary" />}
        title="业务看板"
        hint="业务指标（产品面）与系统仪表盘（运行面）"
        actions={(
          <>
            <Button type="button" variant="default" size="xs" onClick={() => setHelpOpen(true)}
              hint="打开使用手册：两个页签分别看什么、和另外两个仪表盘的区别">
              <BookOpen size={11} /> 帮助
            </Button>
            <a href={BUSINESS_PROMETHEUS} target="_blank" rel="noreferrer" className={BTN} aria-label="导出 Prometheus 指标">
              <ExternalLink size={11} /> Prometheus
            </a>
            <Button type="button" variant="default" size="xs" onClick={() => { void loadBusiness(); void loadDashboard() }} disabled={loading} aria-label="刷新业务看板">
              {loading ? <Loader2 size={11} className="animate-spin" /> : <RefreshCw size={11} />} 刷新
            </Button>
          </>
        )}
        tabs={(
          <Tabs
            variant="folder"
            className="-mb-px"
            size="sm"
            value={tab}
            onChange={(v) => setTab(v as typeof tab)}
            items={([['business', '业务指标'], ['dashboard', '系统仪表盘']] as const).map(([id, label]) => ({ value: id, label }))}
          />
        )}
      />

      <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">

      {err && <ErrorBox message={err} />}

      {tab === 'dashboard' && (
        <div className="mb-2 rounded-md border border-slate-800 bg-slate-900/40 px-2 py-1.5 text-micro text-slate-500" data-testid="dashboard-scope-note">
          运行面口径：服务健康（/api/dashboard/health）· 记忆命中率 · 评审分数分布 · 追踪。
          与「全景看板 · 健康仪表盘」的 L1~L5 探针、「系统管理 · 仪表盘」的用户/角色/审计计数都不是同一份数据。
        </div>
      )}

      {tab === 'business' && (
        <div className="space-y-2">
          <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-4">
            {[
              ['业务健康分', bizHealth?.health_score],
              ['状态', bizHealth?.status],
              ['指标定义', defs.length],
              ['指标分类', Object.keys(cats).length],
            ].map(([k, v]) => (
              <div key={String(k)} className="rounded-sm border border-slate-800 bg-slate-900/50 px-2 py-1.5">
                <div className="text-micro text-slate-500">{String(k)}</div>
                <div className="font-mono text-body-lg text-cyan-300">{String(v ?? '—')}</div>
              </div>
            ))}
          </div>

          <div className="rounded-lg border border-slate-800 bg-slate-900/50 p-3">
            <div className="mb-2 flex flex-wrap items-center gap-2 text-caption text-slate-400">
              <Gauge size={11} className="text-cyan-400" /> 指标定义（{defs.length}）
              <Select
                size="sm"
                value={catFilter}
                onChange={(v) => setCatFilter(v)}
                aria-label="指标分类筛选"
                placeholder="全部分类"
                placeholderOptionDisabled={false}
                options={Object.keys(cats).map((c) => ({ label: c + '（' + cats[c] + '）', value: c }))}
              />
              {Object.keys(bizCats).length > 0 && (
                <span className="text-micro text-slate-600">在线分组：{bizCats.join(' / ')}</span>
              )}
            </div>
            <div className="max-h-72 overflow-y-auto">
              <table className="w-full text-left text-caption">
                <thead className="text-micro text-slate-500">
                  <tr>
                    <th className="px-1 py-1">指标</th>
                    <th className="px-1 py-1">分类</th>
                    <th className="px-1 py-1">类型</th>
                    <th className="px-1 py-1">单位</th>
                    <th className="px-1 py-1">说明</th>
                  </tr>
                </thead>
                <tbody>
                  {defs.filter((d) => !catFilter || d.category === catFilter).map((d, i) => (
                    <tr key={(d.name ?? '') + i} className="border-t border-slate-800/60 hover:bg-slate-800/30">
                      <td className="px-1 py-1">
                        <Button type="button" onClick={() => setMetricName(d.name ?? '')} variant="accent" size="xs" hint="按该指标筛选并查看治理详情；只读">
                          {d.name ?? ''}
                        </Button>
                      </td>
                      <td className="px-1 py-1 text-slate-400">{d.category ?? ''}</td>
                      <td className="px-1 py-1 text-slate-500">{d.metric_type ?? ''}</td>
                      <td className="px-1 py-1 text-slate-500">{d.unit ?? ''}</td>
                      <td className="px-1 py-1 text-slate-500">{d.business_value ?? d.description ?? ''}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="rounded-lg border border-slate-800 bg-slate-900/50 p-3">
            <div className="mb-2 flex flex-wrap items-center gap-2 text-caption text-slate-400">
              <Search size={11} className="text-cyan-400" /> 单个指标详情
              <Input size="sm" className="w-72" value={metricName} onChange={(e) => setMetricName(e.target.value)} placeholder="指标名，如 yunshu_interaction_total" aria-label="指标名" />
              <Button type="button" variant="default" size="xs" onClick={() => void loadMetric()} disabled={loading || metricName.trim() === ''} aria-label="查询指标详情">
                {busy === 'metric' ? <Loader2 size={11} className="animate-spin" /> : null} 查询
              </Button>
            </div>
            {/* 【2026-12-01】查询结果是"点了才出现"的：出现时滚到可见，避免落在视口外像没反应。 */}
          <div ref={metricRef}>
            {metricDetail && <CodeBlock maxH={224}>{JSON.stringify(metricDetail, null, 2)}</CodeBlock>}
          </div>
          </div>

          {bizHealth && (
            <div className="rounded-lg border border-slate-800 bg-slate-900/50 p-3">
              <div className="mb-1 text-caption text-slate-400">业务指标健康检查</div>
              <CodeBlock maxH={224}>{JSON.stringify(bizHealth, null, 2)}</CodeBlock>
            </div>
          )}
        </div>
      )}

      {tab === 'dashboard' && (
        <div className="space-y-2">
          <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-4">
            {[
              ['服务状态', svcHealth?.status],
              ['评审均分', (quality as { critic_scores?: { average_score?: number } })?.critic_scores?.average_score],
              ['评审样本', (quality as { critic_scores?: { total_evaluations?: number } })?.critic_scores?.total_evaluations],
              ['追踪数', traces.length],
            ].map(([k, v]) => (
              <div key={String(k)} className="rounded-sm border border-slate-800 bg-slate-900/50 px-2 py-1.5">
                <div className="text-micro text-slate-500">{String(k)}</div>
                <div className="truncate font-mono text-body-lg text-cyan-300">{String(v ?? '—')}</div>
              </div>
            ))}
          </div>

          <div className="rounded-lg border border-slate-800 bg-slate-900/50 p-3">
            <div className="mb-1 flex items-center gap-2 text-caption text-slate-400">
              <Activity size={11} className="text-cyan-400" /> 服务健康
            </div>
            <CodeBlock maxH={224}>{JSON.stringify(svcHealth ?? {}, null, 2)}</CodeBlock>
          </div>

          <div className="rounded-lg border border-slate-800 bg-slate-900/50 p-3">
            <div className="mb-1 flex items-center gap-2 text-caption text-slate-400">
              <Gauge size={11} className="text-cyan-400" /> 质量监控（评审分数分布与趋势）
            </div>
            <CodeBlock maxH={224}>{JSON.stringify(quality ?? {}, null, 2)}</CodeBlock>
          </div>

          <div className="rounded-lg border border-slate-800 bg-slate-900/50 p-3">
            <div className="mb-1 flex items-center gap-2 text-caption text-slate-400">
              <Server size={11} className="text-cyan-400" /> 记忆使用（命中率与分布）
            </div>
            <CodeBlock maxH={224}>{JSON.stringify(mem ?? {}, null, 2)}</CodeBlock>
          </div>

          <div className="rounded-lg border border-slate-800 bg-slate-900/50 p-3">
            <div className="mb-1 flex items-center gap-2 text-caption text-slate-400">
              <Search size={11} className="text-cyan-400" /> 追踪（{traces.length}）
            </div>
            <div className="mb-1 flex flex-wrap items-center gap-2">
              <Input size="sm" className="w-72" value={traceId} onChange={(e) => setTraceId(e.target.value)} placeholder="trace_id" aria-label="仪表盘追踪 id" />
              <Button type="button" variant="default" size="xs" onClick={() => void loadTrace()} disabled={loading || traceId.trim() === ''} aria-label="查询仪表盘追踪详情">
                {busy === 'trace' ? <Loader2 size={11} className="animate-spin" /> : null} 详情
              </Button>
            </div>
            {traces.length > 0 && (
              <div className="flex flex-col gap-1">
                {traces.slice(0, 8).map((t, i) => (
                  <Button key={(t.trace_id ?? '') + i} type="button" onClick={() => setTraceId(t.trace_id ?? '')} variant="default" size="xs" hint="查看这条 trace 的调用详情；只读">
                    <span className="font-mono text-micro text-cyan-300">{t.trace_id ?? ''}</span>
                    <span className="text-slate-400">{t.name ?? ''}</span>
                    <span className="ml-auto font-mono text-micro text-slate-500">{Math.round(t.duration_ms ?? 0)}ms</span>
                  </Button>
                ))}
              </div>
            )}
            <div ref={traceRef}>
          {traceDetail && <CodeBlock maxH={224} className="mt-1">{JSON.stringify(traceDetail, null, 2)}</CodeBlock>}
        </div>
          </div>
        </div>
      )}
      </div>
      <BoardsHelp open={helpOpen} onClose={() => setHelpOpen(false)} board="business" />
    </div>
  )
}
