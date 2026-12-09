/**
 * 引擎 —— 心跳监测 / 定时任务 / 执行历史 三 Tab 合一（2026-10-17 IA）
 *
 * 【为什么合并】心跳是「观测产出」，定时任务是「调度配置」，执行历史是两者的交集。
 * 三者同属「引擎」域，分开挂三个导航项只是把同一件事拆成三处找；
 * 合成一页后：默认落在只读的心跳视图，**所有写操作（启停/改时刻）只在「定时任务」Tab 内**。
 *
 * 【旧深链】`?panel=engine/heartbeat` / `?panel=engine/scheduler` 经
 * LEGACY_NAV_KEY_MAP 归一为 `engine`；本组件再读一次原始 hash 决定初始 Tab。
 */
import { lazy, Suspense, useEffect, useState } from 'react'
import { Activity, HeartPulse, CalendarClock, History as HistoryIcon, ListChecks, Settings2, SlidersHorizontal } from 'lucide-react'

import { Badge, Card, DataTable, ErrorBox, Loading, PageTabsHeader, Tabs } from '../components/ui'
import { SCHEDULER_HISTORY } from '@/api/endpoints'
import { authHeader } from '@/lib/apiToken'
import { BOOT_PANEL } from '@/workbench/hubNav'

const HeartbeatPanel = lazy(() => import('./heartbeat'))
const SchedulerPanel = lazy(() => import('./scheduler'))
const TaskQueuePanel = lazy(() => import('./tasks'))
const OrchestrationPanel = lazy(() => import('./orchestration'))
// 【2026-11-21 导航重组】开关中心（原独立叶子 governance/settings）并入本页最后一个 Tab
const SettingsPanel = lazy(() => import('../governance/settings').then((m) => ({ default: m.SettingsPanel })))

type Tab = 'heartbeat' | 'scheduler' | 'history' | 'tasks' | 'orchestration' | 'settings'

/** 每个 Tab 的小标题（统一 11px caption，由 PageTabsHeader 渲染；不再各 Tab 自己写 12/14px） */
const TAB_HINT: Record<Tab, string> = {
  heartbeat: '默认打开（只读）',
  scheduler: '启停与改时刻只在这里',
  history: '最近的调度执行记录',
  tasks: '后台任务（DAG）',
  orchestration: '语义层热更 / 规划引擎运行期开关',
  settings: '开关中心：登记表全量 + 生效来源 + 风险分级（2026-11-21 并入）',
}

const TABS: Array<{ key: Tab; label: string; icon: typeof HeartPulse }> = [
  { key: 'heartbeat', label: '心跳监测', icon: HeartPulse },
  { key: 'scheduler', label: '定时任务', icon: CalendarClock },
  { key: 'history', label: '执行历史', icon: HistoryIcon },
  { key: 'tasks', label: '任务队列', icon: ListChecks },
  { key: 'orchestration', label: '语义与规划', icon: Settings2 },
  // 【2026-11-21 导航重组】原独立叶子 governance/settings（开关中心）并入本页：
  // 与「定时任务 / 编排」同属"改系统行为"，且都是低频高危配置；同页免去跨桶跳转。
  { key: 'settings', label: '开关中心', icon: SlidersHorizontal },
]

interface HistoryRow {
  name?: string
  status?: string
  start_time?: string
  duration_ms?: number
  error?: string
  task_id?: string
  [k: string]: unknown
}

/**
 * 初始 Tab：优先用**启动瞬间**的 panel（BOOT_PANEL）。
 *
 * 【为什么不能用当前 hash】导航层会把 `engine/scheduler` 归一成 `engine` 并同步地址栏，
 * 本组件是懒加载的，挂载时原始 hash 往往已被改写 ⇒ 旧深链会丢掉 Tab 意图。
 */
export function engineInitialTab(panel: string): Tab {
  if (panel === 'governance/settings') return 'settings'
  return panel === 'engine/scheduler' ? 'scheduler' : 'heartbeat'
}

/**
 * 初始 Tab（纯函数，便于单测）：**当前 hash 的原始 panel 优先**，没有再退回启动快照。
 *
 * 【为什么不是只看 BOOT_PANEL】BOOT_PANEL 是"启动瞬间"的 panel；页内跳转（例如带走页
 * 「每日备份 · 修改」）发生在启动之后，此时 BOOT_PANEL 还是旧页面 ⇒ 会落到心跳 Tab。
 * 运行期深链会把原始 `panel=governance/settings` 留在 hash 里（导航层已归一成 engine，
 * 见 hubHref 的 rawKey），所以这里先读它。
 */
