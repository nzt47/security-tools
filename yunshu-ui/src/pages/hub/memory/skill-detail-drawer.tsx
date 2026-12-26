/**
 * 技能详情抽屉 —— 每个技能行上「运行 / 反馈 / 重复」这一侧的管理面
 * ------------------------------------------------------------------
 * 这 7 个端点此前一条都没接线（扫描器 2026-10-17 修完箭头函数常量后仍然如此）：
 *   instruction(GET)       skill.md 正文（Layer 2 按需加载）
 *   scripts(GET)           脚本清单（Layer 3 元信息，不加载代码）
 *   execute(POST)          沙箱执行某个脚本（结果才进上下文，代码不进）
 *   param-stats(GET)       参数级执行统计 + 需要回避的参数
 *   feedback(GET/POST)     反馈聚合统计 / 提交一条反馈
 *   optimize-with-feedback(POST)  按反馈一键调参
 *   duplicates(GET)        与指定技能重复的其他技能
 *
 * 【为什么不塞进「评审-评估」那张表】
 *   评审面回答的是「这个技能能不能用」，这里回答的是「它用得怎么样、跑起来什么结果」。
 *   两者的数据源、刷新节奏（评审=事件驱动，运行=点开即拉）都不同，
 *   混在一张表里会让「刚点了哪个按钮」这类上下文丢失。
 */
import { useCallback, useEffect, useState } from 'react'
import {
  AlertTriangle, CheckCircle2, Copy, FileCode, Gauge, Loader2, MessageSquare,
  Play, RefreshCw, ScrollText, X,
} from 'lucide-react'
import { Button, Checkbox, CodeBlock, ErrorBox, hubGet, hubPost, Input, ModalBase, RowButton, Select, Tabs, Textarea } from '../components/ui'
import {
  SKILL_CONTENT,
  SKILLS_MGMT_ASSESS_MERGE_SAFE,
  SKILLS_MGMT_ASSESS_MERGE_UNDO,
  skillDuplicates, skillExecute, skillFeedback, skillInstruction,
  skillNodeAssets, skillNodeRun,
  skillOptimizeWithFeedback, skillParamStats, skillScripts,
} from '@/api/endpoints'

const BTN = 'inline-flex items-center gap-1 rounded-md border border-slate-700 px-2 py-1 text-caption text-slate-300 transition-colors hover:bg-slate-800 hover:text-slate-200 disabled:cursor-not-allowed disabled:opacity-50'


type Tab = 'instruction' | 'scripts' | 'params' | 'feedback' | 'duplicates'

const TABS: { key: Tab; label: string; icon: typeof FileCode; hint: string }[] = [
  { key: 'instruction', label: '使用说明', icon: ScrollText, hint: 'skill.md 正文（Layer 2 按需加载）' },
  { key: 'scripts', label: '脚本 / 执行', icon: FileCode, hint: '脚本清单 + 沙箱执行（代码不进上下文，只有结果进）' },
  { key: 'params', label: '参数统计', icon: Gauge, hint: '参数级执行统计 · 需要回避的参数 · 按反馈一键调参' },
  { key: 'feedback', label: '反馈', icon: MessageSquare, hint: '满意度聚合 + 提交一条反馈（需 trace_id）' },
  { key: 'duplicates', label: '重复', icon: Copy, hint: '与其它技能的 Jaccard 相似度；可直接「合并到本技能」（先写两侧快照，可凭 merge_id 撤销）' },
]

export interface DrawerSkill {
  id: string
  name?: string
  description_zh?: string
  description?: string
}

interface InstructionResp {
  ok?: boolean
  error?: string
  instruction?: string
  estimated_tokens?: number
  layer?: number
  /** file = 来自 skill.md；main_track = 该技能没有文件轨，回退主轨正文 */
  source?: string
  hint?: string
}

interface ScriptRow { name?: string; path?: string; size?: number; size_bytes?: number; modified?: string }

interface ScriptsResp {
  ok?: boolean
  error?: string
  scripts?: ScriptRow[]
  total?: number
}

interface ExecuteResp {
  ok?: boolean
  error?: string
  success?: boolean
  result?: unknown
  exit_code?: number
  duration_ms?: number
  timed_out?: boolean
  stderr?: string
}

interface NodeAssetRow { path?: string; name?: string; bytes?: number }

interface NodeAssetsResp {
  ok?: boolean
  error?: string
  assets?: NodeAssetRow[]
  total?: number
}

interface NodeRunResp {
  ok?: boolean
  error?: string
  exit_code?: number | null
  duration_ms?: number
  timed_out?: boolean
  stdout?: string
  stderr?: string
  script?: string
  sandbox?: string
}

interface ParamStatsResp {
  ok?: boolean
  error?: string
  param_stats?: Record<string, unknown>
  avoid_params?: unknown
  current_default_params?: Record<string, unknown>
  current_default_hash?: string | null
}

interface OptimizeResp {
  ok?: boolean
  error?: string
  recommendations?: unknown
  actions_taken?: unknown
  metrics_snapshot?: unknown
  feedback_summary?: unknown
}

interface FeedbackSummary {
  total_feedback?: number
  like_count?: number
  dislike_count?: number
  satisfaction_rate_percent?: number
  avg_rating?: number
  recommended_action?: string
  by_category?: Record<string, unknown>
}

