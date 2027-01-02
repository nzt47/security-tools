/**
 * 带走包里的「离线依赖」块（2026-12-06：从分身行操作搬进来）
 * ------------------------------------------------------------------
 * 搬过来的原因：分身行操作的「离线包 / 构建 / 随包带运行时」产出的是**离线包**（依赖 + 可选
 * CPython），而「带走包」现在能把它们打进整包（目录里的 offline_wheelhouse / offline_runtime）。
 * 两处并存会让用户以为要打两次包 ⇒ 能力并进带走包，分身行只留详情/热更新/编辑角色。
 *
 * 这里做三件事：
 *   ① 选一个**已构建的离线包**（带走包构建时从它复制 wheelhouse/runtime）——本组件只负责
 *      "构建/下载离线包"那一半，选择器在父组件（TakeawayPacks）里；
 *   ② 选一个分身 → 后台构建它的离线包（联网下载依赖，几分钟；单飞、可取消）；
 *   ③ 下载该分身最近一次离线包（受保护路由 ⇒ hubDownload，不用 <a href>）。
 *
 * 口径：成败由后端状态决定（running/done/failed），前端不猜；构建是 detached 进程，
 * 取消只能按 pid 树 kill（接口已做这条）。平台限制（随包 CPython 只对 Windows x64 有意义）
 * 由后端如实拒绝，前端只提示。
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import { Download, Loader2, PackagePlus, RefreshCw, Square } from 'lucide-react'
import { Button, Checkbox, Notice, Select } from './ui'
import { hubDownload, hubGet, hubPost } from '@/pages/hub/components/ui'
import {
  subagentOfflinePack,
  subagentOfflinePackBuild,
  subagentOfflinePackBuildCancel,
} from '@/api/endpoints'

/** 已构建离线包的摘要（后端 data/exports/_offline_build 扫出来的一行） */
export interface OfflinePackInfo {
  name: string
  bytes: number
  built_at?: string
  version?: string
  runtime_embedded?: boolean
  wheelhouse_ready?: boolean
  /** 是否缺当前 requirements 的依赖（true = 复用它会被服务端 409 拦下） */
  stale?: boolean
}

interface BuildStatus {
  status?: string
  stage?: string
  detail?: string
}

const STATUS_TEXT: Record<string, string> = {
  idle: '尚未构建',
  running: '构建中',
  done: '已生成',
  failed: '构建失败',
  cancelled: '已取消',
  invalid: '参数无效',
}

