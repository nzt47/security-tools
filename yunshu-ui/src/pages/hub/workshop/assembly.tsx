/**
 * 装配车间 —— 组装台（②）：把一个主权分身"装"出来
 * ------------------------------------------------------------------
 * 【它解决什么】原「创建分身」是一张四格表单，把"主权二十面"压成四个输入框，
 * 其中记忆/工具源还没接线。本视图把装配拆成六步，并**常驻一张主权清单**：
 * 每一面是"拥有 / 声明未接线 / 未做"三态，数据来自后端 `capabilities.py` 投影
 * （`GET /api/subagent/capabilities`）——前端不自己判"是否生效"。
 *
 * 【自解释原则（起源设计 P5 §5.5）】界面显示"实际会怎样"，不是"配置里写了什么"：
 *   · 未接线的字段标黄并给出缺口与补齐阶段（不假装已生效）；
 *   · 装配预览 = 真实创建请求体（同一个 `buildCreatePayload`，可复制、可审计）；
 *   · 点任一面展开"这一项凭什么"（evidence + 证据文件 + gap + 阶段）。
 *
 * 【为什么工具集不在本页选】分身的工具集由**主线档案 + SubAgentToolset** 在委派时装配
 * （`agent/subagent/assembly.py`），`SubagentConfig` 里没有 line 字段（见 docs/分身装配单.md §6）。
 * 在本页给一个"选主线"的下拉会暗示它能决定工具集，那是假的 ⇒ 只作只读说明。
 */
import { useEffect, useMemo, useState } from 'react'
import { ChevronLeft, ChevronRight, ClipboardCopy, Hammer, Loader2, PanelLeftOpen, Rocket, ShieldCheck, Users, X } from 'lucide-react'
import { Badge, Button, Card, ErrorBox, hubPost, Input, Loading, SectionTitle, Select, Textarea } from '../components/ui'
import { SUBAGENT_CREATE, SUBAGENT_LIST } from '@/api/endpoints'
import { getEnvelope } from '@/api/envelope'
import {
  DEFAULT_ROLE_TIERS,
  EMPTY_ASSEMBLE_FORM,
  buildCreatePayload,
  fetchSovereignty,
  type AssembleForm,
  type SovereigntyFace,
  type SovereigntyReport,
} from '@/lib/subagentApi'
// 与「主线档案」同源：active 主线决定委派时的工具集（只读展示，不在本页提供选择）
import { fetchLines } from '@/lib/agentLinesApi'
import { TopicPicker } from '@/components/TopicPicker'

interface RolePromptSetLite {
  id: string
  title: string
  scene?: string
  body: string
  chars?: number
}
interface RolePromptSetsLite {
  role_id: string
  role_title?: string
  sets: RolePromptSetLite[]
}
interface RoleCatalogLite {
  templates?: { id?: string; title?: string; note?: string }[]
  tiers?: { value?: string; label?: string; red?: boolean }[]
  /** 分身身份提示词方案库（agent/subagent/role_prompt_library.py 的投影） */
  prompt_sets?: RolePromptSetsLite[]
  role_text_max_chars?: number
}
interface LlmCatalogLite {
  model?: string
  options?: { model?: string; source?: string }[]
}
interface ListLite { role?: RoleCatalogLite; llm?: LlmCatalogLite }

const PERMISSIONS = ['read', 'write', 'execute', 'network', 'system']

/** 起点模板：只填**已接线**的字段（出现未接线字段即视为假绿，由用例拦） */
const TEMPLATES: { key: string; label: string; hint: string; form: Partial<AssembleForm> }[] = [
  { key: 'blank', label: '空白', hint: '最小权限：只读 + 默认档', form: {} },
  { key: 'code_review', label: '代码审查', hint: '受控角色 + 只读', form: { roleTemplate: 'code_review' } },
  { key: 'research', label: '资料调研', hint: '受控角色 + 只读', form: { roleTemplate: 'research' } },
  { key: 'sandboxed', label: '隔离执行', hint: '短 TTL（执行后端 S5 才可切换，当前如实标注）', form: { ttlSeconds: '60' } },
]

