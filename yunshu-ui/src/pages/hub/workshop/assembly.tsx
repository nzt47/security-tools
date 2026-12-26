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
import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { ChevronDown, ChevronRight, ClipboardCopy, Hammer, Loader2, Rocket, Save, ShieldCheck, Users } from 'lucide-react'
import { Badge, Button, Card, ErrorBox, hubPost, Input, Loading, SectionTitle, Select, Textarea } from '../components/ui'
import { Card as UiCard } from '@/components/ui'
import { SUBAGENT_CREATE, SUBAGENT_LIST } from '@/api/endpoints'
import { getEnvelope } from '@/api/envelope'
import {
  DEFAULT_ROLE_TIERS,
  EMPTY_ASSEMBLE_FORM,
  buildCreatePayload,
  fetchSovereignty,
  fetchSubagentTemplates,
  saveSubagentTemplate,
  deleteSubagentTemplate,
  templateToForm,
  buildTemplatePayload,
  type AssembleForm,
  type SubagentTemplate,
  type SovereigntyFace,
  type SovereigntyReport,
} from '@/lib/subagentApi'
// 与「主线档案」同源：需要时可用某条线**收窄**委派工具集（2026-12-10 起可选，不再是只读）
import { fetchLine, fetchLines, type LineProfile } from '@/lib/agentLinesApi'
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

/** 起点模板的**唯一真源是后端**（config/subagent_templates 内置 + data/ 用户保存）。
 *  【2026-12-10 为什么删掉前端常量】原来四个模板写死在这里：调好的配方关掉页面就没了，
 *  也没法"把这个分身再开一个"。现在列表走 GET /api/subagent/templates；
 *  接口失败就如实显示错误，**不用前端常量兜底**（兜底会让人以为模板还在）。 */

const STATE_COLOR: Record<string, 'green' | 'amber' | 'slate'> = {
  owned: 'green',
  partial: 'amber',
  missing: 'slate',
}

/** 六步卡片（标题 + 可折叠正文）。id 只用于折叠状态与用例，不再做左侧跳转锚点 */
const STEPS = [
  { id: 'identity', label: '① 身份与角色' },
  { id: 'brain', label: '② 大脑' },
  { id: 'memory', label: '③ 记忆' },
  { id: 'hands', label: '④ 工具与技能' },
  { id: 'boundary', label: '⑤ 权限与边界' },
  { id: 'generate', label: '⑥ 生成与带走' },
] as const

/** 折叠状态持久化：这是版式偏好（"我只看第 ② 步"），刷新不该跳回全展开 */
const COLLAPSED_KEY = 'yunshu.assembly.collapsed'

const readCollapsedIds = (): string[] => {
  try {
    const raw = localStorage.getItem(COLLAPSED_KEY)
    if (!raw) return []
    const arr = JSON.parse(raw)
    if (!Array.isArray(arr)) return []
    return arr.filter((x): x is string => typeof x === 'string' && STEPS.some((s) => s.id === x))
  } catch {
    return []
  }
}

/**
 * 单张装配卡片：收起时只剩一条标题细条（无内边距空壳），展开时显示正文。
 * 标题本身是按钮（整条可点，键盘可达），右侧箭头表示当前状态。
 */
