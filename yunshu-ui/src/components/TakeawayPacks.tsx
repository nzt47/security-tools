/**
 * 带走包：母体完整迁移 / 独立分身（2026-12-05）
 * ------------------------------------------------------------------
 * 【它补的是什么】离线包只带依赖 + 可选运行时；旧的「带走/自复制」只导出 bundle JSON。
 * 真正"把云枢带走"是两种包：
 *   · full  —— 母体完全无缺迁移：代码 + 前端产物 + 文档 + 运行期数据 + 环境（装完等价原机）
 *   · clone —— 独立分身：同一套代码/依赖 + 最小数据骨架 + 轮换令牌的 .env（能独立干活）
 * 后端：`agent/subagent/takeaway_build.py`（detached 构建、单飞、可取消）+ `routes_takeaway.py`。
 * 判定权威在后端（status 由 pid + 日志标记 + 产物是否存在决定），前端只展示、不自己猜。
 *
 * 【下载必须走 hubDownload】`/api/takeaway/<profile>/download` 受 require_token 保护，
 * 浏览器 `<a href download>` 不带 Authorization ⇒ 必 401（口径 §21）。
 */
import { useCallback, useEffect, useState } from 'react'
import { Download, Loader2, Package, RefreshCw, Square, X } from 'lucide-react'
import { Button, Card, Checkbox } from './ui'
import { ErrorBox, hubDownload, hubGet, hubPost } from '@/pages/hub/components/ui'
import {
  TAKEAWAY_BUILD,
  TAKEAWAY_CANCEL,
  TAKEAWAY_DOWNLOAD,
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
  options?: Record<string, boolean>
}

/** 选项文案（只解释"带了会怎样 / 不带会怎样"，不重复字段名） */
const OPTION_TEXT: Record<string, { label: string; hint: string }> = {
  include_env: {
    label: '把 .env 打进包',
    hint: '含密钥：只走离线介质，不要上传；独立分身会轮换 FLASK_API_TOKEN（模型密钥保留）',
  },
  with_audit: {
    label: '带审计链',
    hint: '约 100 MB；不带则新环境「操作审计」没有历史（治理页会少数据）',
  },
  with_lifetrace: {
    label: '带长期记忆（lifetrace）',
    hint: '本机约 140 MB / 31 万文件，打包明显变慢；不带则新环境没有旧记忆',
  },
  with_health: { label: '带健康历史', hint: '约 85 MB；不带则健康趋势从空白开始' },
  with_replays: { label: '带回放数据', hint: '排障现场；一般不必带' },
}

const STATUS_TEXT: Record<string, string> = {
  idle: '尚未构建',
  running: '构建中',
  done: '已生成',
  failed: '构建失败',
  cancelled: '已取消',
  invalid: '参数无效',
}