const STATE_COLOR: Record<string, 'green' | 'amber' | 'slate'> = {
  owned: 'green',
  partial: 'amber',
  missing: 'slate',
}

const STEPS = [
  { id: 'step-identity', label: '① 身份与角色', short: '① 身份' },
  { id: 'step-brain', label: '② 大脑', short: '② 大脑' },
  { id: 'step-memory', label: '③ 记忆', short: '③ 记忆' },
  { id: 'step-hands', label: '④ 工具与技能', short: '④ 工具' },
  { id: 'step-boundary', label: '⑤ 权限与边界', short: '⑤ 权限' },
  { id: 'step-generate', label: '⑥ 生成与带走', short: '⑥ 生成' },
]

/** 左侧「定位标签」（①-⑥ 步骤跳转）的形态：full 完整 / rail 只显示标签的细条 / hidden 收起 */
type StepNavMode = 'full' | 'rail' | 'hidden'
const STEP_NAV_KEY = 'yunshu.assembly.stepNav'

const readStepNavMode = (): StepNavMode => {
  try {
    const v = localStorage.getItem(STEP_NAV_KEY)
    return v === 'rail' || v === 'hidden' ? v : 'full'
  } catch {
    return 'full'
  }
}

export interface AssemblyConsoleProps {
  /** 生成成功后"去分身列表"的去处（由容器切视图） */
  onShowAgents?: () => void
}