interface FeedbackResp { ok?: boolean; error?: string; summary?: FeedbackSummary }

interface DupRow {
  // 后端字段是 other_id / other_name（2026-10-30 实测：旧代码只认 skill_id/id，取不到就回退成
  // 合成键 `dup-N`，合并时后端报「技能不存在: dup-9」）
  other_id?: string; other_name?: string
  skill_id?: string; id?: string; name?: string; jaccard?: number; content_type?: string
}

interface DupsResp { ok?: boolean; error?: string; duplicates?: DupRow[]; total?: number }

interface MergeResp { ok?: boolean; error?: string; merge_id?: string; src_id?: string; dst_id?: string }

/** JSON 兜底序列化：面板只负责「如实地显示」，不猜后端字段。 */
function asJson(v: unknown): string {
  if (v === undefined || v === null) return ''
  try {
    return JSON.stringify(v, null, 2)
  } catch {
    return String(v)
  }
}

function Section({ title, children, extra }: { title: string; children: React.ReactNode; extra?: React.ReactNode }) {
  return (
    <div className="rounded-lg border border-slate-800 bg-slate-900/50 p-3">
      <div className="mb-2 flex items-center gap-2">
        <h4 className="text-caption font-semibold text-slate-300">{title}</h4>
        {extra}
      </div>
      {children}
    </div>
  )
}

