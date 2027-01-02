/**
 * 带走包：母体完整迁移 / 分身包（2026-12-05，2026-12-06 合并目录表）
 * ------------------------------------------------------------------
 * 【它补的是什么】离线包只带依赖 + 可选运行时；旧的「带走/自复制」只导出 bundle JSON。
 * 真正"把云枢带走"是两种包：full（装完等价原机）/ clone（能干活的分身包）。
 * 后端：agent/subagent/takeaway_build.py（detached、单飞、可取消）+ routes_takeaway.py。
 * 判定权威在后端（status 由 pid + 日志标记 + 产物是否存在决定），前端只展示、不自己猜。
 *
 * 【内容目录表（2026-12-05 Owner 提出；2026-12-06 合并成一张表）】
 * 目录由后端 GET /api/takeaway/catalog 下发（id / 分组 / 必须或可选 / full 与 clone 默认 /
 * 本机实测体积 / 是否含密钥），前端**不手写清单** —— 手写一份就会与后端白名单漂移。
 *
 * 两种包的**条目是同一份 24 条**，差别只在"默认勾哪些"（full 20 / clone 12）⇒ 不再画两张
 * 24 行的表（48 行、内容完全重复），改成**一张表 + 两列勾选**：
 *   · 左列勾选 = 母体完整迁移带不带，右列勾选 = 分身包带不带；
 *   · 与默认值不同时行内标「已改」（鼠标悬停看默认是带/不带）；
 *   · 底部两个构建块各自显示"已选 N 项 · 约 X"与构建/取消/下载/刷新。
 * 必须项（代码骨架/前端产物/启动配置）两列都禁用；后端仍会 409。
 *
 * 【体积是后台实测】data/lifetrace 31 万文件，后端量一次约 76s（暖 28s）；接口先回
 * size_state=pending，前端轮询到 complete（不许把"还没量"显示成 0）。
 *
 * 【下载必须走 hubDownload】/api/takeaway/<profile>/download 受 require_token 保护，
 * 浏览器 <a href download> 不带 Authorization ⇒ 必 401（口径 §21）。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Download, Info, Loader2, Package, Play, RefreshCw, Settings2, Square, X } from 'lucide-react'
import { Badge, Button, Card, Checkbox, Select, Table } from './ui'
import type { TableColumn } from './ui'
import ConfirmDialog from './ConfirmDialog'
import { ErrorBox, hubDownload, hubGet, hubPost } from '@/pages/hub/components/ui'
import TakeawayOfflineDeps, { type OfflinePackInfo } from './TakeawayOfflineDeps'
import { hubHref } from '@/workbench/hubNav'
import {
  TAKEAWAY_BACKUP_RUN,
  TAKEAWAY_BUILD,
  TAKEAWAY_CANCEL,
  TAKEAWAY_CATALOG,
  TAKEAWAY_DOWNLOAD,
  TAKEAWAY_AUTOPILOT,
  TAKEAWAY_AUTOPILOT_CANCEL,
  TAKEAWAY_AUTOPILOT_STATUS,
  TAKEAWAY_NEW_DECIDE,
  TAKEAWAY_PROFILES,
  TAKEAWAY_STATUS,
} from '@/api/endpoints'

interface ProfileMeta {
  profile: string
  label: string
  desc: string
  options: string[]
  defaults: Record<string, boolean>
}

interface BackupEntry {
  at?: string
  status?: string
  name?: string
  bytes?: number
  duration_s?: number
  files?: number
  error_code?: string
  error?: string
  verify?: { ok?: boolean; checked?: number; mismatch_count?: number; missing_count?: number }
}

/** 每日备份读面（full 的 status.backups；后端 agent/subagent/takeaway_backup.py） */
interface BackupStatus {
  enabled?: boolean
  valid?: boolean
  config_error?: string
  at?: string
  dir?: string
  keep_daily?: number
  keep_weekly?: number
  include_env?: boolean
  next_at?: string
  stale?: boolean
  running?: boolean
  last?: BackupEntry | null
  history?: BackupEntry[]
}

interface TakeawayStatus {
  ok?: boolean
  status?: string
  stage?: string
  detail?: string
  error?: string
  code?: string
  pid?: number
  artifact_name?: string
  size_bytes?: number
  /** 【2026-12-09】产物目录里 pack_manifest.json 的摘要：这个包实际装了几项、原始多大、含不含离线包。
   *  没有（老包/构建中断）就是空对象 —— 界面不显示这一段，不猜。 */
  manifest?: {
    included_count?: number
    raw_bytes?: number
    contains_offline?: boolean
    built_at?: string
  }
  options?: { items?: string[] }
  backups?: BackupStatus
}

/** 一个内容条目（后端 takeaway_catalog.py 的投影；字段只增不改） */
interface CatalogItem {
  id: string
  label: string
  group: string
  group_label: string
  source: string
  required: boolean
  default_full: boolean
  default_clone: boolean
  risk: string
  secret: boolean
  large: boolean
  notes: string
  files: number | null
  bytes: number | null
  size_text: string
  available: boolean | null
  size_state: 'ok' | 'pending' | 'stale' | string
}

interface CatalogProfile {
  items: string[]
  total_bytes: number
  total_text: string
  complete: boolean
  has_secret: boolean
}

interface CatalogDoc {
  ok?: boolean
  items?: CatalogItem[]
  groups?: { id: string; label: string }[]
  profiles?: Record<string, CatalogProfile>
  /** 后端顺带下发的可选资源：已构建离线包 + 可选分身（bundle 选择） */
  resources?: { offline_packs?: OfflinePackInfo[]; bundles?: string[] }
  measuring?: boolean
  complete?: boolean
  error?: string
  /** 【2026-12-09】「新开发之后的新增」的机读提醒（后端 routes_takeaway._takeaway_alerts）：
   *  data/ 顶层新增未归类 + 离线包依赖是否过期。其它新增按条目 globs 自动计入，不在这里编数字。 */
  alerts?: {
    data_top_level?: {
      ok?: boolean; new_count?: number; unclassified?: string[]; hint?: string
      /** 规则建议（无 LLM）：每条新增的影响面与落点；ask_owner 不自动处理 */
      rows?: NewRow[]
      actionable?: number
      owner_count?: number
    }
    dependencies?: { stale?: boolean | null; missing?: string[]; pack?: string | null; built_at?: string | null }
  }
}

interface NewRow {
  name: string; files: number; bytes: number; has_code: boolean; truncated?: boolean
  suggestion: 'noise' | 'baseline' | 'ask_owner' | string
}

/** 一键到底的后台状态（后端 takeaway_build.read_autopilot） */
interface AutoDoc {
  status?: 'idle' | 'running' | 'done' | 'failed' | 'blocked' | 'cancelled' | string
  stage?: string
  detail?: string
  pid?: number
  log_tail?: string
  profiles?: string[]
  artifacts?: Record<string, string>
  exit_code?: number | null
}

const AUTO_STAGE_TEXT: Record<string, string> = {
  starting: '受理中',
  classify: '归类新增',
  offline: '重建离线包',
  build_full: '重建母体完整迁移',
  build_clone: '重建分身包',
  done: '完成',
  needs_owner: '需要拍板',
  dry_run: '预演',
}

const STATUS_TEXT: Record<string, string> = {
  idle: '尚未构建',
  running: '构建中',
  done: '已生成',
  failed: '构建失败',
  cancelled: '已取消',
  invalid: '参数无效',
}

