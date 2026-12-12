/**
 * 资产管理 —— 8 类资产集中管理与备份
 * 数据源：/api/assets/overview、/api/assets/<category>、/api/assets/backup、/api/assets/backup/list
 * 类别：memory/prompts/tools/skills/habits/inspires/hobbies/interactions
 *
 * 参数化（缺陷 ②）：同一组件被工作台 assets 组 8 个导航项复用，
 * 由导航 key（assets/<category>）推导的 initialCategory 决定初始分类，
 * 点击不同菜单即可渲染对应分类内容（配合 ContentPanel 的 key 重挂载）。
 */
import AssetsMigration from './MigrationPanel'
import { useEffect, useState } from 'react'
import { Archive, Database, Pencil, Plus, Trash2 } from 'lucide-react'
import { Badge, Button, Card, DataTable, ErrorBox, hubDelete, hubGet, hubPost, hubPut, Loading, PageHeader, RowButton, Textarea } from '../components/ui'
import {
  ASSETS_OVERVIEW,
  ASSETS_BACKUP,
  ASSETS_BACKUP_LIST,
  assetsByCategory,
  assetById,
} from '@/api/endpoints';

const CATEGORIES = [
  { key: 'memory', label: '记忆数据', icon: '🧠' },
  { key: 'prompts', label: '提示词库', icon: '📝' },
  { key: 'tools', label: '工具资源', icon: '🛠' },
  { key: 'skills', label: '技能与工作流', icon: '🔧' },
  { key: 'habits', label: '用户习惯', icon: '📌' },
  { key: 'inspires', label: '灵感想法', icon: '💡' },
  { key: 'hobbies', label: '爱好创造', icon: '🎨' },
  { key: 'interactions', label: '交互记忆', icon: '💬' },
]

interface AssetItem {
  id: string
  title?: string
  name?: string
  description?: string
  created_at?: string
  /** system = 来自真实子系统（只读）；local/缺省 = 本地账本条目（可删） */
  source?: string
  [k: string]: unknown
}

interface BackupItem {
  id?: string
  backup_id?: string
  created_at?: string
  size?: number
  [k: string]: unknown
}

/** `/api/assets/overview` 的业务载荷（后端：`{ok, overview}`）。
 *
 * 【为什么写成类型而不是继续用 pickObj 猜】`pickObj(r) ?? (r as ...)` 会把
 * "取不到"变成静默的 `{}`，页面显示 0 而没有任何错误。显式取值则一眼可见。
 */
interface AssetsOverview {
  ok?: boolean
  overview?: Record<string, number>
  /** 记忆「两栏真源」（后端 2026-12-12 起与 overview 一起给；缺省 = 老后端） */
  memory_truth?: MemoryTruth
}

/** 一栏真源：count 为 null = **取不到**（页面显示「—」），不是 0。 */
interface MemoryTruthColumn {
  count?: number | null
  /** 仅长期记忆栏：向量库条数（另一处来源） */
  vector_count?: number | null
  source?: string
  basis?: string
  note?: string
}

/** 记忆真源（方案 C：两栏分开列，各自标口径与来源） */
interface MemoryTruth {
  buffer?: MemoryTruthColumn
  long_term?: MemoryTruthColumn
  legacy_json?: MemoryTruthColumn
}

/** 数字或「—」：null/undefined 表示**读不到**，不要折算成 0（否则像是"记忆丢了"）。 */
function numOrDash(v?: number | null): string {
  return typeof v === 'number' ? String(v) : '—'
}

/** `GET /api/assets/<category>` 的业务载荷（后端：`{ok, items, count, category}`）。 */
interface AssetsList {
  ok?: boolean
  items?: AssetItem[]
  count?: number
  /** 真实总数：非文件型可能大于上屏条数 count（服务端按上限截断） */
  total?: number
  category?: string
}

/** `GET /api/assets/backup/list` 的业务载荷（后端：`{ok, backups, count}`）。 */
interface AssetsBackupList {
  ok?: boolean
  backups?: BackupItem[]
  count?: number
}