function human(n?: number): string {
  const v = Number(n || 0)
  if (!v) return '—'
  if (v < 1024 * 1024) return (v / 1024).toFixed(0) + ' KB'
  return (v / 1024 / 1024).toFixed(1) + ' MB'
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

export default function TakeawayPacks() {
  const [profiles, setProfiles] = useState<ProfileMeta[]>([])
  const [statuses, setStatuses] = useState<Record<string, TakeawayStatus>>({})
  const [opts, setOpts] = useState<Record<string, Record<string, boolean>>>({})
  const [busy, setBusy] = useState('')
  const [err, setErr] = useState('')

  const load = useCallback(async () => {
    try {
      const r = await hubGet<{ profiles?: ProfileMeta[] }>(TAKEAWAY_PROFILES)
      const list = Array.isArray(r?.profiles) ? r.profiles : []
      setProfiles(list)
      setOpts((prev) => {
        const next = { ...prev }
        for (const p of list) {
          if (!next[p.profile]) next[p.profile] = { ...(p.defaults || {}) }
        }
        return next
      })
      setErr('')
    } catch (e) {
      setErr('读取带走包类型失败：' + (e instanceof Error ? e.message : String(e)))
    }
  }, [])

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

  const build = async (profile: string) => {
    setBusy(profile); setErr('')
    try {
      await hubPost(TAKEAWAY_BUILD(profile), opts[profile] || {})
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

  const download = async (profile: string) => {
    setErr('')
    try {
      await hubDownload(TAKEAWAY_DOWNLOAD(profile), `yunshu-${profile}-takeaway.tar.gz`)
    } catch (e) {
      setErr('下载失败：' + (e instanceof Error ? e.message : String(e)))
    }
  }

  return (
    <div className="mb-4" data-testid="takeaway-packs">
      <div className="mb-1 flex items-center gap-2">
        <Package size={14} className="text-primary" />
        <span className="text-ui font-medium text-slate-200">带走：两种包</span>
        <span className="text-caption text-slate-500">
          母体完整迁移（装完等价原机）/ 独立分身（能独立干活）。构建在后台跑，可取消。
        </span>
      </div>
      <p className="mb-2 text-micro leading-5 text-slate-500">
        下面「导出 bundle」只是**种子**（分身配置几十 KB），不含代码/环境/数据；真正带走云枢用这两张卡。
        详细口径见 <code className="text-cyan-400">docs/ui/带走与自复制说明.md</code>。
      </p>
      {err && <ErrorBox message={err} />}

      <div className="grid gap-3 md:grid-cols-2">
        {(profiles.length ? profiles : []).map((p) => {
          const st = statuses[p.profile] || {}
          const running = st.status === 'running'
          return (
            <Card key={p.profile} title={p.label} data-testid={`takeaway-card-${p.profile}`}>
              <p className="text-caption leading-5 text-slate-400">{p.desc}</p>
              <div className="mt-2 space-y-1">
                {(p.options || []).map((key) => {
                  const text = OPTION_TEXT[key]
                  if (!text) return null
                  return (
                    <Checkbox
                      key={key}
                      size="sm"
                      label={text.label}
                      hint={text.hint}
                      checked={Boolean((opts[p.profile] || {})[key])}
                      onChange={(e) => setOpts((prev) => ({
                        ...prev,
                        [p.profile]: { ...(prev[p.profile] || {}), [key]: e.target.checked },
                      }))}
                      disabled={running}
                    />
                  )
                })}
              </div>
              <div className="mt-2 flex flex-wrap items-center gap-2 text-caption">
                <span className={tone(st.status)} data-testid={`takeaway-status-${p.profile}`}>
                  {STATUS_TEXT[st.status || 'idle'] || st.status}
                  {running && st.stage ? ` · ${st.stage}` : ''}
                </span>
                {st.artifact_name && (
                  <span className="text-slate-500">
                    {st.artifact_name}（{human(st.size_bytes)}）
                  </span>
                )}
                {/* idle 的 detail 与状态文案同义（"尚未构建"），别重复显示两遍 */}
                {!running && st.detail && st.detail !== (STATUS_TEXT[st.status || 'idle'] || '') && (
                  <span className="text-slate-500">{st.detail}</span>
                )}
              </div>
              <div className="mt-2 flex flex-wrap items-center gap-2">
                <Button
                  type="button" variant="primary" size="sm"
                  onClick={() => void build(p.profile)} disabled={running || busy === p.profile}
                  data-testid={`takeaway-build-${p.profile}`}
                  hint={running ? '正在构建：等它结束或点取消' : '在后台构建这个包（不阻塞页面）'}
                >
                  {busy === p.profile || running
                    ? <Loader2 size={13} className="animate-spin" />
                    : <Package size={13} />} 构建
                </Button>
                {running && (
                  <Button type="button" variant="default" size="sm"
                    onClick={() => void cancel(p.profile)} data-testid={`takeaway-cancel-${p.profile}`}
                    hint="按进程树取消这次构建（已生成的部分会被丢弃）">
                    <Square size={12} /> 取消
                  </Button>
                )}
                {st.status === 'done' && (
                  <Button type="button" variant="accent" size="sm"
                    onClick={() => void download(p.profile)} data-testid={`takeaway-download-${p.profile}`}
                    hint="下载 tar.gz（受保护路由，带令牌下载）">
                    <Download size={13} /> 下载
                  </Button>
                )}
                <Button type="button" variant="default" size="sm"
                  onClick={() => void refresh(p.profile)} hint="刷新状态（不会重新构建）">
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
              {p.profile === 'full' && running && (
                <p className="mt-2 text-micro text-amber-300/90">
                  母体迁移会复制约 250 MB / 7500 个文件并打 tar（本机约 45s；机器忙时更久）。
                </p>
              )}
            </Card>
          )
        })}
      </div>
      <p className="mt-2 text-micro text-slate-600">
        安全：勾了「把 .env 打进包」的产物含明文密钥，只走离线介质；独立分身的 FLASK_API_TOKEN 会被轮换。
      </p>
    </div>
  )
}