function human(n?: number | null): string {
  const v = Number(n || 0)
  if (!v) return '—'
  if (v < 1024) return v.toFixed(0) + ' B'
  if (v < 1024 * 1024) return (v / 1024).toFixed(0) + ' KB'
  return (v / 1024 / 1024).toFixed(1) + ' MB'
}

/** 有几处"需要人处置"的新增：data 顶层未归类 + 依赖过期（没有离线包不算） */
function alertsNeedAction(alerts?: CatalogDoc['alerts']): number {
  let n = 0
  if ((alerts?.data_top_level?.new_count ?? 0) > 0) n += 1
  if (alerts?.dependencies?.stale === true) n += 1
  return n
}

function tone(status?: string): string {
  switch (status) {
    case 'done': return 'text-emerald-300'
    case 'running': return 'text-cyan-300'
    case 'failed': return 'text-red-300'
    case 'cancelled': return 'text-amber-300'
    default: return 'text-slate-500'
  }
}

/** 默认勾选：目录里**每个**条目都给一个布尔值（未在默认集里 = false）
 *
 * 为什么补全而不是只放默认集：提交时要给后端一份**完整 items 映射**，
 * 否则"这个条目用户没碰过"和"用户取消过"在后端看起来一样（口径 §21 的同形坑）。
 */
function defaultPicked(doc: CatalogDoc | null, profile: string): Record<string, boolean> {
  const out: Record<string, boolean> = {}
  const ids = new Set<string>(doc?.profiles?.[profile]?.items || [])
  for (const item of doc?.items || []) out[item.id] = ids.has(item.id)
  return out
}

function defaultOf(item: CatalogItem, profile: string): boolean {
  return profile === 'full' ? item.default_full : item.default_clone
}

