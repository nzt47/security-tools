/**
 * 分身行操作 —— 详情 / 热更新 / 编辑角色 / 离线包（4 条）
 * ------------------------------------------------------------------
 *   GET  /api/subagent/<name>             分身详情
 *   POST /api/subagent/<name>/reload      热更新配置（「编辑角色」复用它，只发角色三字段）
 *   GET  /api/subagent/<name>/offline_pack 下载预构建离线包（tar.gz）
 *
 * 【为什么不放"执行"按钮】后端 api_subagent_execute 的 docstring 明写：
 * 「本端点走 SubagentContainer.execute() —— 设计上保持"占位骨架"（不调 LLM、
 * 不做委派协议），只回一段占位文案，供集成测试验证容器链路。需要真执行请用
 * /api/subagent/<name>/delegate」。给占位骨架做按钮等于让用户以为分身真的干了活。
 * 真执行入口是「委派」（delegate），已在组装台里接线。
 */
import { useState } from 'react'
import { Download, Info, Loader2, PackagePlus, PenLine, RefreshCw } from 'lucide-react'
import { Button, Checkbox, CodeBlock, hubDownload, hubGet, hubPost, Notice } from '../components/ui'
import SubagentRoleEditor, { type RoleEditorCatalog, type RoleEditorRole } from '@/components/SubagentRoleEditor'
import {
  subagentByName, subagentOfflinePack, subagentOfflinePackBuild,
  subagentOfflinePackBuildCancel, subagentReload,
} from '@/api/endpoints'

/** 包清单摘要 → 人话（版本 / wheel 数 / 自检结论 / 缺件数）；没有清单就不显示 */
function packVersionText(m?: { version?: string; wheels?: number; verify_status?: string; missing?: string[] } | null): string {
  if (!m || !m.version) return ''
  const parts = ['v' + m.version]
  if (typeof m.wheels === 'number') parts.push(m.wheels + ' wheels')
  if (m.verify_status) parts.push('自检 ' + m.verify_status)
  if (m.missing?.length) parts.push('缺 ' + m.missing.length + ' 项')
  return '（' + parts.join(' · ') + '）'
}