export default function TakeawayOfflineDeps({
  bundles, packs, onChanged,
}: {
  /** 可选分身（catalog.resources.bundles） */
  bundles: string[]
  /** 已构建离线包（catalog.resources.offline_packs） */
  packs: OfflinePackInfo[]
  /** 离线包构建完成后刷新目录资源（新包会出现在每张卡的选择器里） */
  onChanged: () => void
}) {
  const [name, setName] = useState('')
  const [bundlePython, setBundlePython] = useState(false)
  const [build, setBuild] = useState<BuildStatus>({})
  const [busy, setBusy] = useState('')
  const [err, setErr] = useState('')
  const [msg, setMsg] = useState('')
  // 【2027-01-02】下载取回期间显示进度并同步防重入（与父组件 TakeawayPacks 的下载按钮同一口径）
  const [dl, setDl] = useState<{ loaded: number; total: number | null } | null>(null)
  const downloadRef = useRef(false)

  useEffect(() => {
    if (!name && bundles.length) setName(bundles[0])
  }, [bundles, name])

  const running = build.status === 'running'

  // 【2026-12-13 修「卡片一直在跳动」】父组件传进来的 onChanged 是**行内箭头**（每次渲染都是新函数），
  // 而 refresh 的 useCallback 依赖它 ⇒ 父组件只要因为任何原因重渲染（例如 5s 状态轮询），
  // refresh 就换一个身份 ⇒ 下面的 useEffect([name, refresh]) 重跑 ⇒ setBuild({})（闪回「尚未构建」）
  // ⇒ 拿到 done 又调 onChanged() ⇒ loadCatalog() 改 state ⇒ 父组件再渲染……**自激振荡**。
  // 真机实测：同一个 /offline_pack/build 状态 GET 每秒 4~5 次，卡片文本在「尚未构建 / 已生成」之间跳。
  // 修法：回调存 ref（刷新函数不再依赖它）+ 「done」只在**状态跃迁**时通知一次。
  const onChangedRef = useRef(onChanged)
  useEffect(() => { onChangedRef.current = onChanged }, [onChanged])
  const notifiedRef = useRef(false)

  const refresh = useCallback(async (who: string) => {
    if (!who) return
    try {
      const r = await hubGet<{ build?: BuildStatus }>(subagentOfflinePackBuild(who))
      const st = r?.build || {}
      setBuild(st)
      if (st.status === 'done') {
        if (!notifiedRef.current) {
          notifiedRef.current = true
          onChangedRef.current?.()
        }
      } else {
        notifiedRef.current = false
      }
    } catch (e) {
      setErr('查状态失败：' + (e instanceof Error ? e.message : String(e)))
    }
  }, [])

  useEffect(() => {
    if (!name) return
    notifiedRef.current = false
    setBuild({})
    void refresh(name)
  }, [name, refresh])

  useEffect(() => {
    if (!running || !name) return
    const timer = setInterval(() => { void refresh(name) }, 5000)
    return () => clearInterval(timer)
  }, [running, name, refresh])

  const submit = async () => {
    if (!name) { setErr('先选一个分身（没有分身就先新建）'); return }
    setBusy('build'); setErr(''); setMsg('')
    try {
      const r = await hubPost<{ ok?: boolean; error?: string }>(subagentOfflinePackBuild(name),
        { bundle_python: bundlePython })
      if (r?.ok === false) { setErr('构建未提交：' + (r.error || 'ok=false')); return }
      setMsg('已提交后台构建（联网下载依赖，几分钟）；点「刷新」看进度')
      void refresh(name)
    } catch (e) {
      setErr('提交构建失败：' + (e instanceof Error ? e.message : String(e)))
    } finally { setBusy('') }
  }

  const cancel = async () => {
    setBusy('cancel'); setErr(''); setMsg('')
    try {
      const r = await hubPost<{ ok?: boolean; error?: string }>(subagentOfflinePackBuildCancel(name), {})
      if (r?.ok === false) { setErr('取消失败：' + (r.error || 'ok=false')); return }
      setMsg('已取消构建（可重新提交）')
      void refresh(name)
    } catch (e) {
      setErr('取消构建失败：' + (e instanceof Error ? e.message : String(e)))
    } finally { setBusy('') }
  }

  const download = async () => {
    if (!name) return
    if (downloadRef.current) return
    downloadRef.current = true
    setBusy('download'); setErr(''); setMsg('')
    setDl({ loaded: 0, total: null })
    try {
      await hubDownload(subagentOfflinePack(name), name + '-offline-pack.tar.gz',
        (loaded, total) => { setDl({ loaded, total }) })
      setMsg('已交给浏览器保存：' + name + '-offline-pack.tar.gz（可在浏览器下载栏查看）')
    } catch (e) {
      setErr('下载离线包失败：' + (e instanceof Error ? e.message : String(e)))
    } finally {
      downloadRef.current = false
      setDl(null)
      setBusy('')
    }
  }

  return (
    <div className="mt-3 rounded-md border border-border bg-slate-900/40 p-3" data-testid="takeaway-offline-deps">
      <div className="mb-1 flex flex-wrap items-center gap-2">
        <span className="text-ui font-medium text-slate-200">离线包来源与管理（两种包都用）</span>
        <span className="text-micro text-slate-500">
          <strong>带不带看下面的内容目录</strong>；这里只负责构建/下载离线包，构建完在<strong>每张构建卡里各自选</strong>从哪个包复制。
          没有就现场构建（联网下载依赖，几分钟）。
        </span>
      </div>

      {packs.length === 0 && (
        <p className="mb-2 text-micro leading-5 text-amber-300/90">
          还没有已构建的离线包。full（母体完整迁移）默认要带<strong>依赖与运行时</strong>，现在构建会失败；
          先在下面选一个分身构建（目标机免装 Python 请勾「随包带运行时」）。
        </p>
      )}
      {packs.length > 0 && !packs.some((p) => p.runtime_embedded) && (
        <p className="mb-2 text-micro leading-5 text-amber-300/90">
          现有离线包都<strong>不含 CPython 运行时</strong>：full 默认带「随包 CPython」，构建会失败；
          请勾「随包带运行时」重建一个，或取消勾选离线条目。
        </p>
      )}

      <div className="flex flex-wrap items-center gap-2 text-caption">
        <span>构建/下载某个分身的离线包</span>
        <Select
          size="sm"
          className="w-auto min-w-[10rem]"
          value={name}
          onChange={setName}
          aria-label="选择要构建离线包的分身"
          data-testid="takeaway-offline-subagent-select"
          placeholder={bundles.length ? '选一个分身' : '（暂无分身）'}
          options={bundles.map((b) => ({ value: b, label: b }))}
        />
        <Checkbox
          checked={bundlePython}
          onChange={(e) => setBundlePython(e.target.checked)}
          disabled={running}
          label="随包带运行时（目标机免装 Python）"
          hint={'勾上会把 CPython 3.12 + pip 一起打进离线包：目标机没装 Python 也能装（包大约多 40 MB）。只在 Windows x64 目标上有意义。'}
        />
        <Button type="button" variant="default" size="sm" onClick={() => void submit()}
          disabled={busy !== '' || running || !name}
          data-testid="takeaway-offline-build"
          hint="在服务后台构建该分身的离线包（联网下载依赖，几分钟）">
          {busy === 'build' ? <Loader2 size={12} className="animate-spin" /> : <PackagePlus size={12} />} 构建离线包
        </Button>
        {running && (
          <Button type="button" variant="default" size="sm" onClick={() => void cancel()}
            disabled={busy !== ''} data-testid="takeaway-offline-cancel"
            hint="按进程树取消这次构建（已生成的部分会被丢弃）">
            <Square size={11} /> 取消
          </Button>
        )}
        <Button type="button" variant="default" size="sm" onClick={() => void refresh(name)}
          disabled={!name} hint="刷新构建状态（不会重新构建）">
          <RefreshCw size={11} /> 刷新
        </Button>
        <Button type="button" variant="default" size="sm" onClick={() => void download()}
          disabled={busy !== '' || !name}
          data-testid="takeaway-offline-download"
          hint={busy === 'download' ? undefined : '下载该分身最近一次构建的离线包（受保护路由，带令牌下载）；大包要先取回再交给浏览器保存'}
          title={busy === 'download' ? '正在取回离线包，完成后自动交给浏览器保存（请勿重复点击）' : undefined}>
          {busy === 'download' ? <Loader2 size={12} className="animate-spin" /> : <Download size={12} />} 离线包
        </Button>
        {name && (
          <span className="text-micro text-slate-500">
            {STATUS_TEXT[build.status || 'idle'] || build.status}
            {running && build.stage ? ' · ' + build.stage : ''}
            {!running && build.detail ? ' · ' + build.detail : ''}
          </span>
        )}
      </div>

      {busy === 'download' && dl && (
        <div className="mt-1 text-micro text-cyan-300" role="status" data-testid="takeaway-offline-downloading">
          正在取回离线包，请勿重复点击；取完自动交给浏览器保存。
          {dl.loaded > 0 ? ' 已取回 ' + (dl.loaded / 1048576).toFixed(1) + ' MB' : ''}
          {dl.total ? ' / ' + (dl.total / 1048576).toFixed(1) + ' MB（' + Math.min(100, Math.round((dl.loaded / dl.total) * 100)) + '%）' : ''}
        </div>
      )}
      {msg && <div className="mt-1 text-micro text-emerald-300">{msg}</div>}
      {err && <Notice tone="danger" size="sm" className="mt-1 text-micro">{err}</Notice>}
    </div>
  )
}