export default function AssemblyConsole({ onShowAgents }: AssemblyConsoleProps) {
  const [form, setForm] = useState<AssembleForm>({ ...EMPTY_ASSEMBLE_FORM, permissions: ['read'] })
  const [roleCatalog, setRoleCatalog] = useState<RoleCatalogLite | null>(null)
  const [llmCatalog, setLlmCatalog] = useState<LlmCatalogLite | null>(null)
  const [sovereignty, setSovereignty] = useState<SovereigntyReport | null>(null)
  // undefined = 未取到（后端不可用）；null = 未装线；string = 当前激活主线 id
  const [activeLine, setActiveLine] = useState<string | null | undefined>(undefined)
  const [expanded, setExpanded] = useState('')
  // 【2026-12-02】左侧「定位标签」（①-⑥ 步骤跳转）三态：完整 / 只显示标签的细条 / 收起。
  // 记住选择：这是版式偏好，不该每次进页都重选。
  const [navMode, setNavMode] = useState<StepNavMode>(readStepNavMode)
  const changeNav = (mode: StepNavMode) => {
    setNavMode(mode)
    try { localStorage.setItem(STEP_NAV_KEY, mode) } catch { /* 仅内存态 */ }
  }
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)

  const loadCatalogs = () => {
    getEnvelope<ListLite>(SUBAGENT_LIST).then((d) => {
      setRoleCatalog(d?.role ?? null)
      setLlmCatalog(d?.llm ?? null)
    }).catch((e) => setError(String(e)))
  }

  const loadSovereignty = () => {
    fetchSovereignty()
      .then(setSovereignty)
      .catch((e) => setError(String(e)))
  }

  useEffect(() => {
    setLoading(true)
    Promise.allSettled([
      getEnvelope<ListLite>(SUBAGENT_LIST).then((d) => {
        setRoleCatalog(d?.role ?? null); setLlmCatalog(d?.llm ?? null)
      }),
      fetchSovereignty().then(setSovereignty),
      // 与「主线档案」同源：active 决定委派时的工具集（本页只读，不提供"选主线"）
      fetchLines().then((r) => setActiveLine(r?.active ?? null)).catch(() => setActiveLine(undefined)),
    ]).then((results) => {
      const failed = results.find((r) => r.status === 'rejected')
      if (failed && failed.status === 'rejected') setError(String(failed.reason))
      setLoading(false)
    })
  }, [])

  const payload = useMemo(() => buildCreatePayload(form), [form])
  // 当前选中角色类型的方案模板（后端角色目录的 prompt_sets；未装角色 / 取不到 = 不显示）
  const activeRoleSets = useMemo(() => {
    const groups = roleCatalog?.prompt_sets ?? []
    return groups.find((g) => g.role_id === form.roleTemplate)?.sets ?? []
  }, [roleCatalog, form.roleTemplate])
  const roleTextMax = roleCatalog?.role_text_max_chars ?? 2000
  const previewText = useMemo(() => JSON.stringify(payload, null, 2), [payload])
  const roleTiers = roleCatalog?.tiers?.length ? roleCatalog.tiers : DEFAULT_ROLE_TIERS

  const set = <K extends keyof AssembleForm>(key: K, value: AssembleForm[K]) =>
    setForm((f) => ({ ...f, [key]: value }))

  const togglePermission = (p: string) =>
    setForm((f) => ({
      ...f,
      permissions: f.permissions.includes(p)
        ? f.permissions.filter((x) => x !== p)
        : [...f.permissions, p],
    }))

  /**
   * 套用一套身份提示词方案：正文填进 role_text，并把档位从「受控模板」抬到「模板+自由文本」。
   *
   * 【为什么不直接抬到 full-system】那是红档（自由文本进 system prompt，需审计）；
   * 用户点一下模板就替他把档位升到红档属于"替他表态"。默认档下非空 role_text 会被后端 400，
   * 所以只在 template 时抬到 template+text；已经是 full-system 的保持不动（不静默降级）。
   */
  const applyRoleSet = (s: RolePromptSetLite) => {
    setForm((f) => ({
      ...f,
      roleText: s.body,
      roleMode: f.roleMode === 'template' ? 'template+text' : f.roleMode,
    }))
    setMessage('已套用方案「' + s.title + '」' + (form.roleMode === 'template' ? '，档位已切到「模板 + 自由文本（进约束）」' : ''))
  }

  const applyTemplate = (t: (typeof TEMPLATES)[number]) => {
    setForm({ ...EMPTY_ASSEMBLE_FORM, permissions: ['read'], ...t.form })
    setMessage('')
  }

  const create = async () => {
    setMessage(''); setError(''); setBusy(true)
    try {
      await hubPost(SUBAGENT_CREATE, buildCreatePayload(form))
      setMessage('已生成：' + (form.name.trim() || '(未命名)') + '（可在「分身」视图看到）')
      setForm((f) => ({ ...f, name: '' }))
      loadCatalogs(); loadSovereignty()
    } catch (e) { setError(String(e)) } finally { setBusy(false) }
  }

  const copyPreview = async () => {
    try {
      await navigator.clipboard.writeText(previewText)
      setMessage('装配预览已复制')
    } catch { setMessage('复制失败（浏览器未授权剪贴板）') }
  }

  const jump = (id: string) => {
    document.getElementById(id)?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
  }

  if (loading) return <div className="p-6"><Loading text="正在装配…" /></div>

  const templateIds = (roleCatalog?.templates ?? []).map((t) => String(t.id || ''))
  const extraTemplate = form.roleTemplate && !templateIds.includes(form.roleTemplate)

  // 三态各自对应一套栅格：细条 56px（只放「① 身份」这类短标签），收起时不占列
  const gridCols = navMode === 'full'
    ? 'lg:grid-cols-[150px_minmax(0,1fr)_300px]'
    : navMode === 'rail'
      ? 'lg:grid-cols-[56px_minmax(0,1fr)_300px]'
      : 'lg:grid-cols-[minmax(0,1fr)_300px]'

  return (
    <div className="p-6">
      <SectionTitle title="组装台" description="按主权二十面拼装一个分身：装什么、缺什么，一目了然" />
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <Hammer size={14} className="text-cyan-400" />
        <span className="text-xs text-slate-500">起点模板：</span>
        {TEMPLATES.map((t) => (
          <Button key={t.key} type="button" onClick={() => applyTemplate(t)} title={t.hint} data-testid={'assembly-template-' + t.key} variant="default" size="xs">{t.label}</Button>
        ))}
        {navMode === 'hidden' && (
          <Button
            type="button"
            onClick={() => changeNav('full')}
            variant="default"
            size="xs"
            data-testid="assembly-nav-show"
            title="显示左侧定位标签（①-⑥ 步骤跳转）"
          >
            <PanelLeftOpen size={11} /> 定位标签
          </Button>
        )}
        <Button type="button" onClick={onShowAgents} data-testid="assembly-go-agents" className="ml-auto" variant="default" size="xs"><Users size={11} /> 去分身列表</Button>
      </div>

      {error && <div className="mb-3"><ErrorBox message={error} /></div>}
      {message && (
        <div className="mb-3 rounded-lg border border-emerald-800/60 bg-emerald-950/30 px-3 py-2 text-xs text-emerald-300" data-testid="assembly-message">{message}</div>
      )}

      <div className={'grid gap-4 ' + gridCols}>
        {/* 左：定位标签（①-⑥ 步骤跳转）。三态由工具栏/自身按钮切换，选择记在 localStorage。 */}
        {navMode !== 'hidden' && (
          <nav className="flex flex-col gap-1" aria-label="组装步骤" data-nav-mode={navMode}>
            <div className="mb-0.5 flex items-center justify-between gap-1">
              {navMode === 'full' && <span className="text-micro text-slate-500">定位标签</span>}
              <span className="ml-auto flex items-center gap-1">
                <Button
                  type="button"
                  variant="default"
                  size="xs"
                  className="px-1"
                  onClick={() => changeNav(navMode === 'full' ? 'rail' : 'full')}
                  title={navMode === 'full' ? '收起成只显示标签的细条' : '展开显示完整步骤名'}
                  aria-label={navMode === 'full' ? '收起定位标签' : '展开定位标签'}
                  data-testid="assembly-nav-toggle"
                >
                  {navMode === 'full' ? <ChevronLeft size={11} /> : <ChevronRight size={11} />}
                </Button>
                <Button
                  type="button"
                  variant="default"
                  size="xs"
                  className="px-1"
                  onClick={() => changeNav('hidden')}
                  title="取消左侧定位标签（页面更宽；工具栏的「定位标签」可随时叫回来）"
                  aria-label="取消定位标签"
                  data-testid="assembly-nav-hide"
                >
                  <X size={11} />
                </Button>
              </span>
            </div>
            {STEPS.map((s) => (
              <Button
                key={s.id}
                type="button"
                onClick={() => jump(s.id)}
                variant="default"
                size="xs"
                title={s.label}
                aria-label={'跳到 ' + s.label}
                data-testid={'assembly-step-' + s.id}
                className={navMode === 'rail' ? 'px-0' : undefined}
              >
                {navMode === 'rail' ? s.short : s.label}
              </Button>
            ))}
          </nav>
        )}

        {/* 中：配置区 */}
        <div className="flex flex-col gap-4">
          <Card title="① 身份与角色">
            <div id="step-identity" className="grid gap-3 md:grid-cols-2">
              <Input value={form.name} onChange={(e) => set('name', e.target.value)} data-testid="assembly-name" placeholder="分身名称 *（唯一）" size="md" />
              <Select
                size="md"
                value={form.roleTemplate}
                onChange={(v) => set('roleTemplate', v)}
                data-testid="assembly-role-template"
                aria-label="角色模板"
                placeholder="角色：未装（旧行为）"
                placeholderOptionDisabled={false}
                options={[
                  ...(extraTemplate ? [{ label: form.roleTemplate + '（目录外）', value: form.roleTemplate }] : []),
                  ...(roleCatalog?.templates ?? []).map((t) => ({ label: String(t.title || t.id), value: String(t.id) })),
                ]}
              />
              <Select
                size="md"
                value={form.roleMode}
                onChange={(v) => set('roleMode', v)}
                data-testid="assembly-role-mode"
                aria-label="角色档位"
                hidePlaceholder
                options={roleTiers.map((t) => ({
                  label: (t.red ? '⚠ ' : '') + String(t.label || t.value),
                  value: String(t.value),
                }))}
              />
              <div className="md:col-span-2">
                {/* 【2026-11-21】原来是一行 Input：方案模板正文 260~392 字，单行既看不全也不好改 */}
                <Textarea
                  value={form.roleText}
                  onChange={(e) => set('roleText', e.target.value)}
                  data-testid="assembly-role-text"
                  aria-label="角色自由文本"
                  rows={4}
                  spellCheck={false}
                  placeholder="角色自由文本（仅显式选 template+text / full-system 档生效）；也可以从下面的方案模板一键填入"
                />
                <div className="mt-1 flex items-center justify-between text-caption text-slate-500">
                  <span>建议一段话讲清：身份 + 不许做什么 + 输出结构</span>
                  <span data-testid="assembly-role-text-count">
                    {form.roleText.trim().length} / {roleTextMax}
                  </span>
                </div>
              </div>

              {/* 方案模板：按当前角色类型给多套成稿，点一下填进上面的自由文本 */}
              {activeRoleSets.length > 0 && (
                <div className="md:col-span-2">
                  <p className="text-caption text-slate-500">
                    方案模板（{roleCatalog?.templates?.find((t) => t.id === form.roleTemplate)?.title ?? form.roleTemplate}）：
                    点一套直接填入上面的自由文本
                  </p>
                  <div className="mt-1 flex flex-wrap items-center gap-1.5">
                    {activeRoleSets.map((s) => (
                      <Button
                        key={s.id}
                        type="button"
                        size="xs"
                        variant={form.roleText === s.body ? 'primary' : 'default'}
                        title={s.scene ?? ''}
                        data-testid={'assembly-role-set-' + s.id}
                        onClick={() => applyRoleSet(s)}
                      >
                        {s.title}（{s.chars ?? s.body.length} 字）
                      </Button>
                    ))}
                  </div>
                </div>
              )}
            </div>
            {/* 自由文本 + 默认档 = 会被后端 400；提前说清，不让使用者白提交（不静默吞掉） */}
            {form.roleText.trim() && form.roleMode === 'template' && (
              <p className="mt-2 text-caption text-amber-400/80" data-testid="assembly-role-text-hint">
                自由文本只在 template+text / full-system 档生效；默认档提交会被后端 400（不静默忽略）。
              </p>
            )}
          </Card>

          <Card title="② 大脑">
            <div id="step-brain" className="grid gap-3 md:grid-cols-2">
              <Input value={form.modelId} onChange={(e) => set('modelId', e.target.value)} list="assembly-model-options" data-testid="assembly-model" placeholder={llmCatalog?.model ? '留空 = 跟随母体（' + llmCatalog.model + '）' : '留空 = 跟随母体'} size="md" />
              <datalist id="assembly-model-options">
                {(llmCatalog?.options ?? []).map((o) => (
                  <option key={String(o.model)} value={String(o.model ?? '')}>
                    {o.source === 'deployment' ? '部署默认' : '已声明'}</option>
                ))}
              </datalist>
              <Input value={form.temperature} onChange={(e) => set('temperature', e.target.value)} inputMode="decimal" data-testid="assembly-temperature" placeholder="生成温度 0.0–2.0（留空 = 默认，不是 0）" size="md" />
            </div>
            <p className="mt-2 text-caption text-slate-500">
              执行后端（inproc / subprocess / container）由部署配置决定，不在本页选；
              当前可用性与缺口见右侧「执行后端」面。
            </p>
          </Card>

          <Card title="③ 记忆">
            <div id="step-memory" className="grid gap-3 md:grid-cols-2">
              <Input value={form.memoryProvider} onChange={(e) => set('memoryProvider', e.target.value)} data-testid="assembly-memory" placeholder="记忆提供商（声明字段）" size="md" />
              <Select value={form.memoryMode} onChange={(v) => set('memoryMode', v)} data-testid="assembly-memory-mode" size="sm" placeholder="记忆档：不表态（后端默认 none）" placeholderOptionDisabled={false} options={[{ label: 'brokered（母体代管；本页只提供这一档）', value: 'brokered' }]} />
            </div>

            <div className="mt-3">
              <div className="mb-1.5 text-body text-slate-400">
                可装载的主题类（向量记忆 / 知识库 / 经验 同用一份词表）
              </div>
              <TopicPicker
                value={form.topics}
                onChange={(next) => set('topics', next)}
                testId="assembly-topic"
              />
              <div className="mt-1 text-caption text-slate-500" data-testid="assembly-topic-hint">
                只选 <code>general</code> 时不发声明（后端按未声明处理，只读兜底类）；
                勾了别的类才随创建请求发 <code>memory_topics</code> —— 与记忆档位无关，
                none 档也能声明。
              </div>
            </div>

            <p className="mt-2 text-caption text-slate-500" data-testid="assembly-memory-note">
              记忆档 <code>memory_mode</code>（none / brokered / scoped）**已接线**，由后端消费；
              scoped 档还要求 <code>memory_scope</code> 的 tenant/workspace/subject 三要素，
              本页不给域输入，故不提供 scoped（会 400，不做假选项）。
              未给域时 brokered 的「母体代管记忆」会如实降级为空，但**按类装载**照常生效
              （它读的是 <code>memory_topics</code>，不是记忆域）。
              实际生效/降级以「分身」列表的 memory 视图为准。
            </p>
          </Card>

          <Card title="④ 工具与技能（只读说明）">
            <div
              className="mb-3 rounded-lg border border-slate-800 bg-slate-900/40 px-3 py-2 text-body text-slate-300"
              data-testid="assembly-active-line"
            >
              当前生效主线：
              <span className="font-mono text-cyan-300">
                {activeLine === undefined ? '未取到（后端不可用）' : (activeLine === null ? '未装线（只读默认集）' : activeLine)}
              </span>
              <span className="ml-2 text-caption text-slate-500">与「主线档案」视图同源（GET /api/agent-lines 的 active）</span>
            </div>
            <p id="step-hands" className="text-body text-slate-400">
              分身的工具集由「主线档案 + SubAgentToolset」在**委派时**装配（去 govern、去 §5.7 机制 3 硬禁），
              SubagentConfig 里没有 line 字段，本页不提供"选主线"——那会暗示它能决定工具集。
              如需调整，请到「主线档案」视图。
            </p>
            <Input value={form.toolSources} onChange={(e) => set('toolSources', e.target.value)} data-testid="assembly-tools" placeholder="工具源（逗号分隔；声明字段，尚未接线）" size="md" className="mt-3" />
          </Card>

          <Card title="⑤ 权限与边界">
            <div id="step-boundary" className="flex flex-col gap-3">
              <div className="flex flex-wrap gap-1.5">
                {PERMISSIONS.map((p) => {
                  const on = form.permissions.includes(p)
                  return (
                    <Button
                      key={p}
                      type="button"
                      size="xs"
                      variant={on ? 'accent' : 'default'}
                      className="rounded-full"
                      onClick={() => togglePermission(p)}
                      data-testid={'assembly-permission-' + p}
                      aria-pressed={on}
                    >{p}</Button>
                  )
                })}
              </div>
              <Input value={form.ttlSeconds} onChange={(e) => set('ttlSeconds', e.target.value)} inputMode="numeric" data-testid="assembly-ttl" placeholder="TTL 秒（留空 = 永久；委派时后端按契约⑦收敛）" size="md" />
              <p className="text-caption text-slate-500">
                权限交给容器沙箱（Sandbox.allowed_permissions）；自主权 L1–L5 与审批在派发侧生效，
                尚未进 SubagentConfig（见右侧「自主权分级」面）。
              </p>
            </div>
          </Card>

          <Card title="⑥ 生成与带走">
            <div id="step-generate" className="flex flex-col gap-3">
              <div className="flex items-center gap-2">
                <pre
                  data-testid="assembly-preview"
                  className="max-h-56 flex-1 overflow-auto rounded-lg border border-slate-800 bg-slate-950 p-3 text-caption leading-5 text-slate-300"
                >{previewText}</pre>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <Button type="button" onClick={copyPreview} data-testid="assembly-copy" variant="default" size="xs"><ClipboardCopy size={12} /> 复制预览</Button>
                <Button type="button" onClick={create} disabled={busy || !form.name.trim()} data-testid="assembly-create" variant="primary" size="sm">{busy ? <Loader2 size={14} className="animate-spin" /> : <Rocket size={14} />} 生成分身</Button>
                <span className="text-caption text-slate-600">预览即真实请求体（同一序列化函数）</span>
              </div>
              <div className="rounded-lg border border-slate-800 bg-slate-900/40 px-3 py-2 text-caption text-slate-500">
                可带走（bundle 导出/导入 + 离线包下载）已接线；离线运行：local 推理已接线、container 需镜像内对端；
                离线依赖清单 <code>environment.offline_ready</code> 是**覆盖判定**（用
                scripts/build_offline_pack.py 在联网机预构建 wheelhouse）—— 见「可带走 bundle」面。
              </div>
            </div>
          </Card>
        </div>

        {/* 右：主权清单 */}
        <aside className="flex flex-col gap-3" data-testid="sovereignty-panel">
          <Card title="主权清单">
            {sovereignty ? (
              <div className="flex flex-col gap-2">
                <div className="flex items-center gap-2 text-xs text-slate-400" data-testid="sovereignty-summary">
                  <ShieldCheck size={13} className="text-emerald-400" />
                  拥有 {sovereignty.summary.owned} · 声明未接线 {sovereignty.summary.partial} · 未做 {sovereignty.summary.missing}
                  {sovereignty.summary.partial === 0 && sovereignty.summary.missing === 0
                    ? <span className="text-emerald-400/90">（无真缺口；展开项里的「边界 / 已知限制」不是未做）</span>
                    : null}
                  <Badge color="cyan">{sovereignty.maturity.current}</Badge>
                </div>
                <p className="text-caption text-slate-500">点任一面看"凭什么"（证据 / 边界或缺口 / 计划阶段）</p>
                {sovereignty.layers.map((layer) => (
                  <div key={layer.key} className="flex flex-col gap-1">
                    <div className="mt-1 text-caption font-medium text-slate-500">{layer.label} · {layer.question}</div>
                    {layer.faces.map((key) => {
                      const face = sovereignty.faces.find((f) => f.key === key)
                      if (!face) return null
                      return <FaceRow key={key} face={face} expanded={expanded === key} onToggle={() => setExpanded(expanded === key ? '' : key)} />
                    })}
                  </div>
                ))}
              </div>
            ) : (
              <p className="text-xs text-slate-500">主权清单不可用（后端投影未就绪）</p>
            )}
          </Card>
        </aside>
      </div>
    </div>
  )
}

function FaceRow({ face, expanded, onToggle }: { face: SovereigntyFace; expanded: boolean; onToggle: () => void }) {
  return (
    <div data-testid={'sovereignty-face-' + face.key}>
      <Button type="button" onClick={onToggle} aria-expanded={expanded} className="w-full justify-start" variant="default" size="xs">
        <span>{face.label}</span>
        <Badge color={STATE_COLOR[face.state] ?? 'slate'}>{face.state_label}</Badge>
      </Button>
      {expanded && (
        <div className="mb-1 rounded-md border border-slate-800 bg-slate-950/60 px-2 py-1.5 text-caption leading-5 text-slate-400">
          <div>{face.evidence}</div>
          {face.evidence_files.length > 0 && (
            <div className="mt-1 font-mono text-micro text-slate-500">{face.evidence_files.join('  ')}</div>
          )}
          {face.gap && (
            <div className={face.state === 'owned' ? 'mt-1 text-slate-400' : 'mt-1 text-amber-400/80'}>
              {face.state === 'owned' ? '边界 / 已知限制：' : '缺口：'}{face.gap}
            </div>
          )}
          {face.next_stage && <div className="text-slate-500">计划：{face.next_stage}</div>}
        </div>
      )}
    </div>
  )
}