export default function SkillDetailDrawer({ skill, onClose }: { skill: DrawerSkill; onClose: () => void }) {
  const id = skill.id
  const [tab, setTab] = useState<Tab>('instruction')

  const [instruction, setInstruction] = useState<InstructionResp | null>(null)
  const [scripts, setScripts] = useState<ScriptsResp | null>(null)
  const [params, setParams] = useState<ParamStatsResp | null>(null)
  const [feedback, setFeedback] = useState<FeedbackSummary | null>(null)
  const [dups, setDups] = useState<DupsResp | null>(null)
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState('')
  // ── 合并（带备份/可撤销）：此前该动作只在已退役的「维护」Tab，重复列表只提示不给出口 ──
  const [mergePending, setMergePending] = useState('')
  const [mergeMsg, setMergeMsg] = useState('')
  const [mergeId, setMergeId] = useState('')

  // ── 执行表单 ──
  const [scriptName, setScriptName] = useState('main.py')
  const [paramsText, setParamsText] = useState('')
  const [timeoutSec, setTimeoutSec] = useState('')
  const [execResult, setExecResult] = useState<ExecuteResp | null>(null)
  // ── Node .mjs 受控试运行（assets 白名单；必须勾选确认才发请求）──
  const [nodeAssets, setNodeAssets] = useState<NodeAssetsResp | null>(null)
  const [nodePath, setNodePath] = useState('')
  const [nodeArgsText, setNodeArgsText] = useState('')
  const [nodeTimeout, setNodeTimeout] = useState('')
  const [nodeConfirm, setNodeConfirm] = useState(false)
  const [nodeResult, setNodeResult] = useState<NodeRunResp | null>(null)
  const [nodeBusy, setNodeBusy] = useState('')
  // ── 反馈表单 ──
  const [fbTrace, setFbTrace] = useState('')
  const [fbType, setFbType] = useState('like')
  const [fbRating, setFbRating] = useState('5')
  const [fbComment, setFbComment] = useState('')
  const [fbDays, setFbDays] = useState('30')
  // ── 重复阈值 ──
  const [minJaccard, setMinJaccard] = useState('0.7')
  // ── 调参结果 ──
  const [optimize, setOptimize] = useState<OptimizeResp | null>(null)

  const fail = (label: string, e: unknown) => setErr(label + '：' + (e instanceof Error ? e.message : String(e)))
  const bad = (label: string, r?: { error?: string }) => setErr(label + '：' + (r?.error || '后端返回 ok=false'))

  const loadInstruction = useCallback(async () => {
    setBusy('instruction'); setErr('')
    try {
      const r = await hubGet<InstructionResp>(skillInstruction(id))
      if (r?.ok === false) { bad('读取使用说明失败', r); setInstruction(null) } else setInstruction(r)
    } catch (e) {
      // 回退：老 /api/skills/content（2026-10-30「查看内容」并入详情后，这条 GET 由这里消费：
      // 运行时技能可能没有 skill.md/资产记录，instruction 端点会 404，而运行期元数据+正文只有它能给）
      try {
        const legacy = await hubGet<{ ok?: boolean; skill?: { content?: string } }>(
          SKILL_CONTENT + '?id=' + encodeURIComponent(id))
        const content = String(legacy?.skill?.content || '')
        if (legacy?.ok && content) {
          setInstruction({ ok: true, instruction: content, layer: 2, source: 'legacy_content',
            estimated_tokens: Math.ceil(content.length / 4) })
        } else { fail('读取使用说明失败', e) }
      } catch { fail('读取使用说明失败', e) }
    } finally { setBusy('') }
  }, [id])

  const loadScripts = useCallback(async () => {
    setBusy('scripts'); setErr('')
    try {
      const r = await hubGet<ScriptsResp>(skillScripts(id))
      if (r?.ok === false) { bad('读取脚本清单失败', r); setScripts(null) } else {
        setScripts(r)
        const first = r?.scripts?.[0]?.name
        if (first) setScriptName((cur) => (cur === 'main.py' ? first : cur))
      }
    } catch (e) { fail('读取脚本清单失败', e) } finally { setBusy('') }
  }, [id])

  const loadNodeAssets = useCallback(async () => {
    setNodeBusy('assets'); setErr('')
    try {
      const r = await hubGet<NodeAssetsResp>(skillNodeAssets(id))
      if (r?.ok === false) { bad('读取 Node 脚本清单失败', r); setNodeAssets(null) } else {
        setNodeAssets(r)
        const first = r?.assets?.[0]?.path
        if (first) setNodePath((cur) => (cur ? cur : first))
      }
    } catch (e) { fail('读取 Node 脚本清单失败', e) } finally { setNodeBusy('') }
  }, [id])

  const loadParams = useCallback(async () => {
    setBusy('params'); setErr('')
    try {
      const r = await hubGet<ParamStatsResp>(skillParamStats(id))
      if (r?.ok === false) { bad('读取参数统计失败', r); setParams(null) } else setParams(r)
    } catch (e) { fail('读取参数统计失败', e) } finally { setBusy('') }
  }, [id])

  const loadFeedback = useCallback(async (days = fbDays) => {
    setBusy('feedback'); setErr('')
    try {
      const r = await hubGet<FeedbackResp>(skillFeedback(id) + '?days=' + encodeURIComponent(days))
      if (r?.ok === false) { bad('读取反馈统计失败', r); setFeedback(null) } else setFeedback(r?.summary ?? null)
    } catch (e) { fail('读取反馈统计失败', e) } finally { setBusy('') }
  }, [id, fbDays])

  /** 合并到本技能（dst=当前技能）：后端先写两侧快照，返回 merge_id 可撤销 */
  const mergeInto = async (srcId: string) => {
    if (!srcId) { setErr('缺少源技能 id（接口未返回 other_id）：请点「查重」重试'); return }
    setBusy('merge'); setErr(''); setMergeMsg('')
    try {
      const r = await hubPost<MergeResp>(SKILLS_MGMT_ASSESS_MERGE_SAFE,
        { src_id: srcId, dst_id: id, strategy: 'auto' })
      if (r?.ok === false) { setErr('合并失败：' + (r.error || '后端返回 ok=false')); return }
      setMergeId(r?.merge_id ?? '')
      setMergePending('')
      setMergeMsg('已把「' + srcId + '」合并进本技能（已写备份，可用「撤销合并」回滚）。')
      await loadDups()
    } catch (e) { setErr('合并失败：' + (e instanceof Error ? e.message : String(e))) }
    finally { setBusy('') }
  }
  const undoMerge = async () => {
    if (!mergeId) return
    setBusy('merge'); setErr(''); setMergeMsg('')
    try {
      const r = await hubPost<MergeResp>(SKILLS_MGMT_ASSESS_MERGE_UNDO, { merge_id: mergeId })
      if (r?.ok === false) { setErr('撤销失败：' + (r.error || '后端返回 ok=false')); return }
      setMergeMsg('已撤销合并 ' + mergeId + '（被合并的技能已恢复）。')
      setMergeId('')
      await loadDups()
    } catch (e) { setErr('撤销失败：' + (e instanceof Error ? e.message : String(e))) }
    finally { setBusy('') }
  }

  const loadDups = useCallback(async (mj = minJaccard) => {
    setBusy('duplicates'); setErr('')
    try {
      const r = await hubGet<DupsResp>(skillDuplicates(id) + '?min_jaccard=' + encodeURIComponent(mj))
      if (r?.ok === false) { bad('读取重复技能失败', r); setDups(null) } else setDups(r)
    } catch (e) { fail('读取重复技能失败', e) } finally { setBusy('') }
  }, [id, minJaccard])

  // 打开即拉当前 Tab：只读、无副作用
  useEffect(() => {
    if (tab === 'instruction' && !instruction) void loadInstruction()
    if (tab === 'scripts' && !scripts) void loadScripts()
    if (tab === 'scripts' && !nodeAssets) void loadNodeAssets()
    if (tab === 'params' && !params) void loadParams()
    if (tab === 'feedback' && !feedback) void loadFeedback()
    if (tab === 'duplicates' && !dups) void loadDups()
  }, [tab, instruction, scripts, nodeAssets, params, feedback, dups, loadInstruction, loadScripts, loadNodeAssets, loadParams, loadFeedback, loadDups])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const runScript = async () => {
    setBusy('execute'); setErr(''); setExecResult(null)
    let parsed: unknown = undefined
    const txt = paramsText.trim()
    if (txt) {
      try {
        parsed = JSON.parse(txt)
      } catch {
        setErr('参数不是合法 JSON —— 没有发出请求（避免把一段坏参数送进沙箱）')
        setBusy('')
        return
      }
    }
    try {
      const body: Record<string, unknown> = { script_name: scriptName || 'main.py' }
      if (parsed !== undefined) body.params = parsed
      const t = timeoutSec.trim()
      if (t) body.timeout = Number(t)
      const r = await hubPost<ExecuteResp>(skillExecute(id), body)
      setExecResult(r)
      if (r?.ok === false && r?.error) setErr('执行失败：' + r.error)
    } catch (e) { fail('执行失败', e) } finally { setBusy('') }
  }

  /** Node .mjs 受控试运行：必须确认（confirm=true）；参数每行一个 argv */
  const runNode = async () => {
    setErr(''); setNodeResult(null)
    if (!nodePath) { setErr('先选一个 Node 脚本'); return }
    if (!nodeConfirm) { setErr('先勾选「我确认在 Node 权限沙箱里试运行」再点试运行'); return }
    setNodeBusy('run')
    try {
      const body: Record<string, unknown> = { path: nodePath, confirm: true }
      const args = nodeArgsText.split('\n').map((s) => s.trim()).filter((s) => s !== '')
      if (args.length) body.args = args
      const t = nodeTimeout.trim()
      if (t) body.timeout = Number(t)
      const r = await hubPost<NodeRunResp>(skillNodeRun(id), body)
      setNodeResult(r)
      if (r?.ok === false && r?.error) setErr('试运行失败：' + r.error)
    } catch (e) { fail('试运行失败', e) } finally { setNodeBusy('') }
  }

  const submitFeedback = async () => {
    setBusy('submit-feedback'); setErr('')
    try {
      const r = await hubPost<{ ok?: boolean; error?: string }>(skillFeedback(id), {
        trace_id: fbTrace.trim(),
        feedback_type: fbType,
        rating: Number(fbRating || 0),
        comment: fbComment.trim(),
        category: 'other',
      })
      if (r?.ok === false) { bad('提交反馈失败', r); return }
      setFbComment('')
      await loadFeedback()
    } catch (e) { fail('提交反馈失败', e) } finally { setBusy('') }
  }

  const optimizeWithFeedback = async () => {
    setBusy('optimize'); setErr(''); setOptimize(null)
    try {
      const r = await hubPost<OptimizeResp>(skillOptimizeWithFeedback(id) + '?days=' + encodeURIComponent(fbDays), {})
      if (r?.ok === false) { bad('按反馈调参失败', r); return }
      setOptimize(r)
      await loadParams()
    } catch (e) { fail('按反馈调参失败', e) } finally { setBusy('') }
  }

  const loading = busy !== ''
  const title = skill.name || id
  const desc = skill.description_zh || skill.description || ''

  return (
    // 【2026-11-18 封装收口】外壳交给 ui/ModalBase 的 drawer 形态（右侧全高 + 遮罩 + Esc 捕获 + 焦点还原）；
    // 头部仍是本组件自己画（标题 + id + 描述 + 分段 Tab），所以正文区去掉内边距。
    <ModalBase
      open
      onClose={onClose}
      variant="drawer"
      ariaLabel={'技能详情 · ' + title}
      bodyClassName="p-0 flex min-h-0 flex-1 flex-col"
    >
        {/* 头部 */}
        <div className="border-b border-slate-800 px-4 py-3">
          <div className="flex items-start gap-2">
            <div className="min-w-0 flex-1">
              <h3 className="truncate text-body font-semibold text-slate-100">{title}</h3>
              <p className="mt-0.5 truncate font-mono text-micro text-slate-500">{id}</p>
              {desc && <p className="mt-1 line-clamp-2 text-caption text-slate-400">{desc}</p>}
            </div>
            <Button type="button" variant="default" size="xs" onClick={onClose} aria-label="关闭技能详情">
              <X size={12} />
            </Button>
          </div>
          <div className="mt-2.5 flex flex-wrap items-center gap-1">
            <Tabs
              variant="segmented"
              size="sm"
              value={tab}
              onChange={(v) => setTab(v as typeof tab)}
              items={TABS.map((t) => {
                const Icon = t.icon
                return { value: t.key, label: <><Icon size={11} />{t.label}</>, title: t.hint }
              })}
            />
            <span className="ml-auto hidden font-mono text-micro text-slate-600 lg:inline">
              {TABS.find((t) => t.key === tab)?.hint}
            </span>
          </div>
        </div>

        {/* 内容 */}
        <div className="min-h-0 flex-1 space-y-2.5 overflow-y-auto px-4 py-3">
          {err && <ErrorBox message={err} />}

          {tab === 'instruction' && (
            <Section
              title={instruction?.source === 'main_track' ? '使用说明（主轨正文 · 该技能没有 skill.md）' : '使用说明（skill.md 正文）'}
              extra={
                <Button type="button" variant="default" size="xs" onClick={() => void loadInstruction()} disabled={loading} aria-label="刷新使用说明">
                  {busy === 'instruction' ? <Loader2 size={11} className="animate-spin" /> : <RefreshCw size={11} />} 刷新
                </Button>
              }
            >
              {busy === 'instruction' && !instruction && <div className="text-caption text-slate-500">加载中…</div>}
              {instruction && (
                <>
                  <div className="mb-1.5 flex flex-wrap gap-2 font-mono text-micro text-slate-500">
                    <span>{'Layer ' + (instruction.layer ?? 2)}</span>
                    <span>约 {instruction.estimated_tokens ?? 0} tokens</span>
                    {instruction.source === 'main_track' && <span className="text-amber-400">来源：主轨回退</span>}
                  </div>
                  {instruction.hint && (
                    <p className="mb-2 rounded-md border border-amber-800/60 bg-amber-950/20 px-2 py-1 text-caption text-amber-300">{instruction.hint}</p>
                  )}
                  <CodeBlock maxH={416} size="caption" className="rounded-md p-2.5 leading-relaxed">{instruction.instruction || '（空）'}</CodeBlock>
                </>
              )}
              {!instruction && !loading && <div className="text-caption text-slate-500">没有取到说明正文。</div>}
            </Section>
          )}

          {tab === 'scripts' && (
            <>
              <Section
                title={'脚本清单（' + (scripts?.total ?? scripts?.scripts?.length ?? 0) + '）'}
                extra={
                  <Button type="button" variant="default" size="xs" onClick={() => void loadScripts()} disabled={loading} aria-label="刷新脚本清单">
                    {busy === 'scripts' ? <Loader2 size={11} className="animate-spin" /> : <RefreshCw size={11} />} 刷新
                  </Button>
                }
              >
                {busy === 'scripts' && !scripts && <div className="text-caption text-slate-500">加载中…</div>}
                {scripts && (scripts.scripts?.length ?? 0) === 0 && (
                  <div className="text-caption text-slate-500">这个技能没有脚本（指令型技能只注入提示，不执行代码）。</div>
                )}
                {(scripts?.scripts?.length ?? 0) > 0 && (
                  <div className="flex flex-col gap-1">
                    {(scripts?.scripts ?? []).map((s, i) => {
                      const name = s.name || s.path || ('script-' + i)
                      return (
                        <RowButton
                          key={name + i}
                          size="sm"
                          selected={scriptName === name}
                          onClick={() => setScriptName(name)}
                          title="选它作为「要执行的脚本」"
                          className="border border-slate-800"
                        >
                          <FileCode size={11} />
                          <span className="font-mono">{name}</span>
                          <span className="ml-auto font-mono text-micro text-slate-500">
                            {s.size_bytes ?? s.size ?? ''} {s.modified ? '· ' + s.modified : ''}
                          </span>
                        </RowButton>
                      )
                    })}
                  </div>
                )}
              </Section>

              <Section title="沙箱执行（Layer 3）">
                <label className="mb-2 block">
                  <span className="mb-1 block text-caption text-slate-400">脚本名</span>
                  <Input size="sm" value={scriptName} onChange={(e) => setScriptName(e.target.value)} aria-label="脚本名" />
                </label>
                <label className="mb-2 block">
                  <span className="mb-1 block text-caption text-slate-400">参数（JSON，可留空）</span>
                  <Textarea
                    size="sm"
                    className="h-20 font-mono"
                    value={paramsText}
                    onChange={(e) => setParamsText(e.target.value)}
                    placeholder='{"query": "..."}'
                    aria-label="执行参数 JSON"
                  />
                </label>
                <label className="mb-2 block">
                  <span className="mb-1 block text-caption text-slate-400">超时（秒，可留空 = 后端默认）</span>
                  <Input size="sm" value={timeoutSec} onChange={(e) => setTimeoutSec(e.target.value)} aria-label="执行超时秒" />
                </label>
                <Button type="button" variant="accent" size="xs" onClick={() => void runScript()} disabled={loading} aria-label="执行脚本">
                  {busy === 'execute' ? <Loader2 size={11} className="animate-spin" /> : <Play size={11} />} 在沙箱里执行
                </Button>
                {execResult && (
                  <div className="mt-2 space-y-1.5">
                    <div className="flex flex-wrap items-center gap-2 text-caption">
                      {execResult.success
                        ? <span className="flex items-center gap-1 text-emerald-400"><CheckCircle2 size={11} /> 成功</span>
                        : <span className="flex items-center gap-1 text-red-400"><AlertTriangle size={11} /> 失败</span>}
                      <span className="font-mono text-micro text-slate-500">
                        exit={execResult.exit_code ?? '-'} · {execResult.duration_ms ?? 0}ms
                        {execResult.timed_out ? ' · 超时' : ''}
                      </span>
                    </div>
                    {execResult.error && <div className="text-caption text-red-300">{execResult.error}</div>}
                    {execResult.result !== undefined && execResult.result !== null && (
                      <CodeBlock maxH={288} size="caption" className="rounded-md p-2.5 leading-relaxed">{asJson(execResult.result)}</CodeBlock>
                    )}
                    {execResult.stderr && (
                      <CodeBlock maxH={288} size="caption" className="rounded-md p-2.5 leading-relaxed text-amber-300">{String(execResult.stderr).slice(0, 4000)}</CodeBlock>
                    )}
                  </div>
                )}
              </Section>

              <Section
                title={'Node 脚本试运行（' + (nodeAssets?.total ?? nodeAssets?.assets?.length ?? 0) + '）'}
                extra={
                  <Button type="button" variant="default" size="xs" onClick={() => void loadNodeAssets()} disabled={nodeBusy !== ''} aria-label="刷新 Node 脚本清单">
                    {nodeBusy === 'assets' ? <Loader2 size={11} className="animate-spin" /> : <RefreshCw size={11} />} 刷新
                  </Button>
                }
              >
                <p className="mb-2 text-caption text-slate-500">
                  只列 assets 里的 .mjs / .cjs / .js。试运行走 Node 权限沙箱：脚本与资产复制到独立临时目录，
                  只允许读写该目录，网络 / 子进程 / worker / 原生插件默认拒绝；超时默认 20 秒（上限 60），
                  不改技能状态、不注册不启用。
                </p>
                {nodeBusy === 'assets' && !nodeAssets && <div className="text-caption text-slate-500">加载中…</div>}
                {nodeAssets && (nodeAssets.assets?.length ?? 0) === 0 && (
                  <div className="text-caption text-slate-500">这个技能的 assets 里没有 Node 脚本（.mjs / .cjs / .js），Node 试运行不适用。</div>
                )}
                {(nodeAssets?.assets?.length ?? 0) > 0 && (
                  <div className="flex flex-col gap-1">
                    {(nodeAssets?.assets ?? []).map((a, i) => {
                      const path = a.path || a.name || ('node-' + i)
                      return (
                        <RowButton
                          key={path + i}
                          size="sm"
                          selected={nodePath === path}
                          onClick={() => { setNodePath(path); setNodeConfirm(false) }}
                          title="选它作为要试运行的 Node 脚本"
                          className="border border-slate-800"
                        >
                          <FileCode size={11} />
                          <span className="font-mono">{path}</span>
                          <span className="ml-auto font-mono text-micro text-slate-500">
                            {a.bytes ?? ''} B
                          </span>
                        </RowButton>
                      )
                    })}
                  </div>
                )}
                {(nodeAssets?.assets?.length ?? 0) > 0 && (
                  <div className="mt-2 space-y-2">
                    <label className="block">
                      <span className="mb-1 block text-caption text-slate-400">参数（argv，每行一个，可留空）</span>
                      <Textarea
                        size="sm"
                        className="h-16 font-mono"
                        value={nodeArgsText}
                        onChange={(e) => setNodeArgsText(e.target.value)}
                        placeholder={'--input\nexample'}
                        aria-label="Node 试运行参数"
                      />
                    </label>
                    <label className="block">
                      <span className="mb-1 block text-caption text-slate-400">超时（秒，可留空 = 默认 20，上限 60）</span>
                      <Input size="sm" className="w-24" value={nodeTimeout} onChange={(e) => setNodeTimeout(e.target.value)} aria-label="Node 试运行超时秒" />
                    </label>
                    <Checkbox
                      size="sm"
                      checked={nodeConfirm}
                      onChange={(e) => setNodeConfirm(e.target.checked)}
                      label="我确认在 Node 权限沙箱里试运行（只读写临时目录，不联网）"
                    />
                    <Button type="button" variant="accent" size="xs" onClick={() => void runNode()} disabled={nodeBusy !== '' || !nodeConfirm} aria-label="试运行 Node 脚本">
                      {nodeBusy === 'run' ? <Loader2 size={11} className="animate-spin" /> : <Play size={11} />} 试运行 Node 脚本
                    </Button>
                  </div>
                )}
                {nodeResult && (
                  <div className="mt-2 space-y-1.5">
                    <div className="flex flex-wrap items-center gap-2 text-caption">
                      {nodeResult.ok
                        ? <span className="flex items-center gap-1 text-emerald-400"><CheckCircle2 size={11} /> 成功</span>
                        : <span className="flex items-center gap-1 text-red-400"><AlertTriangle size={11} /> 失败</span>}
                      <span className="font-mono text-micro text-slate-500">
                        exit={nodeResult.exit_code ?? '-'} · {nodeResult.duration_ms ?? 0}ms
                        {nodeResult.timed_out ? ' · 超时' : ''}
                      </span>
                    </div>
                    {nodeResult.error && <div className="text-caption text-red-300">{nodeResult.error}</div>}
                    {nodeResult.stdout && (
                      <CodeBlock maxH={240} size="caption" className="rounded-md p-2.5 leading-relaxed">{String(nodeResult.stdout).slice(0, 8000)}</CodeBlock>
                    )}
                    {nodeResult.stderr && (
                      <CodeBlock maxH={240} size="caption" className="rounded-md p-2.5 leading-relaxed text-amber-300">{String(nodeResult.stderr).slice(0, 4000)}</CodeBlock>
                    )}
                  </div>
                )}
              </Section>
            </>
          )}

          {tab === 'params' && (
            <>
              <Section
                title="参数级执行统计"
                extra={
                  <Button type="button" variant="default" size="xs" onClick={() => void loadParams()} disabled={loading} aria-label="刷新参数统计">
                    {busy === 'params' ? <Loader2 size={11} className="animate-spin" /> : <RefreshCw size={11} />} 刷新
                  </Button>
                }
              >
                {busy === 'params' && !params && <div className="text-caption text-slate-500">加载中…</div>}
                {params && Object.keys(params.param_stats ?? {}).length === 0 && (
                  <div className="text-caption text-slate-500">还没有参数级样本（执行过带参数的脚本后才会出现）。</div>
                )}
                {params && Object.keys(params.param_stats ?? {}).length > 0 && (
                  <div className="flex flex-col gap-1">
                    {Object.entries(params.param_stats ?? {}).map(([name, stat]) => (
                      <div key={name} className="rounded-sm border border-slate-800 bg-slate-950/60 px-2 py-1">
                        <div className="font-mono text-caption text-cyan-300">{name}</div>
                        <div className="font-mono text-micro text-slate-400">{asJson(stat)}</div>
                      </div>
                    ))}
                  </div>
                )}
                {params?.avoid_params !== undefined && params?.avoid_params !== null && (
                  <div className="mt-2">
                    <div className="mb-1 text-caption text-amber-300">建议回避的参数</div>
                    <CodeBlock maxH={288} size="caption" className="rounded-md p-2.5 leading-relaxed">{asJson(params.avoid_params)}</CodeBlock>
                  </div>
                )}
                {params?.current_default_params && (
                  <div className="mt-2">
                    <div className="mb-1 text-caption text-slate-400">
                      当前默认参数
                      {params.current_default_hash ? <span className="ml-1 font-mono text-micro text-slate-600">#{params.current_default_hash}</span> : null}
                    </div>
                    <CodeBlock maxH={288} size="caption" className="rounded-md p-2.5 leading-relaxed">{asJson(params.current_default_params)}</CodeBlock>
                  </div>
                )}
              </Section>

              <Section title="按反馈一键调参">
                <p className="mb-2 text-caption text-slate-500">
                  拉取最近一段时间的反馈统计，再按它给出参数调整建议（有实际改动才返回 actions_taken）。
                </p>
                <div className="flex flex-wrap items-center gap-2">
                  <label className="flex items-center gap-1 text-caption text-slate-400">
                    统计窗口（天）
                    <Input size="sm" className="w-16" value={fbDays} onChange={(e) => setFbDays(e.target.value)} aria-label="调参统计窗口天数" />
                  </label>
                  <Button type="button" variant="accent" size="xs" onClick={() => void optimizeWithFeedback()} disabled={loading} aria-label="按反馈调参">
                    {busy === 'optimize' ? <Loader2 size={11} className="animate-spin" /> : <Gauge size={11} />} 拉反馈 + 调参
                  </Button>
                </div>
                {optimize && (
                  <div className="mt-2 space-y-1.5">
                    {optimize.recommendations !== undefined && (
                      <>
                        <div className="text-caption text-slate-400">建议</div>
                        <CodeBlock maxH={288} size="caption" className="rounded-md p-2.5 leading-relaxed">{asJson(optimize.recommendations)}</CodeBlock>
                      </>
                    )}
                    {optimize.actions_taken !== undefined && (
                      <>
                        <div className="text-caption text-slate-400">已执行</div>
                        <CodeBlock maxH={288} size="caption" className="rounded-md p-2.5 leading-relaxed">{asJson(optimize.actions_taken)}</CodeBlock>
                      </>
                    )}
                  </div>
                )}
              </Section>
            </>
          )}

          {tab === 'feedback' && (
            <>
              <Section
                title="满意度聚合"
                extra={
                  <Button type="button" variant="default" size="xs" onClick={() => void loadFeedback()} disabled={loading} aria-label="刷新反馈统计">
                    {busy === 'feedback' ? <Loader2 size={11} className="animate-spin" /> : <RefreshCw size={11} />} 刷新
                  </Button>
                }
              >
                {busy === 'feedback' && !feedback && <div className="text-caption text-slate-500">加载中…</div>}
                {feedback && (
                  <div className="grid grid-cols-2 gap-1.5 text-caption sm:grid-cols-4">
                    {[
                      ['总反馈', feedback.total_feedback],
                      ['好评', feedback.like_count],
                      ['差评', feedback.dislike_count],
                      ['满意度', feedback.satisfaction_rate_percent],
                      ['均分', feedback.avg_rating],
                    ].map(([k, v]) => (
                      <div key={String(k)} className="rounded-sm border border-slate-800 bg-slate-950/60 px-2 py-1">
                        <div className="text-micro text-slate-500">{String(k)}</div>
                        <div className="font-mono text-cyan-300">{v ?? '-'}</div>
                      </div>
                    ))}
                    {feedback.recommended_action && (
                      <div className="col-span-2 rounded-sm border border-slate-800 bg-slate-950/60 px-2 py-1 sm:col-span-4">
                        <div className="text-micro text-slate-500">建议动作</div>
                        <div className="text-slate-300">{feedback.recommended_action}</div>
                      </div>
                    )}
                  </div>
                )}
                {feedback?.by_category && (
                  <div className="mt-2">
                    <div className="mb-1 text-caption text-slate-400">按分类</div>
                    <CodeBlock maxH={288} size="caption" className="rounded-md p-2.5 leading-relaxed">{asJson(feedback.by_category)}</CodeBlock>
                  </div>
                )}
              </Section>

              <Section title="提交一条反馈">
                <p className="mb-2 text-caption text-slate-500">
                  后端要求 trace_id 非空（反馈要能对回一次具体调用）—— 留空会被 400 拒掉，故此处先校验。
                </p>
                <label className="mb-2 block">
                  <span className="mb-1 block text-caption text-slate-400">trace_id</span>
                  <Input size="sm" value={fbTrace} onChange={(e) => setFbTrace(e.target.value)} aria-label="反馈 trace_id" />
                </label>
                <div className="mb-2 flex flex-wrap items-center gap-2">
                  <label className="flex items-center gap-1 text-caption text-slate-400">
                    类型
                    <Select className="w-24" value={fbType} onChange={(v) => setFbType(v)} aria-label="反馈类型" size="sm" hidePlaceholder options={[{ label: 'like', value: 'like' }, { label: 'dislike', value: 'dislike' }, { label: 'report', value: 'report' }, { label: 'suggestion', value: 'suggestion' }]} />
                  </label>
                  <label className="flex items-center gap-1 text-caption text-slate-400">
                    评分(0-5)
                    <Input size="sm" className="w-16" value={fbRating} onChange={(e) => setFbRating(e.target.value)} aria-label="反馈评分" />
                  </label>
                </div>
                <label className="mb-2 block">
                  <span className="mb-1 block text-caption text-slate-400">备注</span>
                  <Textarea size="sm" className="h-16" value={fbComment} onChange={(e) => setFbComment(e.target.value)} aria-label="反馈备注" />
                </label>
                <Button
                  type="button"
                  variant="accent" size="xs"
                  onClick={() => void submitFeedback()}
                  disabled={loading || fbTrace.trim() === ''}
                  title={fbTrace.trim() === '' ? '先填 trace_id' : '提交'}
                  aria-label="提交反馈"
                >
                  {busy === 'submit-feedback' ? <Loader2 size={11} className="animate-spin" /> : <MessageSquare size={11} />} 提交反馈
                </Button>
              </Section>
            </>
          )}

          {tab === 'duplicates' && (
            <Section
              title={'重复技能（' + (dups?.total ?? dups?.duplicates?.length ?? 0) + '）'}
              extra={
                <div className="flex items-center gap-1.5">
                  <label className="flex items-center gap-1 text-micro text-slate-500">
                    Jaccard ≥
                    <Input size="sm" className="w-16" value={minJaccard} onChange={(e) => setMinJaccard(e.target.value)} aria-label="重复阈值" />
                  </label>
                  <Button type="button" variant="default" size="xs" onClick={() => void loadDups()} disabled={loading} aria-label="刷新重复技能">
                    {busy === 'duplicates' ? <Loader2 size={11} className="animate-spin" /> : <RefreshCw size={11} />} 查重
                  </Button>
                </div>
              }
            >
              {busy === 'duplicates' && !dups && <div className="text-caption text-slate-500">加载中…</div>}
              {dups && (dups.duplicates?.length ?? 0) === 0 && (
                <div className="text-caption text-slate-500">没有超过阈值的重复技能。</div>
              )}
              {(dups?.duplicates?.length ?? 0) > 0 && (
                <div className="flex flex-col gap-1">
                  {(dups?.duplicates ?? []).map((d) => {
                    const key = d.other_id || d.skill_id || d.id || ''
                    const label = d.other_name || d.name || ''
                    return (
                      <div key={key} className="flex flex-wrap items-center gap-2 rounded-sm border border-slate-800 bg-slate-950/60 px-2 py-1 text-caption">
                        <span className="font-mono text-cyan-300">{key}</span>
                        <span className="truncate text-slate-300">{label}</span>
                        <span className="ml-auto font-mono text-micro text-amber-300">
                          {d.jaccard !== undefined ? Number(d.jaccard).toFixed(3) : ''}
                        </span>
                        {mergePending === key ? (
                          <span className="flex flex-wrap items-center gap-1">
                            <span className="text-micro text-amber-300">确认合并？会删除它并写备份</span>
                            <Button type="button" variant="default" size="xs" onClick={() => void mergeInto(key)} disabled={busy === 'merge'}>确认合并</Button>
                            <Button type="button" variant="default" size="xs" onClick={() => setMergePending('')}>取消</Button>
                          </span>
                        ) : (
                          <Button type="button" variant="default" size="xs" onClick={() => setMergePending(key)}
                            disabled={busy !== ''} title="把该技能合并进本技能：先写两侧快照（可撤销），再删源技能">
                            合并到本技能
                          </Button>
                        )}
                      </div>
                    )
                  })}
                </div>
              )}
              {mergeMsg && (
                <p className="mt-2 rounded-md border border-emerald-800/60 bg-emerald-950/20 px-2 py-1 text-caption text-emerald-300">{mergeMsg}</p>
              )}
              {mergeId && (
                <Button type="button" onClick={() => void undoMerge()} disabled={busy === 'merge'} variant="default" size="xs" className="mt-2" hint="撤销这次合并；仅恢复最近一次合并前快照">
                  撤销合并（{mergeId}）
                </Button>
              )}
              <p className="mt-2 text-micro text-slate-600">
                合并 = 保留本技能、把对方内容作为一条版本并入并删除对方（<strong>先写两侧快照</strong>，可在这里撤销）。
                这里按 Jaccard 阈值筛候选；「操作面重叠 / 共享触发面」的提示在报告面板里，两套口径互相独立。
              </p>
            </Section>
          )}
        </div>
    </ModalBase>
  )
}