export default function TakeawayPacks() {
  const [profiles, setProfiles] = useState<ProfileMeta[]>([])
  const [catalog, setCatalog] = useState<CatalogDoc | null>(null)
  const [picked, setPicked] = useState<Record<string, Record<string, boolean>>>({})
  //: 本次点「构建」那一刻的勾选原始体积（未压缩）——用于在完成态显示「原始 → 压缩后」，
  //: 免得只看到一个 tar.gz 大小，以为和「默认合计」对不上就是算错了。
  const [lastRaw, setLastRaw] = useState<Record<string, number>>({})
  const [statuses, setStatuses] = useState<Record<string, TakeawayStatus>>({})
  const [busy, setBusy] = useState('')
  const [err, setErr] = useState('')
  // 【2027-01-02 实伤】下载要先把整包（full ~660 MB / clone ~470 MB）fetch 回内存再交浏览器保存，
  // 取回期间过去毫无反馈，Owner 以为没点上、连点几次 ⇒ 下了好几个包。这里按 profile 记进行中的
  // 下载与已取回字节：按钮立即转「下载中…」并禁用，卡片里显示「正在取回 a / b（N%）」。
  const [downloading, setDownloading] = useState<Record<string, { loaded: number; total: number | null }>>({})
  const [downloadNote, setDownloadNote] = useState<Record<string, { tone: 'ok' | 'err'; text: string }>>({})
  // 同步防重入：两次点击事件之间 state 尚未重渲染时也不能起第二个 fetch（disabled 只是视觉）
  const downloadingRef = useRef<Record<string, boolean>>({})
  // 2026-12-06：离线依赖 + 分身身份都按 **profile** 存（full 与 clone 可选不同包/身份）
  const [offlinePack, setOfflinePack] = useState<Record<string, string>>({ full: '', clone: '' })
  const [bundleName, setBundleName] = useState<Record<string, string>>({ full: '', clone: '' })
  // 用户一旦自己选过某个 profile 的离线包就不再自动改；否则目录到达时默认选最新可用包
  const offlineTouched = useRef<Record<string, boolean>>({ full: false, clone: false })
  // 离线包构建/管理放在内容目录**上面**，默认展开（它决定"有没有包可复用"，不是隐藏项）
  const [showOffline, setShowOffline] = useState(true)
  // 内容目录可折叠：默认展开；收起后仍显示两种包各自已选几项
  const [showCatalog, setShowCatalog] = useState(true)
  // 每日备份条的两个按钮：手动跑一次（后台）+ 跳到开关中心改配置
  const [backupBusy, setBackupBusy] = useState(false)
  const [backupMsg, setBackupMsg] = useState<{ tone: 'ok' | 'err'; text: string } | null>(null)
  // 2026-12-09 一键到底：归类 →（需要时）离线包 → 带走包；进度从后端轮询
  const [autoOpen, setAutoOpen] = useState(false)
  const [autoStarting, setAutoStarting] = useState(false)
  const [autoDoc, setAutoDoc] = useState<AutoDoc | null>(null)
  const [autoMsg, setAutoMsg] = useState<{ tone: 'ok' | 'warn' | 'err'; text: string } | null>(null)
  const [deciding, setDeciding] = useState('')

  const loadCatalog = useCallback(async () => {
    try {
      const doc = await hubGet<CatalogDoc>(TAKEAWAY_CATALOG)
      const items = Array.isArray(doc?.items) ? doc.items : []
      setCatalog({ ...doc, items })
      // full 默认带离线依赖/运行时：目录到达时默认选"最新可用包"，避免默认构建直接 400
      const packs = doc?.resources?.offline_packs || []
      // 每个 profile 各自默认选包（用户手动选过的那个 profile 不再自动改）。
      // full 必须优先"覆盖当前 requirements"的包：分身包（demo-verify）可能后建但只声明
      // 48 个依赖，选它点构建会被依赖闸 409（2026-12-06 真机两次踩）。
      const fullDefault = packs.find((p) => p.stale !== true) ?? packs[0]
      if (packs[0]?.name) {
        setOfflinePack((prev) => {
          const next = { ...prev }
          for (const key of ['full', 'clone']) {
            if (!offlineTouched.current[key] && !next[key]) {
              next[key] = (key === 'full' ? fullDefault : packs[0])?.name || ''
            }
          }
          return next
        })
      }
      if (packs.length === 0) setShowOffline(true)  // 没包时直接展开构建区
      // 首次到达用后端默认集；刷新时保留用户已改的勾选（只补齐新出现的条目）
      setPicked((prev) => {
        const next: Record<string, Record<string, boolean>> = { ...prev }
        for (const p of ['full', 'clone']) {
          const base = defaultPicked(doc, p)
          const cur = prev[p]
          if (!cur) { next[p] = base; continue }
          const merged: Record<string, boolean> = { ...base }
          for (const item of items) {
            if (item.id in cur) merged[item.id] = Boolean(cur[item.id])
          }
          next[p] = merged
        }
        return next
      })
    } catch (e) {
      setErr('读取内容目录失败：' + (e instanceof Error ? e.message : String(e)))
    }
  }, [])

  // 【2026-12-13】给子组件的回调必须是**稳定身份**：行内箭头会让 TakeawayOfflineDeps 的
  //   刷新 useEffect 每次父渲染都重跑（真机 = 每秒 4~5 次状态请求 + 卡片文字来回跳）。
  const notifyOfflineChanged = useCallback(() => { void loadCatalog() }, [loadCatalog])

  const load = useCallback(async () => {
    try {
      const r = await hubGet<{ profiles?: ProfileMeta[] }>(TAKEAWAY_PROFILES)
      const list = Array.isArray(r?.profiles) ? r.profiles : []
      setProfiles(list)
      setErr('')
    } catch (e) {
      setErr('读取带走包类型失败：' + (e instanceof Error ? e.message : String(e)))
    }
    await loadCatalog()
  }, [loadCatalog])

  const refresh = useCallback(async (profile: string) => {
    try {
      const r = await hubGet<TakeawayStatus>(TAKEAWAY_STATUS(profile))
      setStatuses((prev) => ({ ...prev, [profile]: r || {} }))
    } catch (e) {
      setStatuses((prev) => ({ ...prev, [profile]: {
        status: 'failed', detail: e instanceof Error ? e.message : String(e),
      } }))
    }
  }, [])

  useEffect(() => { void load() }, [load])
  useEffect(() => {
    if (!profiles.length) return
    const ids = profiles.map((p) => p.profile)
    ids.forEach((id) => { void refresh(id) })
    const timer = setInterval(() => { ids.forEach((id) => { void refresh(id) }) }, 5000)
    return () => clearInterval(timer)
  }, [profiles, refresh])
  // 体积没量完就轮询（后台线程量完后 complete=true）
  useEffect(() => {
    if (!catalog || catalog.complete) return
    const timer = setTimeout(() => { void loadCatalog() }, 4000)
    return () => clearTimeout(timer)
  }, [catalog, loadCatalog])

  const items = useMemo(() => (catalog?.items || []), [catalog])
  const newRows = catalog?.alerts?.data_top_level?.rows || []
  const actionableRows = newRows.filter((r) => r.suggestion === 'noise' || r.suggestion === 'baseline')
  const ownerRows = newRows.filter((r) => r.suggestion === 'ask_owner')
  const offlinePacks = catalog?.resources?.offline_packs || []
  const bundles = catalog?.resources?.bundles || []
  const defaultCount = (profile: string): number =>
    catalog?.profiles?.[profile]?.items?.length || 0

  const rows = useMemo(() => {
    const order = new Map<string, number>()
    ;(catalog?.groups || []).forEach((g, i) => order.set(g.id, i))
    return [...items].sort((a, b) => {
      const ga = order.get(a.group) ?? 99
      const gb = order.get(b.group) ?? 99
      if (ga !== gb) return ga - gb
      return items.indexOf(a) - items.indexOf(b)
    })
  }, [items, catalog])

  const selectionOf = (profile: string): Record<string, boolean> => picked[profile] || {}
  const isRunning = (profile: string): boolean => (statuses[profile] || {}).status === 'running'

  const refreshAutopilot = useCallback(async () => {
    try {
      const d = await hubGet<AutoDoc>(TAKEAWAY_AUTOPILOT_STATUS)
      setAutoDoc(d)
      if (d.status === 'done') {
        const names = Object.values(d.artifacts || {}).filter(Boolean)
        setAutoMsg({
          tone: 'ok',
          text: '一键到底完成：归类 + 重建包都已完成'
            + (names.length ? '（' + names.join('、') + '）' : '') + '。改动需 review 后提交。',
        })
        await loadCatalog()
      } else if (d.status === 'failed' || d.status === 'blocked' || d.status === 'cancelled') {
        setAutoMsg({
          tone: d.status === 'failed' ? 'err' : 'warn',
          text: (d.detail || d.status) + '（阶段：'
            + (AUTO_STAGE_TEXT[String(d.stage || '')] || d.stage || '—') + '）',
        })
        await loadCatalog()
      }
    } catch (e) {
      setAutoMsg({ tone: 'err', text: '读取进度失败：' + (e instanceof Error ? e.message : String(e)) })
    }
  }, [loadCatalog])

  const startAutopilot = async () => {
    setAutoStarting(true)
    setAutoMsg(null)
    try {
      const d = await hubPost<AutoDoc>(TAKEAWAY_AUTOPILOT, { profiles: ['full', 'clone'] })
      setAutoDoc(d)
      setAutoOpen(false)
      setAutoMsg({ tone: 'ok', text: '已受理：正在后台归类并重建，进度会自动刷新。' })
    } catch (e) {
      setAutoOpen(false)
      setAutoMsg({ tone: 'err', text: '一键到底启动失败：' + (e instanceof Error ? e.message : String(e)) })
    } finally {
      setAutoStarting(false)
    }
  }

  const cancelAutopilot = async () => {
    try {
      const d = await hubPost<AutoDoc>(TAKEAWAY_AUTOPILOT_CANCEL, {})
      setAutoDoc(d)
      setAutoMsg({ tone: 'warn', text: '已取消一键到底（已生成的部分保留）。' })
    } catch (e) {
      setAutoMsg({ tone: 'err', text: '取消失败：' + (e instanceof Error ? e.message : String(e)) })
    }
  }

  const decideOwner = async (name: string, decision: 'baseline' | 'data_never') => {
    setDeciding(name + ':' + decision)
    try {
      await hubPost(TAKEAWAY_NEW_DECIDE, { name, decision })
      setAutoMsg({
        tone: 'ok',
        text: '已处置 data/' + name + '：'
          + (decision === 'baseline' ? '纳入顶层基线（由 data_rest 兜底）' : '永不带走（DATA_NEVER）')
          + '。现在可以点「一键归类并重建」。',
      })
      await loadCatalog()
    } catch (e) {
      setAutoMsg({ tone: 'err', text: '处置 data/' + name + ' 失败：'
        + (e instanceof Error ? e.message : String(e)) })
    } finally {
      setDeciding('')
    }
  }

  // 一键到底：运行中每 2.5s 读一次状态；到终态自动停
  useEffect(() => {
    if (autoDoc?.status !== 'running') return
    const timer = setTimeout(() => { void refreshAutopilot() }, 1500)
    return () => clearTimeout(timer)
  }, [autoDoc, refreshAutopilot])

  const toggle = (profile: string, id: string, on: boolean) => {
    setPicked((prev) => ({ ...prev, [profile]: { ...(prev[profile] || {}), [id]: on } }))
  }

  const selectedItems = (profile: string): CatalogItem[] => {
    const sel = selectionOf(profile)
    return items.filter((i) => sel[i.id])
  }

  const selectedBytes = (profile: string): { bytes: number; pending: boolean } => {
    let bytes = 0
    let pending = false
    for (const item of selectedItems(profile)) {
      if (item.bytes == null) pending = true
      else bytes += item.bytes
    }
    return { bytes, pending }
  }

  const build = async (profile: string) => {
    // 先把"这次勾了多少原始字节"记下来：构建完成后与压缩后的 tar.gz 并排显示
    setLastRaw((prev) => ({ ...prev, [profile]: selectedBytes(profile).bytes }))
    setBusy(profile); setErr('')
    try {
      // 只带用户真选的东西；离线包/身份都按 profile 取（互不影响）
      const body: Record<string, unknown> = { items: selectionOf(profile) }
      const who = bundleName[profile]
      if (who) body.bundle = who
      // 只有真勾了离线条目才带 offline_pack：否则服务端会去解析一个用不上的包
      const sel = selectionOf(profile)
      const needsOffline = Boolean(sel.offline_wheelhouse || sel.offline_runtime)
      const pack = needsOffline ? offlinePack[profile] : ''
      if (pack) body.offline_pack = pack
      await hubPost(TAKEAWAY_BUILD(profile), body)
      void refresh(profile)
    } catch (e) {
      setErr('提交构建失败：' + (e instanceof Error ? e.message : String(e)))
    } finally { setBusy('') }
  }

  const cancel = async (profile: string) => {
    setBusy(profile)
    try {
      await hubPost(TAKEAWAY_CANCEL(profile), {})
      void refresh(profile)
    } catch (e) {
      setErr('取消失败：' + (e instanceof Error ? e.message : String(e)))
    } finally { setBusy('') }
  }

  /** 手动跑一次备份：HTTP 只回 202，真正的打包在服务端后台线程里（约 2 分钟） */
  const runBackup = async () => {
    setBackupBusy(true); setBackupMsg(null)
    try {
      await hubPost(TAKEAWAY_BACKUP_RUN, {})
      setBackupMsg({ tone: 'ok', text: '已提交（后台构建中）' })
      void refresh('full')
    } catch (e) {
      // 稳定错误码挂在 Error.code 上（见 pages/hub/components/ui 的 _hubError）
      const code = (e as { code?: string }).code || ''
      if (code === 'E_BACKUP_RUNNING') {
        setBackupMsg({ tone: 'err', text: '已有备份在跑' })
      } else {
        setBackupMsg({ tone: 'err', text: code ? '备份失败：' + code
          : '备份失败：' + (e instanceof Error ? e.message : String(e)) })
      }
    } finally { setBackupBusy(false) }
  }

  const download = async (profile: string) => {
    // 同一 profile 在取回期间再点：直接忽略，不再起第二个下载（Owner 实伤：连点下了几个）
    if (downloadingRef.current[profile]) return
    downloadingRef.current[profile] = true
    setErr('')
    setDownloadNote((prev) => {
      const next = { ...prev }
      delete next[profile]
      return next
    })
    setDownloading((prev) => ({ ...prev, [profile]: { loaded: 0, total: statuses[profile]?.size_bytes ?? null } }))
    try {
      await hubDownload(TAKEAWAY_DOWNLOAD(profile), 'yunshu-' + profile + '-takeaway.tar.gz',
        (loaded, total) => {
          setDownloading((prev) => (prev[profile]
            ? { ...prev, [profile]: { loaded, total: total ?? prev[profile].total } }
            : prev))
        })
      setDownloadNote((prev) => ({
        ...prev,
        [profile]: { tone: 'ok', text: '已交给浏览器保存：yunshu-' + profile + '-takeaway.tar.gz（可在浏览器下载栏查看；包大时保存也要一点时间）' },
      }))
    } catch (e) {
      setDownloadNote((prev) => ({
        ...prev,
        [profile]: { tone: 'err', text: '下载失败：' + (e instanceof Error ? e.message : String(e)) },
      }))
    } finally {
      delete downloadingRef.current[profile]
      setDownloading((prev) => {
        const next = { ...prev }
        delete next[profile]
        return next
      })
    }
  }

  const profileLabel = (profile: string): string => {
    const meta = profiles.find((p) => p.profile === profile)
    return meta?.label || (profile === 'full' ? '母体完整迁移' : '分身包')
  }

  /** 两列勾选（full / clone）；必须项禁用，与默认不同则标「已改」 */
  const pickCell = (item: CatalogItem, profile: string) => {
    const on = Boolean(selectionOf(profile)[item.id])
    const dflt = defaultOf(item, profile)
    const disabled = isRunning(profile) || item.required
    return (
      <span className="flex items-center justify-center gap-1">
        <Checkbox
          size="sm"
          checked={on}
          disabled={disabled}
          aria-label={profileLabel(profile) + '：包含「' + item.label + '」（默认' + (dflt ? '带' : '不带') + '）'}
          title={item.required ? '必须项：代码骨架/前端产物/启动配置，不可取消' : undefined}
          onChange={(e) => toggle(profile, item.id, e.target.checked)}
          data-testid={'takeaway-pick-' + profile + '-' + item.id}
        />
        {on !== dflt && (
          <span className="text-micro text-amber-300" title={'默认' + (dflt ? '带' : '不带')}>
            已改
          </span>
        )}
      </span>
    )
  }

  const columns: TableColumn<CatalogItem>[] = [
    {
      key: 'label',
      header: '条目',
      width: '320px',
      render: (item) => (
        <div className="min-w-0">
          <div className="text-caption text-slate-200">{item.label}</div>
          <div className="text-micro leading-4 text-slate-500">
            {/* 分组并进条目标题行：少一列宽，窄屏（右侧坞打开时约 800px）才不会横向滚动 */}
            <span className="text-slate-600">{item.group_label}</span>
            {/* 后端 notes 里用 **…** 标重点（给文档/CLI 看）；表格里原样渲染会露出星号，这里去掉标记只留文字 */}
            {item.notes ? ' · ' + item.notes.replace(/\*\*/g, '') : ''}
          </div>
        </div>
      ),
    },
    {
      key: 'size_text',
      header: '体积',
      align: 'right',
      width: '124px',
      render: (item) => (
        <span className="text-caption tabular-nums text-slate-300">
          {item.bytes == null ? '测量中…' : (item.size_text || human(item.bytes))}
          {item.files != null && item.files > 0 && (
            <span className="text-micro text-slate-600"> · {item.files} 文件</span>
          )}
          {/* 【2026-12-09】data/ 兜底条目量出 0 不是坏了：它只接"没被任何条目认领"的 data/ 文件，
              现在所有顶层名都已显式归类（12-07 归类后），所以实带 0。写明一句，免得被当成统计错误。 */}
          {item.id === 'data_rest' && item.bytes === 0 && (
            <span className="ml-1 text-micro text-slate-600" data-testid="takeaway-datarest-empty">
              （无未归类文件）
            </span>
          )}
        </span>
      ),
    },
    {
      key: 'kind',
      header: '类型',
      width: '120px',
      render: (item) => (
        <span className="flex flex-wrap gap-1">
          {item.required
            ? <Badge tone="success">必须</Badge>
            : <Badge tone="neutral">可选</Badge>}
          {item.secret && <Badge tone="danger">含密钥</Badge>}
          {item.large && <Badge tone="warning">大件</Badge>}
          {item.available === false && <Badge tone="neutral">本机无</Badge>}
        </span>
      ),
    },
    {
      key: 'full',
      header: <span className="whitespace-nowrap">母体完整迁移</span>,
      align: 'center',
      width: '132px',
      hint: '母体完整迁移默认带 ' + defaultCount('full') + ' 项；必须项不可取消',
      render: (item) => pickCell(item, 'full'),
    },
    {
      key: 'clone',
      header: <span className="whitespace-nowrap">分身包</span>,
      align: 'center',
      width: '132px',
      hint: '分身包默认带 ' + defaultCount('clone') + ' 项（含轮换令牌的 .env）；必须项不可取消',
      render: (item) => pickCell(item, 'clone'),
    },
  ]

  return (
    <div className="mb-4" data-testid="takeaway-packs">
      <div className="mb-1 flex items-center gap-2">
        <Package size={14} className="text-primary" />
        <span className="text-ui font-medium text-slate-200">带走：两种包</span>
        <span className="text-caption text-slate-500">
          母体完整迁移（装完等价原机）/ 分身包（能独立干活）。两种包<strong>共用同一份目录</strong>，只是默认勾选不同。
        </span>
      </div>
      <p className="mb-2 text-micro leading-5 text-slate-500">
        两种包共用这一张目录表；构建时<strong>各自</strong>选离线包（来源两种包都用同一个）与分身身份。
        条目清单与体积由后端下发（本机实测），详细口径见
        <code className="text-cyan-400">docs/ui/带走与自复制说明.md</code>。
      </p>
      {/* 【2026-12-09】Owner 问「分身与母体都 5678 会不会冲突」：端口是写死的，同机只能跑一个；
          启动脚本已改成占用即拒绝启动（不顶掉别人），这里把口径写在入口处。 */}
      <p className="mb-2 text-micro leading-5 text-amber-300/80" data-testid="takeaway-port-note">
        端口固定 <code className="text-amber-200">5678</code>：<strong>同一台机器上只能跑一个</strong>
        （母体与分身、两个分身之间都不行）。启动脚本会先看端口，被占就报错退出、不会顶掉正在跑的那个。
      </p>
      {err && <ErrorBox message={err} />}

      {/* 【2026-12-09 Owner】把「新开发之后新增的东西会怎么处理」写进界面，并在有新增时给提醒。
          说明是静态口径（与 docs/ui/带走与自复制说明.md 同源）；提醒只用**有数据可依**的两类：
          data/ 顶层新增未归类、离线包依赖是否过期 —— 不编"看起来像检测"的数字。 */}
      <Card className="mb-3 p-3" data-testid="takeaway-alerts">
        <div className="mb-1 flex flex-wrap items-center gap-2">
          <Info size={13} className="text-cyan-400" />
          <span className="text-ui font-medium text-slate-200">新开发之后的新增，会怎么处理</span>
          {alertsNeedAction(catalog?.alerts) > 0 ? (
            <Badge tone="danger">有 {alertsNeedAction(catalog?.alerts)} 处要处置</Badge>
          ) : (
            <Badge tone="success">没有新增待处置</Badge>
          )}
          <Button
            type="button" variant={actionableRows.length > 0 ? 'primary' : 'default'} size="xs"
            onClick={() => setAutoOpen(true)}
            disabled={autoStarting || autoDoc?.status === 'running' || ownerRows.length > 0}
            data-testid="takeaway-apply-open"
            hint={ownerRows.length > 0
              ? '先处理下面 ' + ownerRows.length + ' 个待拍板新增，才能启动'
              : '一键归类并重建：先按规则归类，再在后台重建离线包（仅当没有新鲜包）与 full/clone 带走包'}
          >
            {autoStarting || autoDoc?.status === 'running'
              ? <Loader2 size={12} className="animate-spin" /> : null}
            {ownerRows.length > 0
              ? '先处理 ' + ownerRows.length + ' 个待拍板'
              : actionableRows.length > 0
                ? '一键归类并重建（' + actionableRows.length + '）'
                : '重建两种带走包'}
          </Button>
        </div>
        <p className="mb-2 text-micro leading-5 text-slate-500" data-testid="takeaway-apply-policy">
          默认<strong className="text-slate-300">不调用 LLM</strong>：噪声与业务目录按规则直接处理；
          只有规则判不了的名字（含代码/空目录）才需要在下面点名后由你拍板，必要时再让 LLM 分析。
        </p>
        <ul className="mb-2 space-y-0.5 text-micro leading-5 text-slate-400">
          <li>
            · <span className="text-slate-300">已在条目目录里的目录新增文件/代码</span>：自动计入该条目
            （体积按 6 小时缓存后台重量，也可点「重新测量」立即量）——不用做任何事。
          </li>
          <li>
            · <span className="text-slate-300">data/ 下新的顶层名字</span>：顶层归类闸会点名（构建告警 / CI 硬闸）。
            三选一：① 加一条目录条目；② 进 DATA_NEVER（噪声）；③ 确认就该由兜底带走后重生成基线
            （python scripts/data_top_level_baseline.py --write）。
          </li>
          <li>
            · <span className="text-slate-300">新增依赖</span>：旧离线包不能复用（requirements 新鲜度闸），
            要重建离线包，母体包才会带新的 wheelhouse —— 否则目标机装到一半才失败。
          </li>
          <li>
            · <span className="text-slate-300">新的一整类内容</span>：要改登记表（takeaway_catalog.ITEMS）才会出现，
            不会自己冒出来（这是设计审查点，防止"悄悄多带一堆东西"）。
          </li>
        </ul>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-micro text-slate-500">
          <span data-testid="takeaway-alert-data-top">
            data/ 新增未归类：{catalog?.alerts?.data_top_level?.new_count ?? 0} 个
          </span>
          <span data-testid="takeaway-alert-deps">
            离线依赖：
            {catalog?.alerts?.dependencies?.stale == null
              ? '没有已构建离线包'
              : catalog.alerts.dependencies.stale
                ? '需重建（与当前 requirements 不一致）'
                : '新鲜'}
          </span>
          {catalog?.alerts?.dependencies?.pack && (
            <span className="font-mono">
              {catalog.alerts.dependencies.pack}
              {catalog.alerts.dependencies.built_at ? ' · ' + catalog.alerts.dependencies.built_at : ''}
            </span>
          )}
        </div>
        {(catalog?.alerts?.data_top_level?.new_count ?? 0) > 0 && (
          <div className="mt-2 rounded-sm border border-amber-800 bg-amber-500/10 px-2 py-1 text-micro text-amber-300" data-testid="takeaway-alert-data-top-detail">
            发现 {catalog?.alerts?.data_top_level?.new_count} 个新的 data/ 顶层名：
            <span className="font-mono">
              {(catalog?.alerts?.data_top_level?.unclassified || []).slice(0, 8).join('、')}
              {(catalog?.alerts?.data_top_level?.new_count ?? 0) > 8 ? ' …' : ''}
            </span>
            —— 先归类再构建，否则会被兜底条目整目录带走。
          </div>
        )}
        {newRows.length > 0 && (
          <ul className="mt-2 space-y-0.5 text-micro text-slate-400" data-testid="takeaway-alert-suggestions">
            {newRows.slice(0, 10).map((r) => (
              <li key={r.name}>
                <span className="font-mono text-slate-300">data/{r.name}</span>
                {' · '}{r.truncated ? '≥' : ''}{r.files} 文件 / {human(r.bytes)}{r.truncated ? '（仅扫描前 2000 个）' : ''}
                {' → '}
                {r.suggestion === 'noise' ? '进 DATA_NEVER（噪声）'
                  : r.suggestion === 'baseline' ? '重生成基线（由兜底带走）'
                    : '规则判不了，保留待拍板'}
              </li>
            ))}
            {ownerRows.length > 0 && (
              <li className="text-amber-300/90">
                其中 {ownerRows.length} 个需要你或 LLM 拍板，一键处理不会碰。
              </li>
            )}
          </ul>
        )}
        {autoDoc && autoDoc.status && autoDoc.status !== 'idle' && autoDoc.status !== 'done' && (
          <div className="mt-2 rounded-sm border border-cyan-800 bg-cyan-500/10 px-2 py-1 text-micro text-cyan-200"
            data-testid="takeaway-autopilot-progress">
            <div className="flex flex-wrap items-center gap-2">
              <span>
                一键到底：{AUTO_STAGE_TEXT[String(autoDoc.stage || '')] || autoDoc.stage || '进行中'}
                {' · '}{autoDoc.status}
                {autoDoc.pid ? ' · pid ' + autoDoc.pid : ''}
              </span>
              {autoDoc.status === 'running' && (
                <Button type="button" variant="default" size="xs"
                  onClick={() => cancelAutopilot()}
                  data-testid="takeaway-autopilot-cancel"
                  hint="取消后台一键到底（已生成的部分保留）">
                  取消
                </Button>
              )}
            </div>
            {autoDoc.detail && <div className="mt-1 text-slate-300">{autoDoc.detail}</div>}
            {autoDoc.log_tail && (
              <pre className="mt-1 max-h-24 overflow-auto whitespace-pre-wrap break-all text-micro text-slate-500"
                data-testid="takeaway-autopilot-log">
                {autoDoc.log_tail.split('\n').slice(-6).join('\n')}
              </pre>
            )}
          </div>
        )}
        {ownerRows.length > 0 && (
          <div className="mt-2 rounded-sm border border-amber-800 bg-amber-500/10 px-2 py-1 text-micro text-amber-200"
            data-testid="takeaway-owner-actions">
            <div className="mb-1">规则判不了、需要你拍板：选一个处置，处置完就能一键归类并重建。</div>
            {ownerRows.map((r) => (
              <div key={r.name} className="mt-1 flex flex-wrap items-center gap-2">
                <span className="font-mono text-slate-200">data/{r.name}</span>
                <span className="text-slate-400">{r.files} 文件 / {human(r.bytes)}</span>
                <Button type="button" variant="default" size="xs"
                  disabled={deciding !== ''}
                  onClick={() => decideOwner(r.name, 'baseline')}
                  data-testid={'takeaway-decide-baseline-' + r.name}
                  hint="承认它是业务数据：并入顶层基线，由 data_rest 兜底带走">
                  纳入基线
                </Button>
                <Button type="button" variant="default" size="xs"
                  disabled={deciding !== ''}
                  onClick={() => decideOwner(r.name, 'data_never')}
                  data-testid={'takeaway-decide-never-' + r.name}
                  hint="确认它是噪声/测试产物：写进 DATA_NEVER，永不带走">
                  永不带走
                </Button>
              </div>
            ))}
          </div>
        )}
        {autoMsg && (
          <div
            data-testid="takeaway-apply-result"
            className={
              autoMsg.tone === 'ok' ? 'mt-2 text-micro text-emerald-300'
                : autoMsg.tone === 'warn' ? 'mt-2 text-micro text-amber-300'
                  : 'mt-2 text-micro text-red-300'
            }
          >
            {autoMsg.text}
          </div>
        )}
        {catalog?.alerts?.dependencies?.stale && (
          <div className="mt-2 rounded-sm border border-amber-800 bg-amber-500/10 px-2 py-1 text-micro text-amber-300" data-testid="takeaway-alert-deps-detail">
            离线包依赖过期：manifest 里缺{' '}
            <span className="font-mono">
              {(catalog?.alerts?.dependencies?.missing || []).slice(0, 6).join('、') || '若干新依赖'}
            </span>
            —— 重建一次离线包（勾「随包带运行时」）后再构建带走包。
          </div>
        )}
      </Card>

      {/* 带不带只看下面的内容目录；这里只回答"从哪个离线包复制"（默认自动复用最新可用包） */}
      <div className="mt-2 flex flex-wrap items-center gap-2 text-micro text-slate-500" data-testid="takeaway-offline-source">
        <span className="text-slate-300">离线依赖（构建 / 管理）：</span>
        <span className="text-slate-300" data-testid="takeaway-offline-source-name">
          {offlinePacks.length === 0
            ? '尚无已构建离线包'
            : '已构建 ' + offlinePacks.length + ' 个 · 各卡单独选'}
        </span>
        {offlinePacks.length > 0 && !offlinePacks.some((p) => p.runtime_embedded) && (
          <span className="text-amber-300/90">· 现有包都不含 CPython 运行时</span>
        )}
        <Button type="button" variant="default" size="xs" onClick={() => setShowOffline((v) => !v)}
          data-testid="takeaway-offline-toggle"
          hint="展开后构建/下载离线包；每张构建卡里各自选用哪个（不决定带不带，带不带看下面的内容目录）">
          {showOffline ? '收起' : '更换 / 构建'}
        </Button>
        <span className="text-slate-600">（这里只构建/管理；从哪个包复制在下面每张构建卡里选）</span>
      </div>
      {showOffline && (
        <TakeawayOfflineDeps
          bundles={bundles}
          packs={offlinePacks}
          onChanged={notifyOfflineChanged}
        />
      )}

      <Card className="p-3" data-testid="takeaway-catalog">
        <div className="mb-1 flex flex-wrap items-center gap-2">
          <span className="text-ui font-medium text-slate-200">内容目录</span>
          <span className="text-micro text-slate-500">
            两种包共用这 {items.length || '—'} 个条目；左列勾选=母体完整迁移，右列=分身包。
            与默认不同会标「已改」（悬停看默认）。
          </span>
          {!catalog?.complete && (
            <span className="flex items-center gap-1 text-cyan-300">
              <Loader2 size={11} className="animate-spin" /> 正在实测体积（首次约 1 分钟）
            </span>
          )}
          <Button type="button" variant="default" size="xs"
            onClick={() => setShowCatalog((v) => !v)}
            aria-expanded={showCatalog}
            data-testid="takeaway-catalog-toggle"
            hint={showCatalog ? '收起目录表（勾选仍保留）' : '展开目录表继续勾选'}>
            {showCatalog ? '收起目录' : '展开目录'}
          </Button>
          {!showCatalog && (
            <span className="text-micro text-slate-400" data-testid="takeaway-catalog-collapsed-summary">
              母体已选 {selectedItems('full').length} 项 / 分身已选 {selectedItems('clone').length} 项
            </span>
          )}
        </div>
        {showCatalog && (
          <Table
            columns={columns}
            dataSource={rows}
            rowKey={(item) => item.id}
            bordered={false}
            minWidth={780}
            colWidths={{ label: 320, size_text: 118, kind: 112, full: 124, clone: 124 }}
            rowProps={(item) => ({ 'data-testid': 'takeaway-row-' + item.id })}
            emptyText={catalog ? '目录为空' : '读取目录中…'}
            className="rounded-md border border-border"
          />
        )}
      </Card>

      <div className="mt-3 grid grid-cols-1 gap-3 lg:grid-cols-2">
        {(profiles.length ? profiles : []).map((p) => {
          const st = statuses[p.profile] || {}
          const running = st.status === 'running'
          const dl = downloading[p.profile]
          const sel = selectedItems(p.profile)
          const { bytes, pending } = selectedBytes(p.profile)
          const hasEnv = Boolean(selectionOf(p.profile).env)
          const needsOffline = Boolean(selectionOf(p.profile).offline_wheelhouse
            || selectionOf(p.profile).offline_runtime)
          return (
            <Card key={p.profile} className="p-3" data-testid={'takeaway-card-' + p.profile}>
              <div className="mb-1 flex flex-wrap items-center gap-2">
                <span className="text-ui font-medium text-slate-200">{p.label}</span>
                {catalog?.profiles?.[p.profile]?.total_text && (
                  <span
                    className="text-micro text-slate-500"
                    title="默认勾选项在磁盘上的原始大小之和（未压缩）。打成 tar.gz 后会明显变小（gzip 一般压到 50%~85%）；也不含打包附带的清单/安装脚本。改了勾选请看下方「已选 N 项 · 约 …」那一行。"
                  >
                    默认集约 {catalog.profiles[p.profile].total_text}（未压缩）
                  </span>
                )}
              </div>
              <p className="text-caption leading-5 text-slate-400">{p.desc}</p>
              {p.profile === 'clone' ? (
                <p className="mt-1 text-micro leading-4 text-slate-500" data-testid="takeaway-clone-offline-note">
                  离线包<b className="text-slate-300">默认带</b>（约 460 MB）：端口固定 5678 ⇒ 分身与母体不能同机同时跑，分身就是拿到另一台机器
                  独立跑的，那台机器没有母体的 Python 环境。目标机本来就有依赖环境、想省这 460 MB 时，再在下面
                  目录表里取消「离线依赖 / 随包 CPython」。
                </p>
              ) : null}
              {p.profile === 'clone' ? (
                <div className="mt-1 flex flex-wrap items-center gap-2 text-micro text-slate-400">
                  <span>分身身份</span>
                  <Select
                    size="xs"
                    className="w-auto min-w-[12rem]"
                    value={bundleName[p.profile] || ''}
                    onChange={(v) => setBundleName((prev) => ({ ...prev, [p.profile]: v }))}
                    aria-label="选择分身包里的分身身份"
                    placeholder="仓库根 bundle.json（没有则由目标机自建）"
                    data-testid="takeaway-bundle-select"
                    options={[
                      { label: '仓库根 bundle.json（没有则由目标机自建）', value: '' },
                      ...bundles.map((b) => ({ value: b, label: b })),
                    ]}
                  />
                  <span className="text-slate-600">构建时按它导出 bundle（含装配快照；密钥闸在导出侧）</span>
                </div>
              ) : (
                <div className="mt-1 flex flex-wrap items-center gap-2 text-micro text-slate-400"
                  data-testid="takeaway-bundle-full-row">
                  <span>分身身份（样本）</span>
                  <Select
                    size="xs"
                    className="w-auto min-w-[12rem]"
                    value={bundleName[p.profile] || ''}
                    onChange={(v) => setBundleName((prev) => ({ ...prev, [p.profile]: v }))}
                    aria-label="选择母体包里的样本分身身份"
                    placeholder="不带样本（用仓库根 bundle.json）"
                    data-testid="takeaway-bundle-full"
                    options={[
                      { label: '不带样本（仓库根 bundle.json，没有就不带）', value: '' },
                      ...bundles.map((b) => ({ value: b, label: b })),
                    ]}
                  />
                  <span className="text-slate-600">可选：构建时按它导出 bundle（含装配快照；密钥闸在导出侧）</span>
                </div>
              )}
              {needsOffline && (
                <div className="mt-1 flex flex-wrap items-center gap-2 text-micro text-slate-400">
                  <span>离线依赖包</span>
                  <Select
                    size="xs"
                    className="w-auto min-w-[14rem]"
                    value={offlinePack[p.profile] || ''}
                    onChange={(v) => {
                      offlineTouched.current[p.profile] = true
                      setOfflinePack((prev) => ({ ...prev, [p.profile]: v }))
                    }}
                    aria-label={'选择' + p.label + '复用的离线包'}
                    data-testid={'takeaway-offline-pack-' + p.profile}
                    options={[
                      { label: '自动（最新可用离线包）', value: '' },
                      ...offlinePacks.map((pk) => ({
                        value: pk.name,
                        label: pk.name + ' · ' + human(pk.bytes) + (pk.runtime_embedded ? ' · 含运行时' : ''),
                      })),
                    ]}
                  />
                  <span className="text-slate-600">两种包都用同一个来源；这里只决定本卡从哪个包复制</span>
                </div>
              )}
              <div className="mt-1 flex flex-wrap items-center gap-2 text-micro text-slate-500">
                <span data-testid={'takeaway-total-' + p.profile}>
                  已选 {sel.length} 项 · 约 {pending ? human(bytes) + '（部分条目测量中）' : human(bytes)}
                </span>
                {hasEnv && <Badge tone="danger">含 .env 明文</Badge>}
              </div>
              <div className="mt-2 flex flex-wrap items-center gap-2 text-caption">
                <span className={tone(st.status)} data-testid={'takeaway-status-' + p.profile}>
                  {STATUS_TEXT[st.status || 'idle'] || st.status}
                  {running && st.stage ? ' · ' + st.stage : ''}
                </span>
                {st.artifact_name && (
                  <span className="text-slate-500">
                    {st.artifact_name}（压缩后 {human(st.size_bytes)}）
                  </span>
                )}
                {st.status === 'done' && st.manifest?.included_count != null ? (
                  <span className="text-slate-500" data-testid={'takeaway-manifest-' + p.profile}>
                    包内 {st.manifest.included_count} 项 · 原始约 {human(st.manifest.raw_bytes)}（未压缩）·
                    {st.manifest.contains_offline ? ' 含离线包' : ' 不含离线包'}
                  </span>
                ) : null}
                {st.status === 'done' && lastRaw[p.profile] ? (
                  <span className="text-slate-500" data-testid={'takeaway-raw-' + p.profile}>
                    本次勾选原始约 {human(lastRaw[p.profile])}（未压缩）
                  </span>
                ) : null}
                {/* idle 的 detail 与状态文案同义（"尚未构建"），别重复显示两遍 */}
                {!running && st.detail && st.detail !== (STATUS_TEXT[st.status || 'idle'] || '') && (
                  <span className="text-slate-500">{st.detail}</span>
                )}
              </div>
              <div className="mt-2 flex flex-wrap items-center gap-2">
                <Button
                  type="button" variant="primary" size="sm"
                  onClick={() => build(p.profile)} disabled={running || busy === p.profile}
                  data-testid={'takeaway-build-' + p.profile}
                  hint={running ? '正在构建：等它结束或点取消' : '按左表勾选在后台构建这个包（不阻塞页面）'}
                >
                  {busy === p.profile || running
                    ? <Loader2 size={13} className="animate-spin" />
                    : <Package size={13} />} 构建
                </Button>
                {running && (
                  <Button type="button" variant="default" size="sm"
                    onClick={() => cancel(p.profile)} data-testid={'takeaway-cancel-' + p.profile}
                    hint="按进程树取消这次构建（已生成的部分会被丢弃）">
                    <Square size={12} /> 取消
                  </Button>
                )}
                {st.status === 'done' && (
                  <Button type="button" variant="accent" size="sm"
                    onClick={() => download(p.profile)} disabled={Boolean(dl)}
                    data-testid={'takeaway-download-' + p.profile}
                    hint={dl ? undefined : '下载 tar.gz（受保护路由，带令牌下载）；大包要先取回再交给浏览器保存，期间按钮会锁定'}
                    title={dl ? '正在取回整包，完成后会自动交给浏览器保存（请勿重复点击）' : undefined}>
                    {dl ? <Loader2 size={13} className="animate-spin" /> : <Download size={13} />} {dl ? '下载中…' : '下载'}
                  </Button>
                )}
                <Button type="button" variant="default" size="sm"
                  onClick={() => refresh(p.profile)} hint="刷新状态（不会重新构建）">
                  <RefreshCw size={12} /> 刷新
                </Button>
                {(st.status === 'failed' || st.status === 'cancelled') && (
                  <Button type="button" variant="default" size="sm"
                    onClick={() => setStatuses((prev) => ({ ...prev, [p.profile]: {} }))}
                    hint="清掉这条本地状态（不删除已生成的包）">
                    <X size={12} /> 清除
                  </Button>
                )}
              </div>
              {dl && (
                <div className="mt-2 flex items-center gap-2 text-micro text-cyan-300" role="status" data-testid={'takeaway-downloading-' + p.profile}>
                  <Loader2 size={12} className="animate-spin" />
                  <span>
                    正在取回整包，请勿重复点击；取完自动交给浏览器保存。
                    {dl.loaded > 0 ? ' 已取回 ' + human(dl.loaded) : ''}
                    {dl.total ? ' / ' + human(dl.total) + '（' + Math.min(100, Math.round((dl.loaded / dl.total) * 100)) + '%）' : ''}
                  </span>
                </div>
              )}
              {downloadNote[p.profile] && (
                <div
                  role="status"
                  aria-live="polite"
                  className={'mt-2 text-micro ' + (downloadNote[p.profile].tone === 'ok' ? 'text-emerald-300' : 'text-rose-400')}
                  data-testid={'takeaway-download-msg-' + p.profile}
                >
                  {downloadNote[p.profile].text}
                </div>
              )}
              {p.profile === 'full' && running && (
                <p className="mt-2 text-micro text-amber-300/90">
                  母体迁移按勾选复制并打 tar（本机全量约 250 MB / 7500 文件，约 45s；机器忙时更久）。
                </p>
              )}
            </Card>
          )
        })}
      </div>
      {statuses.full?.backups && (() => {
        const b = statuses.full.backups as BackupStatus
        const last = b.last || null
        const verifyOk = Boolean(last?.verify?.ok)
        const history = (b.history || []).slice(0, 5)
        return (
          <Card className="mt-3 p-3" data-testid="takeaway-backup">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-ui font-medium text-slate-200">每日备份</span>
              <Badge tone={b.enabled ? 'success' : 'neutral'} data-testid="takeaway-backup-enabled">
                {b.enabled ? '已开启' : '未开启'}
              </Badge>
              <span className="text-caption text-slate-400">
                每天 {b.at} · {b.dir}
              </span>
              <span className="text-micro text-slate-500">
                保留 {b.keep_daily} 日 + {b.keep_weekly} 周{b.include_env ? ' · 含 .env' : ' · 不带 .env'}
              </span>
              {b.enabled && b.next_at && (
                <span className="text-micro text-slate-500" data-testid="takeaway-backup-next">
                  下次 {new Date(b.next_at).toLocaleString('zh-CN', { hour12: false })}
                </span>
              )}
            </div>
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <Button
                type="button" variant="default" size="xs"
                onClick={() => runBackup()}
                disabled={Boolean(b.running) || backupBusy}
                data-testid="takeaway-backup-run"
                hint="立即在后台跑一次备份（服务端线程，约 2 分钟；结果会回到这条状态里）"
              >
                {backupBusy ? <Loader2 size={12} className="animate-spin" /> : <Play size={12} />}
                手动备份
              </Button>
              <Button
                type="button" variant="default" size="xs"
                onClick={() => {
                  // 开关中心 = 引擎页的「开关中心」Tab，governance/settings 是它的旧叶子 key。
                  // hubHref 默认把旧 key 归一成 panel=engine，会丢掉 Tab 意图 ⇒ rawKey 保留原始 panel，
                  // 引擎页按它选初始 Tab（导航层仍归一到 engine，高亮/面包屑不变）。
                  window.location.hash = hubHref(
                    'governance/settings', { q: 'CP_TAKEAWAY_BACKUP_' }, { rawKey: true },
                  )
                }}
                data-testid="takeaway-backup-settings"
                hint="跳到开关中心，并按 CP_TAKEAWAY_BACKUP_ 预填搜索"
              >
                <Settings2 size={12} /> 修改
              </Button>
              {b.running && (
                <span className="text-caption text-amber-300" data-testid="takeaway-backup-running">
                  备份进行中…
                </span>
              )}
              {backupMsg && (
                <span
                  data-testid="takeaway-backup-msg"
                  className={backupMsg.tone === 'ok' ? 'text-caption text-emerald-300' : 'text-caption text-red-300'}
                >
                  {backupMsg.text}
                </span>
              )}
            </div>
            {b.config_error && (
              <p className="mt-1 text-caption text-red-300">配置错误：{b.config_error}</p>
            )}
            {b.stale && (
              <p className="mt-1 text-caption text-amber-300" data-testid="takeaway-backup-stale">
                超过 36 小时没有成功备份（检查开关 / 失败原因 / app 是否常驻）
              </p>
            )}
            {last ? (
              <div className="mt-1 flex flex-wrap items-center gap-2 text-caption" data-testid="takeaway-backup-last">
                <Badge tone={last.status === 'success' ? 'success' : last.status === 'skipped' ? 'warning' : 'danger'}>
                  {last.status === 'success' ? '上次成功' : last.status === 'skipped' ? '上次让路' : '上次失败'}
                </Badge>
                <span className="text-slate-500">
                  {last.at ? new Date(last.at).toLocaleString('zh-CN', { hour12: false }) : '—'}
                </span>
                {last.name && <span className="text-slate-300">{last.name}</span>}
                {Boolean(last.bytes) && <span className="text-slate-500">{human(last.bytes)}</span>}
                {last.status === 'success' && (
                  <span className={verifyOk ? 'text-emerald-300' : 'text-red-300'}>
                    校验{verifyOk ? '通过' : '未通过'}（{last.files || 0} 文件）
                  </span>
                )}
                {last.duration_s !== undefined && (
                  <span className="text-slate-600">耗时 {last.duration_s}s</span>
                )}
                {last.error_code && (
                  <span className="text-red-300">{last.error_code}</span>
                )}
                {last.error && <span className="text-slate-500">{last.error}</span>}
              </div>
            ) : (
              <p className="mt-1 text-caption text-slate-500" data-testid="takeaway-backup-empty">
                还没有备份记录（手动跑一次：python scripts/takeaway_backup.py --now）
              </p>
            )}
            {history.length > 0 && (
              <ul className="mt-1 space-y-0.5 text-micro text-slate-500" data-testid="takeaway-backup-history">
                {history.map((h, i) => (
                  <li key={(h.at || '') + i}>
                    {h.at ? new Date(h.at).toLocaleString('zh-CN', { hour12: false }) : '—'}
                    {' · '}
                    {h.status === 'success' ? '成功' : h.status === 'skipped' ? '让路' : '失败'}
                    {h.name ? ' · ' + h.name : ''}
                    {h.error_code ? ' · ' + h.error_code : ''}
                  </li>
                ))}
              </ul>
            )}
          </Card>
        )
      })()}
      <ConfirmDialog
        open={autoOpen}
        title={actionableRows.length > 0 ? '一键归类并重建' : '重建两种带走包'}
        message={actionableRows.length > 0
          ? '先按规则归类；再在后台重建离线包（仅当没有新鲜包）和 full / clone 带走包。规则判不了（含代码/空目录）的不会动，完成后需 review 后提交。'
          : '当前没有需要归类的新增，只重建 full / clone 带走包（后台跑，可取消）。'}
        details={[
          actionableRows.length > 0
            ? '阶段：归类 → 离线包（按需） → 母体重建 → 分体重建（后台跑，可取消）'
            : '阶段：离线包（按需） → 母体重建 → 分体重建（后台跑，可取消）',
          ...actionableRows.map((r) => 'data/' + r.name + ' · ' + (r.truncated ? '≥' : '') + r.files
            + ' 文件 / ' + human(r.bytes) + ' → ' + (r.suggestion === 'noise' ? 'DATA_NEVER' : '顶层基线')),
          ...(ownerRows.length ? ['保留待拍板：' + ownerRows.map((r) => 'data/' + r.name).join('、')] : []),
          ...(actionableRows.some((r) => r.suggestion === 'noise')
            ? ['将改：agent/subagent/takeaway_catalog.py（DATA_NEVER）'] : []),
          ...(actionableRows.some((r) => r.suggestion === 'baseline')
            ? ['将改：config/takeaway_data_top_level.json（顶层基线）'] : []),
        ]}
        confirmText={actionableRows.length > 0 ? '开始一键到底' : '开始重建'}
        loading={autoStarting}
        onConfirm={() => void startAutopilot()}
        onCancel={() => setAutoOpen(false)}
      />
      <p className="mt-2 text-micro text-slate-600">
        安全：勾了「环境变量（.env）」的产物含明文密钥，只走离线介质；分身包的 FLASK_API_TOKEN 会被轮换。
      </p>
    </div>
  )
}