export function engineBootTab(hash: string, bootPanel: string = BOOT_PANEL): Tab {
  let panel = ''
  try {
    const raw = String(hash || '')
    const q = raw.includes('?') ? raw.slice(raw.indexOf('?') + 1) : ''
    panel = new URLSearchParams(q).get('panel') || ''
  } catch {
    panel = ''
  }
  // 【2026-11-21】开关中心并入本页：旧叶子 ?panel=governance/settings 落到「开关中心」Tab
  return engineInitialTab(panel || bootPanel)
}

function initialTab(): Tab {
  return engineBootTab(typeof window !== 'undefined' ? window.location.hash : '')
}

export default function EngineHub() {
  const [tab, setTab] = useState<Tab>(initialTab)
  const [history, setHistory] = useState<HistoryRow[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    if (tab !== 'history') return
    setLoading(true)
    setError('')
    // 【为什么不走 getEnvelope】/api/scheduler/history 尚未迁移到统一信封，
    // 显式解析会直接抛 EnvelopeError。这里按原始形状取，并容忍将来迁移成 {data:{history}}。
    fetch(SCHEDULER_HISTORY, { headers: authHeader() })
      .then((res) => {
        if (!res.ok) throw new Error('HTTP ' + res.status)
        return res.json()
      })
      .then((body: unknown) => {
        const b = body as { history?: HistoryRow[]; data?: { history?: HistoryRow[] } }
        const list = Array.isArray(b?.history) ? b.history
          : Array.isArray(b?.data?.history) ? b.data.history : []
        setHistory(list)
      })
      .catch((e) => setError(String(e)))
      .finally(() => setLoading(false))
  }, [tab])

  return (
    <div>
      {/* 【2026-11-19】标题回到 Tab 条上面（此前 Tab 条就是页头，压根没有「引擎」标题）；
          各 Tab 的小标题统一走 PageTabsHeader 的 11px caption，内容里的区块标题统一 h2 14。 */}
      <PageTabsHeader
        icon={<Activity size={14} className="text-primary" />}
        title="调度与开关"
        hint={TAB_HINT[tab]}
        tabs={(
          <Tabs
            variant="segmented"
            size="sm"
            value={tab}
            onChange={(v) => setTab(v as typeof tab)}
            items={TABS.map((t) => {
              const Icon = t.icon
              return { value: t.key, label: <><Icon size={12} /> {t.label}</> }
            })}
          />
        )}
      />

      {tab === 'history' ? (
        <div className="p-6">
          {error && <div className="mb-4"><ErrorBox message={error} /></div>}
          {loading ? <Loading /> : (
            <Card>
              <DataTable
                data={history}
                keyField="start_time"
                columns={[
                  {
                    key: 'start_time', title: '时间',
                    render: (r) => <span className="font-mono text-xs text-slate-400">{String(r.start_time ?? '-')}</span>,
                  },
                  { key: 'name', title: '任务', render: (r) => <span className="text-slate-200">{String(r.name ?? '-')}</span> },
                  {
                    key: 'status', title: '状态',
                    render: (r) => (
                      <Badge color={r.status === 'success' ? 'green' : r.status === 'error' ? 'red' : 'slate'}>
                        {String(r.status ?? '-')}
                      </Badge>
                    ),
                  },
                  {
                    key: 'duration_ms', title: '耗时',
                    render: (r) => <span className="font-mono text-xs text-slate-400">{r.duration_ms == null ? '-' : String(r.duration_ms) + ' ms'}</span>,
                  },
                  {
                    key: 'error', title: '错误',
                    render: (r) => (
                      <span className="text-xs text-red-400">{r.error ? String(r.error).slice(0, 80) : '-'}</span>
                    ),
                  },
                ]}
              />
            </Card>
          )}
        </div>
      ) : tab === 'tasks' ? (
        <Suspense fallback={<Loading />}>
          <TaskQueuePanel />
        </Suspense>
      ) : tab === 'orchestration' ? (
        <Suspense fallback={<Loading />}>
          <OrchestrationPanel />
        </Suspense>
      ) : tab === 'settings' ? (
        <Suspense fallback={<Loading />}>
          <SettingsPanel />
        </Suspense>
      ) : (
        <Suspense fallback={<Loading />}>
          {tab === 'heartbeat' ? <HeartbeatPanel /> : <SchedulerPanel />}
        </Suspense>
      )}
    </div>
  )
}