interface AssetsPageProps {
  /** 初始分类（默认 memory）；由工作台导航 key 推导（assets/<category>），配合重挂载切换视图 */
  initialCategory?: string
}

export default function AssetsPage({ initialCategory = 'memory' }: AssetsPageProps) {
  const [overview, setOverview] = useState<Record<string, number>>({})
  const [memoryTruth, setMemoryTruth] = useState<MemoryTruth | null>(null)
  const [active, setActive] = useState(initialCategory)
  const [items, setItems] = useState<AssetItem[]>([])
  const [total, setTotal] = useState(0)
  const [backups, setBackups] = useState<BackupItem[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [msg, setMsg] = useState('')
  // 添加/编辑共用一个草稿区：编辑时把条目内容灌进来，保存走 PUT（本地账本才可改）
  const [draft, setDraft] = useState('')
  const [editing, setEditing] = useState<AssetItem | null>(null)

  const loadOverview = () => {
    hubGet<AssetsOverview>(ASSETS_OVERVIEW).then((r) => {
      // 兼容旧形态（未装信封时后端直接把 overview 摊在顶层），但**不再靠猜**：
      // 两个候选键都显式写出，取不到就是空对象（与迁移前行为一致）。
      const ov = r?.overview ?? (r as unknown as Record<string, number>)
      setOverview(ov ?? {})
      // 记忆两栏真源：老后端没有这个键 ⇒ null（页面显示「—」而不是假装 0）
      setMemoryTruth(r?.memory_truth ?? null)
    }).catch(() => {})
  }

  const loadList = (cat: string) => {
    setLoading(true)
    hubGet<AssetsList>(assetsByCategory(cat)).then((r) => {
      const list = r?.items ?? []
      setItems(list)
      setTotal(r?.total ?? list.length)
      setLoading(false)
    }).catch((e) => { setError(String(e)); setLoading(false) })
  }

  const loadBackups = () => {
    hubGet<AssetsBackupList>(ASSETS_BACKUP_LIST).then((r) => {
      setBackups(r?.backups ?? [])
    }).catch(() => {})
  }

  useEffect(() => {
    loadOverview()
    loadList(active)
    loadBackups()
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 初载一次；tab 切换由 switchCat 刷新
  }, [])

  const switchCat = (cat: string) => {
    setActive(cat)
    // 切类别时放弃未保存的编辑，避免"改了 A 类却存到 B 类"
    setEditing(null)
    setDraft('')
    loadList(cat)
  }

  const startEdit = (item: AssetItem) => {
    setEditing(item)
    setDraft(String(item.title ?? item.name ?? ''))
    setError('')
  }

  const cancelEdit = () => {
    setEditing(null)
    setDraft('')
  }

  // 一个入口两种动作：编辑态 ⇒ PUT 同一条目；否则 ⇒ POST 新增。
  // 用 Ctrl+Enter / ⌘+Enter 保存（多行文本里回车仍然是换行，不能抢）。
  const submit = async () => {
    const text = draft.trim()
    if (!text) return
    try {
      if (editing) {
        await hubPut(assetById(active, String(editing.id)), { title: text })
        cancelEdit()
      } else {
        await hubPost(assetsByCategory(active), { title: text })
        setDraft('')
      }
      loadList(active)
      loadOverview()
    } catch (e) { setError(String(e)) }
  }

  const delItem = async (id: string) => {
    try {
      // 【修真实缺陷】原先是 `POST /api/assets/<cat>/<id>/delete` ——
      // 后端只注册了 `DELETE /api/assets/<cat>/<id>`，该路径**根本不存在**（实测 404）。
      // 这条缺陷此前被 contract_diff 的 "/assets/" 过滤挡住，对拍与 stray 门禁都看不见它。
      await hubDelete(assetById(active, id))
      loadList(active)
      loadOverview()
    } catch (e) { setError(String(e)) }
  }

  const backup = async () => {
    try {
      // 【修真实缺陷】`hubPost` 对**空 body 刻意不设 Content-Type**（见 ui.tsx 注释），
      // 而后端 `api_assets_backup` 直接 `request.get_json() or {}` ⇒ 抛 415，
      // 又被它的 `except Exception` 吞成 **500**（实测）。显式传 `{}` 即带上 JSON 头。
      const r = await hubPost(ASSETS_BACKUP, {})
      setMsg(`备份完成：${JSON.stringify(r).slice(0, 100)}`)
      loadBackups()
    } catch (e) { setError(String(e)) }
  }

  const activeCat = CATEGORIES.find((c) => c.key === active)

  return (
    <div className="p-6">
      <PageHeader
        icon={<Database size={14} className="text-primary" />}
        title="资产管理"
        description="集中式管理与备份系统 —— 8 类资产"
        actions={
          <Button variant="primary" size="sm" onClick={backup}>
            <Archive size={12} /> 创建备份
          </Button>
        }
      />
      {error && <div className="mb-4"><ErrorBox message={error} /></div>}
      {msg && <div className="mb-4 rounded-lg border border-slate-800 bg-slate-900 px-4 py-2 text-sm text-cyan-400">{msg}</div>}

      {/* 类别概览 */}
      <div className="mb-4 grid grid-cols-2 gap-3 md:grid-cols-4">
        {CATEGORIES.map((c) => (
          <RowButton
            key={c.key}
            selected={active === c.key}
            onClick={() => switchCat(c.key)}
            className="rounded-xl border border-border p-3"
          >
            <div>
              <div className="text-h2">{c.icon}</div>
              <div className="mt-1 text-xs text-slate-400">{c.label}</div>
            </div>
            <span className="text-xl font-semibold text-white">{overview[c.key] ?? 0}</span>
          </RowButton>
        ))}
      </div>

      {/* 记忆真源（2026-12-12 方案 C）：两栏分开列、各自标口径与来源。
          Owner 反馈 #53：上面类别卡上的「记忆数据」是**对话缓冲**（压缩后清空重建），
          不是长期记忆库条数；这里把三处真源并排摆出来，取不到显示「—」（不折算 0）。 */}
      {active === 'memory' && (
        <Card title="记忆真源（两栏不同源）" className="mb-4">
          <div className="grid gap-3 md:grid-cols-2">
            <div className="rounded-lg border border-border bg-card p-3">
              <div className="text-caption text-muted-foreground">
                {memoryTruth?.buffer?.basis ?? '对话缓冲（messages 条数）'}
              </div>
              <div className="mt-1 text-h2 font-semibold text-foreground">{numOrDash(memoryTruth?.buffer?.count)}</div>
              <div className="mt-1 text-micro text-muted-foreground">来源：{memoryTruth?.buffer?.source ?? '—'}</div>
              <div className="text-micro text-muted-foreground">{memoryTruth?.buffer?.note ?? ''}</div>
            </div>
            <div className="rounded-lg border border-border bg-card p-3">
              <div className="text-caption text-muted-foreground">
                {memoryTruth?.long_term?.basis ?? '长期记忆（long_term 条数 / 向量条数）'}
              </div>
              <div className="mt-1 flex flex-wrap items-baseline gap-x-3 gap-y-1">
                <span className="text-h2 font-semibold text-foreground">{numOrDash(memoryTruth?.long_term?.count)}</span>
                <span className="text-caption text-muted-foreground">long_term 条</span>
                <span className="text-h2 font-semibold text-foreground">{numOrDash(memoryTruth?.long_term?.vector_count)}</span>
                <span className="text-caption text-muted-foreground">向量条</span>
              </div>
              <div className="mt-1 text-micro text-muted-foreground">来源：{memoryTruth?.long_term?.source ?? '—'}</div>
            </div>
          </div>
          <div className="mt-2 text-micro text-muted-foreground">
            旧 JSON（迁移前源，非运行时真源）：{numOrDash(memoryTruth?.legacy_json?.count)} 条 · 来源：{memoryTruth?.legacy_json?.source ?? '—'}
          </div>
        </Card>
      )}

      <div className="grid gap-4 lg:grid-cols-3">
        <div className="lg:col-span-2">
          <Card title={`${activeCat?.icon ?? ''} ${activeCat?.label ?? active}（${items.length}${total > items.length ? ` / 共 ${total}` : ''}）${active === 'memory' ? ' · 对话记忆缓冲，摘要压缩后清空重建' : ''}`}>
            {loading ? <Loading /> : (
              <>
                <DataTable
                  data={items}
                  keyField="id"
                  // 【2026-12-08】创建时间不再单占一列（"2026-12-07T18:36:12.812424" 这种长串把
                  // 「条目」挤窄、右边还要空出一列）。改成**条目块内的页脚行**：时间在左、按钮在右，
                  // 一条目一行，纵向看整齐，横向不浪费。
                  columns={[
                    { key: 'title', title: '条目', render: (r) => (
                      <div>
                        <div className="text-slate-200">{String(r.title ?? r.name ?? r.id)}</div>
                        {r.description && <div className="max-w-md truncate text-xs text-slate-500">{String(r.description)}</div>}
                        <div className="mt-1 flex items-center justify-between gap-3">
                          <span className="truncate font-mono text-micro text-slate-500" title={String(r.created_at ?? '')}>{String(r.created_at ?? '')}</span>
                          {/* 真实子系统条目只读：不给删除按钮，避免点了必然 404 */}
                          {r.source === 'system' ? (
                            <span className="shrink-0 text-micro text-slate-500" title="来自子系统，只读；请到对应页面处理">系统</span>
                          ) : (
                            <span className="flex shrink-0 gap-2">
                              <Button onClick={() => startEdit(r)} variant="accent" size="xs">
                                <Pencil size={11} /> 编辑
                              </Button>
                              <Button onClick={() => delItem(String(r.id))} variant="danger-outline" size="xs">
                                <Trash2 size={11} /> 删除
                              </Button>
                            </span>
                          )}
                        </div>
                      </div>
                    ) },
                  ]}
                />
                <div className="mt-3 space-y-2">
                  {editing && (
                    <div className="flex items-center justify-between rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-300">
                      <span>正在编辑「{String(editing.title ?? editing.name ?? editing.id)}」</span>
                      <span className="text-amber-400/80">保存后写回本地账本；子系统条目不可编辑</span>
                    </div>
                  )}
                  <div className="flex gap-2">
                    <Textarea
                      value={draft}
                      onChange={(e) => setDraft(e.target.value)}
                      onKeyDown={(e) => {
                        // 多行输入：回车保留换行，Ctrl/⌘+Enter 才提交
                        if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
                          e.preventDefault()
                          submit()
                        }
                      }}
                      rows={3}
                      placeholder={editing
                        ? '修改条目内容…（可多行，Ctrl+Enter 保存）'
                        : `添加${activeCat?.label ?? active}条目…（可多行，Ctrl+Enter 保存）`}
                      className="flex-1"
                    />
                    <div className="flex flex-col gap-2">
                      <Button variant="primary" size="md" onClick={submit}>
                        {editing ? '保存' : <><Plus size={14} /> 添加</>}
                      </Button>
                      {editing && (
                        <Button variant="ghost" size="md" onClick={cancelEdit}>取消</Button>
                      )}
                    </div>
                  </div>
                </div>
              </>
            )}
          </Card>
        </div>

        <Card title="备份记录">
          {backups.length === 0 ? (
            <div className="py-8 text-center text-sm text-slate-600">暂无备份</div>
          ) : (
            <div className="space-y-2">
              {backups.map((b) => (
                <div key={String(b.id ?? b.backup_id ?? '')} className="flex items-center justify-between rounded-lg border border-slate-800 bg-slate-900/60 px-3 py-2">
                  <div>
                    <div className="font-mono text-xs text-slate-300">{String(b.backup_id ?? b.id)}</div>
                    <div className="text-xs text-slate-500">{String(b.created_at ?? '')}</div>
                  </div>
                  {b.size != null && <Badge color="cyan">{Math.round(Number(b.size) / 1024)} KB</Badge>}
                </div>
              ))}
            </div>
          )}
        </Card>
      </div>
      <AssetsMigration />
    </div>
  )
}