function StepCard({
  step, collapsed, onToggle, children,
}: {
  step: { id: string; label: string }
  collapsed: boolean
  onToggle: () => void
  children: ReactNode
}) {
  return (
    <UiCard
      className="overflow-hidden"
      data-testid={'assembly-card-' + step.id}
      data-step-card={step.id}
      data-collapsed={collapsed ? 'true' : 'false'}
    >
      <Button
        type="button"
        variant="plain"
        size="bare"
        onClick={onToggle}
        hint={collapsed ? '展开该装配步骤' : '收起该装配步骤'}
        aria-expanded={!collapsed}
        data-testid={'assembly-card-toggle-' + step.id}
        className="flex w-full items-center justify-start gap-2 px-4 py-2.5 text-left"
      >
        <span className="flex-1 text-body font-medium text-foreground">{step.label}</span>
        {collapsed ? <ChevronRight size={13} className="shrink-0 text-slate-400" /> : <ChevronDown size={13} className="shrink-0 text-slate-400" />}
      </Button>
      {!collapsed && <div className="border-t border-border p-4">{children}</div>}
    </UiCard>
  )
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
  // 可选主线（收窄委派工具集用）：列表 + 选中那条"派分身实际能拿到什么"（后端投影）
  const [lines, setLines] = useState<LineProfile[]>([])
  const [lineGrant, setLineGrant] = useState<{ tools?: string[]; dropped?: string[]; note?: string; zero?: boolean } | null>(null)
  const [lineLoading, setLineLoading] = useState(false)
  const [expanded, setExpanded] = useState('')
  // 【2026-12-02 Owner 定稿】左侧定位标签不要了：六步直接做成**可折叠卡片**
  // （收起只剩标题细条），支持单张切换 + 全部展开/全部收起；折叠状态记忆。
  const [collapsedIds, setCollapsedIds] = useState<string[]>(readCollapsedIds)
  const isCollapsed = (id: string) => collapsedIds.includes(id)
  const saveCollapsed = (next: string[]) => {
    setCollapsedIds(next)
    try { localStorage.setItem(COLLAPSED_KEY, JSON.stringify(next)) } catch { /* 仅内存态 */ }
  }
  const toggleStep = (id: string) => {
    saveCollapsed(isCollapsed(id) ? collapsedIds.filter((x) => x !== id) : [...collapsedIds, id])
  }
  const expandAll = () => saveCollapsed([])
  const collapseAll = () => saveCollapsed(STEPS.map((s) => s.id))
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
      fetchSubagentTemplates().then(setTemplates).catch((e) => setTplError(String(e))),
      // 与「主线档案」同源：active 只作"当前生效"提示；真正的"选线"是下面那个 Select（收窄用）
      fetchLines()
        .then((r) => { setActiveLine(r?.active ?? null); setLines(r?.lines ?? []) })
        .catch(() => setActiveLine(undefined)),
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
  /** 选一条主线（只收窄委派工具集）：同时取回"派分身实际能拿到什么"的后端投影 */
  const pickLine = (id: string) => {
    set('lineId', id)
    setLineGrant(null)
    if (!id) return
    setLineLoading(true)
    fetchLine(id)
      .then((d) => setLineGrant(d?.subagent_assembly?.delegate_grant ?? null))
      .catch(() => setLineGrant(null))
      .finally(() => setLineLoading(false))
  }

  const applyRoleSet = (s: RolePromptSetLite) => {
    setForm((f) => ({
      ...f,
      roleText: s.body,
      roleMode: f.roleMode === 'template' ? 'template+text' : f.roleMode,
    }))
    setMessage('已套用方案「' + s.title + '」' + (form.roleMode === 'template' ? '，档位已切到「模板 + 自由文本（进约束）」' : ''))
  }

  const [templates, setTemplates] = useState<SubagentTemplate[]>([])
  const [tplError, setTplError] = useState('')
  const [tplBusy, setTplBusy] = useState(false)
  const [tplId, setTplId] = useState('')
  const [tplTitle, setTplTitle] = useState('')

  const loadTemplates = () => {
    setTplError('')
    fetchSubagentTemplates()
      .then(setTemplates)
      .catch((e) => { setTemplates([]); setTplError(String(e)) })
  }

  const applyTemplate = (t: SubagentTemplate) => {
    setForm({ ...EMPTY_ASSEMBLE_FORM, permissions: ['read'], ...templateToForm(t) })
    setMessage('已套用模板「' + t.title + '」' + (t.builtin ? '（内置只读）' : ''))
  }

  /** 删除自己的模板（内置模板只读：后端 409，这里不出按钮） */
  const removeTemplate = async (id: string) => {
    setTplError('')
    try {
      await deleteSubagentTemplate(id)
      setMessage('已删除模板「' + id + '」')
      loadTemplates()
    } catch (e) { setTplError(String(e)) }
  }

  /** 把当前表单存成模板：只收有消费者的字段（buildTemplatePayload 与后端白名单同源） */
  const saveTemplate = async () => {
    setTplError(''); setTplBusy(true)
    try {
      const rec = await saveSubagentTemplate(buildTemplatePayload(form, { id: tplId, title: tplTitle }))
      setMessage('已保存模板「' + rec.title + '」（' + rec.id + '）')
      setTplId(''); setTplTitle('')
      loadTemplates()
    } catch (e) { setTplError(String(e)) } finally { setTplBusy(false) }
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

  if (loading) return <div className="p-6"><Loading text="正在装配…" /></div>

  const templateIds = (roleCatalog?.templates ?? []).map((t) => String(t.id || ''))
  const extraTemplate = form.roleTemplate && !templateIds.includes(form.roleTemplate)

  return (
    <div className="p-6">
      <SectionTitle title="组装台" description="按主权二十面拼装一个分身：装什么、缺什么，一目了然" />
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <Hammer size={14} className="text-cyan-400" />
        <span className="text-xs text-slate-500">起点模板：</span>
        {templates.map((t) => (
          <Button key={t.id} type="button" onClick={() => applyTemplate(t)}
            hint={(t.description || '') + (t.builtin ? '（内置只读）' : '（已保存的模板）')}
            data-testid={'assembly-template-' + t.id} variant="default" size="xs">{t.title}</Button>
        ))}
        {tplError && (
          <span className="text-caption text-amber-400" data-testid="assembly-templates-error">
            模板加载失败：{tplError}（<strong>不用前端常量兜底</strong>，避免以为是后端模板）
          </span>
        )}
        <span className="ml-auto flex items-center gap-1">
          <Button type="button" onClick={expandAll} variant="default" size="xs" data-testid="assembly-expand-all" hint="展开全部六步">全部展开</Button>
          <Button type="button" onClick={collapseAll} variant="default" size="xs" data-testid="assembly-collapse-all" hint="全部收起成只显示标题的细条">全部收起</Button>
          <Button type="button" onClick={onShowAgents} data-testid="assembly-go-agents" variant="default" size="xs"><Users size={11} /> 去分身列表</Button>
        </span>
      </div>

      {error && <div className="mb-3"><ErrorBox message={error} /></div>}
      {message && (
        <div className="mb-3 rounded-lg border border-emerald-800/60 bg-emerald-950/30 px-3 py-2 text-xs text-emerald-300" data-testid="assembly-message">{message}</div>
      )}

      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_300px]">
        {/* 配置区：六步卡片可各自折叠（收起只剩标题细条），工具栏可全部展开/收起 */}
        <div className="flex flex-col gap-3">
          <StepCard step={STEPS[0]} collapsed={isCollapsed('identity')} onToggle={() => toggleStep('identity')}>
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

          </StepCard>

          <StepCard step={STEPS[1]} collapsed={isCollapsed('brain')} onToggle={() => toggleStep('brain')}>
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
          </StepCard>

          <StepCard step={STEPS[2]} collapsed={isCollapsed('memory')} onToggle={() => toggleStep('memory')}>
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
              记忆档 <code>memory_mode</code>（none / brokered / scoped）<strong>已接线</strong>，由后端消费；
              scoped 档还要求 <code>memory_scope</code> 的 tenant/workspace/subject 三要素，
              本页不给域输入，故不提供 scoped（会 400，不做假选项）。
              未给域时 brokered 的「母体代管记忆」会如实降级为空，但<strong>按类装载</strong>照常生效
              （它读的是 <code>memory_topics</code>，不是记忆域）。
              实际生效/降级以「分身」列表的 memory 视图为准。
            </p>
          </StepCard>

          <StepCard step={STEPS[3]} collapsed={isCollapsed('hands')} onToggle={() => toggleStep('hands')}>
            {/* 主线（可选）：钉一条线 = 只收窄委派工具集（A2）。数据与投影都来自后端 */}
            <div className="mb-3">
              <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2">
                <span className="text-body text-slate-400">主线（可选：只收窄<strong>这个分身</strong>的委派工具集）</span>
                <span className="text-caption text-slate-500">母体自己的线不在这里改（见第 ④ 步说明）</span>
              </div>
              <Select
                size="md"
                value={form.lineId}
                onChange={(v) => pickLine(v)}
                data-testid="assembly-line-pick"
                aria-label="主线（只收窄委派工具集）"
                placeholder="不钉主线（使用只读调查默认集）"
                placeholderOptionDisabled={false}
                options={lines.filter((l) => l.enabled !== false).map((l) => ({
                  label: l.name ? l.name + "（" + l.id + "）" : l.id,
                  value: l.id,
                }))}
              />
              <div className="mt-1 text-caption text-slate-500" data-testid="assembly-line-pick-hint">
                钉主线只会<strong>减少</strong>分身能用的工具（只读调查默认集 ∩ 该线装配集），不会放大；
                不钉 = 只读调查默认集（读工具 + 隔离调查代码/纯计算沙盒）。下面这行由后端按派发路径同一份判定算出。
              </div>
              {lineLoading && (
                <div className="mt-1 text-caption text-slate-500">正在算这条线对分身开放什么…</div>
              )}
              {lineGrant && !lineLoading && (
                <div className="mt-1 text-caption" data-testid="assembly-line-grant">
                  {lineGrant.zero ? (
                    <span className="text-amber-400">
                      这条线与只读默认集<strong>零交集</strong>：分身将没有任何工具可用（一旦声称调工具，整次委派判越界失败）。
                    </span>
                  ) : (
                    <span className="text-slate-400">
                      派分身实际能拿到 {lineGrant.tools?.length ?? 0} 项：
                      {(lineGrant.tools ?? []).join("、") || "（无）"}
                    </span>
                  )}
                </div>
              )}
            </div>
            <div
              className="mb-3 rounded-lg border border-slate-800 bg-slate-900/40 px-3 py-2 text-body text-slate-300"
              data-testid="assembly-active-line"
            >
              母体当前生效主线：
              <span className="font-mono text-cyan-300">
                {activeLine === undefined ? '未取到（后端不可用）' : (activeLine === null ? '未装线（只读默认集）' : activeLine)}
              </span>
              <span className="ml-2 text-caption text-slate-500">与「主线模板」视图同源（GET /api/agent-lines 的 active）；它管的是母体，不是这个分身</span>
            </div>
            <p id="step-hands" className="text-body text-slate-400">
              分身的工具集在<strong>委派时</strong>装配（去 govern、去 §5.7 机制 3 硬禁），来源有两个、<strong>别混</strong>：
              <br />· <strong>本页这个分身</strong>：由<strong>上面那个「主线（可选）」下拉</strong>决定 —— 钉了线就按该线<strong>收窄</strong>
              （只减不增），不钉就是只读调查默认集（读工具 + 隔离调查代码/纯计算沙盒，项目文件与 Shell 不在内）；下面这条「母体当前生效主线」<strong>不参与</strong>。
              <br />· <strong><code>fan_out</code> 的任务</strong>：若没点名 line，会回落到<strong>母体当前生效主线</strong> —— 这是两条委派入口的既有差异，本页改不了。
              <br />要换母体的线，去「主线模板」；要让这个分身少拿工具，用上面的下拉。
            </p>
            <Input value={form.toolSources} onChange={(e) => set('toolSources', e.target.value)} data-testid="assembly-tools" placeholder="工具源（逗号分隔；声明字段，尚未接线）" size="md" className="mt-3" />
          </StepCard>

          <StepCard step={STEPS[4]} collapsed={isCollapsed('boundary')} onToggle={() => toggleStep('boundary')}>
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
                      hint={(on ? '取消' : '添加') + '该分身的权限「' + p + '」；权限交给沙箱，保存装配后生效'}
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
          </StepCard>

          <StepCard step={STEPS[5]} collapsed={isCollapsed('generate')} onToggle={() => toggleStep('generate')}>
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

              {/* 存为模板（P1，2026-12-10）：把这套配方固化下来，下次一键套用。
                  只存**有消费者**的字段（角色/档位/权限/记忆档/模型/TTL）；
                  工具/技能/窗口不存 —— 它们由激活主线在委派时决定（见页面头注释）。 */}
              <div className="flex flex-wrap items-end gap-2 rounded-lg border border-slate-800 bg-slate-900/40 px-3 py-2"
                data-testid="assembly-save-template">
                <div className="flex flex-col gap-1">
                  <span className="text-micro text-slate-500">模板 id</span>
                  <Input size="sm" value={tplId} onChange={(e) => setTplId(e.target.value)}
                    data-testid="assembly-tpl-id" placeholder="my-review（小写/数字/-/_）" />
                </div>
                <div className="flex flex-col gap-1">
                  <span className="text-micro text-slate-500">显示名</span>
                  <Input size="sm" value={tplTitle} onChange={(e) => setTplTitle(e.target.value)}
                    data-testid="assembly-tpl-title" placeholder="我的审查" />
                </div>
                <Button type="button" variant="accent" size="xs" onClick={() => void saveTemplate()}
                  disabled={tplBusy || !tplId.trim() || !tplTitle.trim()}
                  data-testid="assembly-tpl-save"
                  hint="把当前这套配置存成模板（只存有消费者的字段）。同 id 会覆盖你自己的模板；内置模板只读。">
                  {tplBusy ? <Loader2 size={12} className="animate-spin" /> : <Save size={12} />} 存为模板
                </Button>
                <span className="text-micro text-slate-600">存到 data/subagent_templates/；内置模板在 config/ 只读</span>
              </div>
              {/* 我保存的模板：可删（内置模板只读，不出删除按钮） */}
              {templates.some((t) => !t.builtin) && (
                <div className="flex flex-wrap items-center gap-2 text-micro text-slate-500" data-testid="assembly-my-templates">
                  <span>我保存的模板：</span>
                  {templates.filter((t) => !t.builtin).map((t) => (
                    <span key={t.id} className="inline-flex items-center gap-1 rounded-md border border-slate-700 px-2 py-0.5">
                      {t.title}
                      <Button type="button" variant="ghost" size="icon-sm"
                        aria-label={'删除模板 ' + t.id}
                        onClick={() => void removeTemplate(t.id)}
                        hint={'删除用户模板「' + t.title + '」（内置模板只读，不能删）'}>
                        ×
                      </Button>
                    </span>
                  ))}
                </div>
              )}
              <div className="rounded-lg border border-slate-800 bg-slate-900/40 px-3 py-2 text-caption text-slate-500">
                可带走（bundle 导出/导入）已接线；离线包构建/下载已搬到「带走 / 自复制」；离线运行：local 推理已接线、container 需镜像内对端；
                离线依赖清单 <code>environment.offline_ready</code> 是<strong>覆盖判定</strong>（用
                scripts/build_offline_pack.py 在联网机预构建 wheelhouse）—— 见「可带走 bundle」面。
              </div>
            </div>
          </StepCard>
        </div>

        {/* 右：主权清单 */}
        <aside className="flex flex-col gap-3" data-testid="sovereignty-panel">
          <Card title="主权清单">
            {sovereignty ? (
              <div className="flex flex-col gap-2">
                <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-slate-400" data-testid="sovereignty-summary">
                  <ShieldCheck size={13} className="text-emerald-400" />
                  <span className="whitespace-nowrap">拥有 {sovereignty.summary.owned} · 声明未接线 {sovereignty.summary.partial} · 未做 {sovereignty.summary.missing}</span>
                  {(sovereignty.summary.needs_enable ?? 0) > 0 && (
                    <span data-testid="sovereignty-needs-enable-count"
                      className="whitespace-nowrap text-amber-400/90"
                      title="有实现但默认关：需要显式开启才生效（不是未做）">
                      其中 {sovereignty.summary.needs_enable} 面需开启
                    </span>
                  )}
                  <Badge color="cyan">{sovereignty.maturity.current}</Badge>
                  {sovereignty.summary.partial === 0 && sovereignty.summary.missing === 0
                    ? <span className="basis-full text-emerald-400/90">（无真缺口；展开项里的「边界 / 已知限制」不是未做）</span>
                    : null}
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
      <Button type="button" onClick={onToggle} aria-expanded={expanded} className="w-full justify-start" variant="default" size="xs" hint={expanded ? '收起该主权面的说明' : '展开查看该主权面的说明与开关状态；只读'}>
        <span>{face.label}</span>
        <Badge color={STATE_COLOR[face.state] ?? 'slate'}>{face.state_label}</Badge>
        {face.default_on === false && (
          <span data-testid={'sovereignty-needs-enable-' + face.key}
            className="text-micro text-amber-400/90"
            title={face.enable_switch
              ? face.enable_switch.howto + '（' + face.enable_switch.key + '）'
              : '有实现但默认关：需要显式开启才生效'}>
            需开启{face.enable_switch?.short ? ' · ' + face.enable_switch.short : ''}
          </span>
        )}
      </Button>
      {expanded && (
        <div className="mb-1 rounded-md border border-slate-800 bg-slate-950/60 px-2 py-1.5 text-caption leading-5 text-slate-400">
          <div>{face.evidence}</div>
          {face.evidence_files.length > 0 && (
            <div className="mt-1 font-mono text-micro text-slate-500">{face.evidence_files.join('  ')}</div>
          )}
          {face.default_on === false && face.enable_switch && (
            <div className="mt-1 text-slate-300" data-testid={'sovereignty-howto-' + face.key}>
              怎么开：{face.enable_switch.howto}
              <span className="ml-1 font-mono text-micro text-slate-500">
                {face.enable_switch.key} · {face.enable_switch.risk} 级
                {face.enable_switch.needs_restart ? ' · 需重启' : ''}
              </span>
            </div>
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