export default function SubagentRowActions({
  name, role, catalog, onChanged,
}: {
  name: string
  /** 该分身当前的角色投影（编辑弹窗用它预填模板/档位；**不含正文**） */
  role?: RoleEditorRole
  /** 部署级角色词表 + 方案库（随列表一起返回，不另发请求） */
  catalog?: RoleEditorCatalog
  /** 角色保存成功后的回调（页面据此重拉列表，回读生效徽章） */
  onChanged?: () => void
}) {
  const [busy, setBusy] = useState('')
  const [err, setErr] = useState('')
  const [msg, setMsg] = useState('')
  const [detail, setDetail] = useState<Record<string, unknown> | null>(null)
  const [confirmReload, setConfirmReload] = useState(false)
  const [roleOpen, setRoleOpen] = useState(false)
  // 离线包一键构建（2026-12-03）：POST 提交后台构建，再点一次查状态
  const [buildState, setBuildState] = useState<'idle' | 'running' | 'done' | 'failed'>('idle')
  const [buildMsg, setBuildMsg] = useState('')
  // 是否随包带 CPython 运行时（2026-12-04：构建前由用户勾选，不再固定 false）
  const [bundlePython, setBundlePython] = useState(false)
  // 上一次构建的包清单摘要（版本/覆盖度/自检；完成或查状态后上屏）
  const [manifest, setManifest] = useState<{ version?: string; wheels?: number; verify_status?: string; missing?: string[] } | null>(null)

  const fail = (label: string, e: unknown) => setErr(label + '：' + (e instanceof Error ? e.message : String(e)))

  const openDetail = async () => {
    setBusy('detail'); setErr(''); setMsg(''); setDetail(null)
    try {
      const r = await hubGet<Record<string, unknown>>(subagentByName(name))
      setDetail(r)
    } catch (e) { fail('读取分身详情失败', e) } finally { setBusy('') }
  }

  const reload = async () => {
    setBusy('reload'); setErr(''); setMsg('')
    try {
      const r = await hubPost<{ ok?: boolean; error?: string; message?: string }>(subagentReload(name), {})
      if (r?.ok === false) { setErr('热更新失败：' + (r.error || 'ok=false')); return }
      setMsg('已热更新：' + name + (r?.message ? '（' + r.message + '）' : ''))
      setConfirmReload(false)
    } catch (e) { fail('热更新失败', e) } finally { setBusy('') }
  }

  /** 下载离线包：必须走带鉴权的 fetch（<a href> 不带 Authorization ⇒ 401「需要权限」） */
  const downloadPack = async () => {
    setBusy('download'); setErr(''); setMsg('')
    try {
      await hubDownload(subagentOfflinePack(name), name + '.tar.gz')
      setMsg('已开始下载：' + name + '.tar.gz')
    } catch (e) { fail('下载离线包失败', e) } finally { setBusy('') }
  }

  /** 提交构建；已在构建中时改为「查状态」（同名单飞，后端会 409） */
  const buildPack = async () => {
    setBusy('build'); setErr(''); setBuildMsg('')
    try {
      if (buildState === 'running') {
        const s = await hubGet<{
          build?: { status?: string; detail?: string; stage?: string; manifest?: typeof manifest }
        }>(subagentOfflinePackBuild(name))
        const st = s?.build?.status || 'unknown'
        if (s?.build?.manifest && Object.keys(s.build.manifest).length) setManifest(s.build.manifest)
        if (st === 'done') {
          setBuildState('done')
          setBuildMsg('离线包已生成，点「离线包」下载' + packVersionText(s?.build?.manifest))
          return
        }
        if (st === 'failed') { setBuildState('failed'); setErr('构建失败：' + (s?.build?.detail || '详见 build.log')); return }
        if (st === 'cancelled') { setBuildState('idle'); setBuildMsg('构建已取消（可重新提交）'); return }
        // 阶段只做提示：日志尾行推断，不参与成败判定
        setBuildMsg('构建中…' + (s?.build?.stage ? '（' + s.build.stage + '）' : ''))
        return
      }
      const r = await hubPost<{ ok?: boolean; error?: string }>(subagentOfflinePackBuild(name), { bundle_python: bundlePython })
      if (r?.ok === false) { setErr('构建未提交：' + (r.error || 'ok=false')); return }
      setBuildState('running')
      setBuildMsg('已提交后台构建（几分钟，' + (bundlePython ? '随包带运行时' : '不带运行时') + '）；完成后再点「构建中」查状态')
    } catch (e) { fail('构建离线包失败', e) } finally { setBusy('') }
  }

  /** 取消构建：按 pid 树 kill（成功记 cancelled，不会显示成失败） */
  const cancelBuild = async () => {
    setBusy('cancel'); setErr(''); setBuildMsg('')
    try {
      const r = await hubPost<{ ok?: boolean; error?: string; build?: { status?: string } }>(
        subagentOfflinePackBuildCancel(name), {})
      if (r?.ok === false) { setErr('取消失败：' + (r.error || 'ok=false')); return }
      setBuildState('idle')
      setBuildMsg('已取消构建（可重新提交）')
    } catch (e) { fail('取消构建失败', e) } finally { setBusy('') }
  }

  const loading = busy !== ''

  return (
    <div className="flex flex-col gap-1">
      <div className="flex flex-wrap items-center justify-end gap-1">
        <Button type="button" variant="default" size="xs" onClick={() => void openDetail()} disabled={loading} aria-label={'分身详情 ' + name}>
          {busy === 'detail' ? <Loader2 size={10} className="animate-spin" /> : <Info size={10} />} 详情
        </Button>
        <Button
          type="button"
          variant="default" size="xs"
          onClick={() => setConfirmReload((v) => !v)}
          disabled={loading}
          aria-label={'热更新 ' + name}
        >
          <RefreshCw size={10} /> 热更新
        </Button>
        <Button
          type="button"
          variant="default" size="xs"
          onClick={() => setRoleOpen(true)}
          disabled={loading}
          aria-label={'编辑角色 ' + name}
          data-testid={'subagent-edit-role-' + name}
        >
          <PenLine size={10} /> 编辑角色
        </Button>
        {/* 离线包下载：**不能**用 <a href>（浏览器不带 Authorization ⇒ 401「需要权限」），
            走 hubDownload：带 token 取回二进制再落盘 */}
        <Button
          type="button" variant="default" size="xs"
          onClick={() => void downloadPack()}
          disabled={loading}
          aria-label={'下载离线包 ' + name}
        >
          {busy === 'download' ? <Loader2 size={10} className="animate-spin" /> : <Download size={10} />} 离线包
        </Button>
        {/* 随包带运行时（2026-12-04）：构建前勾选；只在 Windows 目标有意义（后端会如实拒绝） */}
        <Checkbox
          checked={bundlePython}
          onChange={(e) => setBundlePython(e.target.checked)}
          disabled={loading || buildState === 'running'}
          label="随包带运行时（目标机免装 Python）"
          hint={'勾上会把 CPython 3.12 + pip 一起打进离线包：目标机没装 Python 也能装（包大约多 12 MB）。不勾则目标机要自备 Python 3.12（64 位）；依赖仍然离线装、不联网。只在目标是 Windows x64 时有意义（Linux 目标请用目标机自带解释器）。'}
          aria-label={'随包带运行时 ' + name}
        />
        {/* 一键构建（2026-12-03）：服务侧后台跑 scripts/build_offline_pack.py，不在请求里构建 */}
        <Button
          type="button" variant="default" size="xs"
          onClick={() => void buildPack()}
          disabled={loading}
          aria-label={'构建离线包 ' + name}
          data-testid={'subagent-build-pack-' + name}
          title="在服务后台构建离线包（联网下载依赖，几分钟）"
        >
          {busy === 'build' ? <Loader2 size={10} className="animate-spin" /> : <PackagePlus size={10} />}
          {buildState === 'running' ? '构建中' : '构建'}
        </Button>
        {/* 取消（2026-12-04）：构建是 detached 进程，只能按 pid 树 kill */}
        {buildState === 'running' && (
          <Button
            type="button" variant="danger-outline" size="xs"
            onClick={() => void cancelBuild()}
            disabled={loading}
            aria-label={'取消构建 ' + name}
          >
            {busy === 'cancel' ? <Loader2 size={10} className="animate-spin" /> : null} 取消
          </Button>
        )}
      </div>

      {buildMsg && <div className="text-micro text-slate-400" data-testid="offline-pack-build-msg">{buildMsg}</div>}
      {manifest?.version && (
        <div className="text-micro text-slate-500" data-testid="offline-pack-version">
          上次构建{packVersionText(manifest)}
        </div>
      )}

      {confirmReload && (
        <div className="flex flex-wrap items-center justify-end gap-1 rounded-sm border border-amber-900/50 bg-amber-500/5 px-1.5 py-1">
          <span className="text-micro text-amber-300">热更新会重载该分身的配置（进行中的任务不受影响）。确定？</span>
          <Button type="button" variant="default" size="xs" onClick={() => void reload()} disabled={loading} aria-label={'确认热更新 ' + name}>
            {busy === 'reload' ? <Loader2 size={10} className="animate-spin" /> : null} 确认
          </Button>
          <Button type="button" variant="default" size="xs" onClick={() => setConfirmReload(false)}>取消</Button>
        </div>
      )}

      <SubagentRoleEditor
        name={name}
        open={roleOpen}
        role={role}
        catalog={catalog}
        onClose={() => setRoleOpen(false)}
        onSubmit={(payload) => hubPost<{ ok?: boolean; error?: string }>(subagentReload(name), payload)}
        onSaved={() => { setMsg('角色已更新：' + name); onChanged?.() }}
      />

      {err && <Notice tone="danger" size="sm" className="text-micro">{err}</Notice>}
      {msg && <Notice tone="success" size="sm" className="text-micro">{msg}</Notice>}
      {detail && (
        <div>
          <div className="mb-1 flex items-center justify-end">
            <Button type="button" variant="default" size="xs" onClick={() => setDetail(null)}>关闭详情</Button>
          </div>
          <CodeBlock maxH={224}>{JSON.stringify(detail, null, 2)}</CodeBlock>
        </div>
      )}
    </div>
  )
}