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
import { useCallback, useEffect, useState } from 'react'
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

function human(n?: number | null): string {
  const v = Number(n || 0)
  if (!v) return '—'
  if (v < 1024) return v.toFixed(0) + ' B'
  if (v < 1024 * 1024) return (v / 1024).toFixed(0) + ' KB'
  return (v / 1024 / 1024).toFixed(1) + ' MB'
}

export default function TakeawayOfflineDeps({
  bundles, packs, selectedPack, onSelectPack, onChanged,
}: {
  /** 可选分身（catalog.resources.bundles） */
  bundles: string[]
  /** 已构建离线包（catalog.resources.offline_packs） */
  packs: OfflinePackInfo[]
  /** 父组件当前选中的离线包名（带走包构建时用它） */
  selectedPack: string
  onSelectPack: (name: string) => void
  /** 离线包构建完成后刷新目录资源（新包会出现在下拉里） */
  onChanged: () => void
}) {
  const [name, setName] = useState('')
  const [bundlePython, setBundlePython] = useState(false)
  const [build, setBuild] = useState<BuildStatus>({})
  const [busy, setBusy] = useState('')
  const [err, setErr] = useState('')
  const [msg, setMsg] = useState('')

  useEffect(() => {
    if (!name && bundles.length) setName(bundles[0])
  }, [bundles, name])

  const running = build.status === 'running'

  const refresh = useCallback(async (who: string) => {
    if (!who) return
    try {
      const r = await hubGet<{ build?: BuildStatus }>(subagentOfflinePackBuild(who))
      const st = r?.build || {}
      setBuild(st)
      if (st.status === 'done') onChanged()
    } catch (e) {
      setErr('查状态失败：' + (e instanceof Error ? e.message : String(e)))
    }
  }, [onChanged])

  useEffect(() => {
    if (!name) return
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
    setBusy('download'); setErr(''); setMsg('')
    try {
      await hubDownload(subagentOfflinePack(name), name + '-offline-pack.tar.gz')
      setMsg('已开始下载：' + name + '-offline-pack.tar.gz')
    } catch (e) {
      setErr('下载离线包失败：' + (e instanceof Error ? e.message : String(e)))
    } finally { setBusy('') }
  }

  const chosen = packs.find((p) => p.name === selectedPack)

  return (
    <div className="mt-3 rounded-md border border-border bg-slate-900/40 p-3" data-testid="takeaway-offline-deps">
      <div className="mb-1 flex flex-wrap items-center gap-2">
        <span className="text-ui font-medium text-slate-200">离线依赖与运行时</span>
        <span className="text-micro text-slate-500">
          勾了目录里的「离线依赖 / 随包 CPython」时，从下面选一个**已构建的离线包**复制；
          没有就现场构建（联网下载依赖，几分钟）。
        </span>
      </div>

      {packs.length === 0 && (
        <p className="mb-2 text-micro leading-5 text-amber-300/90">
          还没有已构建的离线包。full（母体完整迁移）默认要带**依赖与运行时**，现在构建会失败；
          先在下面选一个分身构建（目标机免装 Python 请勾「随包带运行时」）。
        </p>
      )}
      {packs.length > 0 && !packs.some((p) => p.runtime_embedded) && (
        <p className="mb-2 text-micro leading-5 text-amber-300/90">
          现有离线包都**不含 CPython 运行时**：full 默认带「随包 CPython」，构建会失败；
          请勾「随包带运行时」重建一个，或取消勾选离线条目。
        </p>
      )}
      <div className="mb-2 flex flex-wrap items-center gap-2 text-caption text-slate-300">
        <span>复用的离线包</span>
        <Select
          size="sm"
          className="w-auto min-w-[16rem]"
          hidePlaceholder
          value={selectedPack}
          onChange={onSelectPack}
          aria-label="选择带走包复用的离线包"
          data-testid="takeaway-offline-pack-select"
          options={[
            // 空值 = 自动复用最新可用包（full 默认带离线条目）；真要"不带"请取消勾选离线条目
            { label: '自动（最新可用离线包）', value: '' },
            ...packs.map((p) => ({
              value: p.name,
              label: p.name + ' · ' + human(p.bytes)
                + (p.runtime_embedded ? ' · 含运行时' : '')
                + (p.wheelhouse_ready ? '' : ' · 依赖不完整'),
            })),
          ]}
        />
        {chosen && (
          <span className="text-micro text-slate-500">
            {chosen.version ? 'v' + chosen.version + ' · ' : ''}
            {chosen.built_at || '构建时间未知'}
            {chosen.wheelhouse_ready ? '' : '（缺 wheelhouse/requirements.lock）'}
          </span>
        )}
      </div>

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
          hint="下载该分身最近一次构建的离线包（受保护路由，带令牌下载）">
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

      {msg && <div className="mt-1 text-micro text-emerald-300">{msg}</div>}
      {err && <Notice tone="danger" size="sm" className="mt-1 text-micro">{err}</Notice>}
    </div>
  )
}
