/**
 * identityPrompt —— 合并「身份提示词」功能的数据层 + 状态 Hook
 * ------------------------------------------------------------------
 * 提示词实验室的「系统提示词（身份提示词）」区直接编辑后端真实配置：
 *   GET   /api/system-prompt/config            载入配置（sections/registry/stats/summary）
 *   POST  /api/system-prompt/config            保存启停/自定义内容
 *   POST  /api/system-prompt/config/reset      恢复默认
 *   POST  /api/system-prompt/config/preview    按当前（可未保存）配置生成真实注入模板
 * 预览/真实输出所注入的 system message 由服务端模板引擎生成（本地不再维护
 * 一套与线上脱节的「7 段沙箱组件」——深度数据合并）。
 */
import { useEffect, useLayoutEffect, useRef, useState, useCallback } from 'react'
import { hubGet, hubPost, hubPut, hubDelete } from '../hub/components/ui'

import {
  SUBAGENT_LIST,
  SUBAGENT_PROMPT_TEMPLATES,
  SYSTEM_PROMPT_CONFIG,
  SYSTEM_PROMPT_CONFIG_APPLY,
  SYSTEM_PROMPT_CONFIG_PREVIEW,
  SYSTEM_PROMPT_CONFIG_RESET,
} from '@/api/endpoints';

// ─── 后端返回结构（宽容类型，字段缺失时回退） ────────────────────────

export interface IdentitySummary {
  total_enabled_tokens?: number
  total_disabled_count?: number
  grand_total?: number
  savings_when_off?: number
  base_template_tokens?: number
}

export interface IdentityMeta {
  key: string
  label?: string
  description?: string
  tokens?: number
  range?: string
  note?: string
  editable?: boolean
  configurable?: boolean
  ui_type?: string
  badge_key?: string
  sub_keys?: string[]
  children?: IdentityMeta[]
}

export interface IdentityStatsItem {
  enabled?: boolean
  tokens?: number
  range?: string
  note?: string
  editable?: boolean
  has_custom?: boolean
  token_limit?: number
}

/** 单个配置节（sections[key]，源自后端存储，宽容解析） */
export interface IdentityRawSection {
  key?: string
  enabled?: boolean
  label?: string
  description?: string
  custom_content?: string
  token_limit?: number
  extra_params?: Record<string, unknown>
  [k: string]: unknown
}

export interface IdentityConfigResponse {
  version?: number
  sections?: Record<string, IdentityRawSection>
  registry?: IdentityMeta[]
  stats?: Record<string, IdentityStatsItem>
  summary?: IdentitySummary
  has_custom_template?: boolean
  /** 全量发出信息（后端 compute_emit_info）：发出内容 / 发出顺序 / 发出阶段 */
  emit_info?: Record<string, IdentityEmitInfo>
  /** 发出阶段中文标签（system_prompt / tools / user_message / runtime） */
  emit_stage_labels?: Record<string, string>
}

/** 单个配置项的「发出信息」：真正进入请求的内容与时机 */
export interface IdentityEmitInfo {
  /** 发出内容原文（启用时才有值；如 {skill_instructions}） */
  emit_text?: string
  /** 发出顺序（= 拼进 system message 的先后位置，面板排序依据） */
  emit_order?: number
  /** 发出阶段：system_prompt / tools / user_message / runtime */
  emit_stage?: string
  /** 是否真正发出（未启用 / 未参与组装 → false） */
  emitted?: boolean
}

/** 渲染行：把 sections[key] + registry/stats 元信息合成为面板可直接消费的结构 */
export interface IdentityRow {
  key: string
  enabled: boolean
  label: string
  description: string
  customContent: string
  tokenLimit: number
  editable: boolean
  estimate: number
  range: string
  note: string
  hasCustom: boolean
  moduleAvailable: boolean
  moduleBadge: boolean
  /** 发出内容（启用时显示在提示词区域；如 {skill_instructions}） */
  emitText: string
  /**
   * 发出内容说明（后端 emit_info.emit_text 原文；启用与否都保留）。
   * 用于右侧「不在 system message 模板里的节」清单展示与悬停/聚焦联动高亮：
   * 这些额外组件（工具定义 / 智能工具选择 / 工具催促消息 / 工作记忆 等）不在
   * system_prompt 模板里，但后端仍给出「实际走哪条通道/发出什么」的说明；
   * 未启用时 emitText 为空（未发出），右侧清单用本字段说明它若启用会走哪条通道。
   */
  emitHint: string
  /** 发出顺序（面板排序依据：拼进 system message 的先后顺序） */
  emitOrder: number
  /** 发出阶段标签（system message 注入 / tools 参数 / …） */
  emitStageLabel: string
  /**
   * 发出阶段原值（system_prompt / tools / user_message / runtime）。
   * 【2026-11-15】原先只有中文标签：判断"这一节在不在最后那段模板里"只能比字符串，
   * 一是脆弱、二是界面无法解释"预览为什么到记忆线索就停了"。存原值即可判。
   */
  emitStage: string
  /** 是否真正发出 */
  emitted: boolean
}

const unwrapObj = <T,>(r: unknown): T => {
  const rr = r as { data?: T }
  return (rr?.data ?? r) as T
}

/**
 * 展示顺序：后端 registry（= 官方 UI/渲染顺序）优先，再补 registry 未覆盖的配置节。
 * 聚合节（如 current_status）本身不是配置节，其 children（body_status/mode_info）
 * 按 registry 顺序拆为独立卡片展示。
 */
export function buildDisplayOrder(sections: Record<string, IdentityRawSection>, registry?: IdentityMeta[]): string[] {
  const ordered: string[] = []
  const seen = new Set<string>()
  const append = (k: string) => {
    if (k && k in sections && !seen.has(k)) {
      seen.add(k)
      ordered.push(k)
    }
  }
  if (Array.isArray(registry)) {
    for (const item of registry) {
      append(item.key)
      for (const child of item.children ?? []) append(child.key)
    }
  }
  for (const k of Object.keys(sections)) append(k)
  return ordered
}

/** 汇总每节展示元信息（registry + 其 children 拍平，供逐节查询） */
export function buildMetaMap(registry?: IdentityMeta[]): Map<string, IdentityMeta> {
  const map = new Map<string, IdentityMeta>()
  if (!Array.isArray(registry)) return map
  for (const item of registry) {
    map.set(item.key, item)
    for (const child of item.children ?? []) map.set(child.key, { ...child, sub_keys: item.sub_keys })
  }
  return map
}

export function buildRows(
  sections: Record<string, IdentityRawSection>,
  registry?: IdentityMeta[],
  stats?: Record<string, IdentityStatsItem>,
  emitInfo?: Record<string, IdentityEmitInfo>,
  emitStageLabels?: Record<string, string>,
  /** 当前真实的注入模板（后端模板引擎产出）：用于按「实际发出位置」排序 */
  template?: string,
): IdentityRow[] {
  const meta = buildMetaMap(registry)
  const statOf = (k: string) => stats?.[k]
  const emitOf = (k: string) => emitInfo?.[k]
  const rows = buildDisplayOrder(sections, registry).map((key) => {
    const sec = sections[key] ?? {}
    const m = meta.get(key)
    const s = statOf(key)
    const em = emitOf(key)
    const extra = (sec.extra_params ?? {}) as Record<string, unknown>
    const moduleAvailable = extra.module_available !== false
    const enabled = sec.enabled !== false
    const stage = String(em?.emit_stage ?? 'system_prompt')
    const custom = String(sec.custom_content ?? '')
    const editable = Boolean(s?.editable ?? m?.editable)
    // 发出内容：**仅可编辑节**有自定义内容时以自定义内容为准（渲染函数原样返回），
    // 否则用后端给出的该节渲染原文（如技能指令 → {skill_instructions}）。
    // 【不易】L21：后端只有两个渲染函数读 custom_content —— identity
    // （agent/system_prompt_config.py:353/359）与 principles（:398/403）；
    // 其余节（skill_instructions:413、tool_status:421、memory_context:390）
    // **忽略** custom_content。若无条件优先 custom，经 API 给非可编辑节写入的
    // custom_content 会被面板当成"发出内容"显示 —— 与事实相反。
    // 故此处的判断口径与后端渲染保持一致：按 editable 收口。
    const emitText = (editable && custom.trim()) ? custom : String(em?.emit_text ?? '')
    // 真实发出位置：在当前模板中定位该节的发出内容 —— 排序即「拼进 system
    // message 的先后顺序」，且与左侧开关状态实时联动（模板每次改动都会刷新）。
    const pos = emitText ? (template ?? '').indexOf(emitText) : -1
    const serverOrder = Number(em?.emit_order ?? Number.MAX_SAFE_INTEGER)
    return {
      key,
      enabled,
      label: String(sec.label ?? m?.label ?? key),
      description: String(m?.description ?? sec.description ?? ''),
      customContent: custom,
      tokenLimit: Number(sec.token_limit ?? s?.token_limit ?? 0),
      editable,
      estimate: Number(s?.tokens ?? m?.tokens ?? 0),
      range: String(s?.range ?? m?.range ?? ''),
      note: String(s?.note ?? m?.note ?? ''),
      hasCustom: Boolean(s?.has_custom ?? custom.trim()),
      moduleAvailable,
      moduleBadge: Boolean(m?.badge_key),
      // 启用时显示发出内容（联动「提示词区域」）；未启用不显示（未发出）
      emitText: enabled ? emitText : '',
      emitHint: emitText,
      emitOrder: pos >= 0 ? pos : serverOrder,
      emitStageLabel: String(emitStageLabels?.[stage] ?? ''),
      emitStage: String(stage || ''),
      emitted: enabled && (pos >= 0 || Boolean(em?.emitted ?? enabled)),
    }
  })
  // 排序规则：按配置项被拼进 system message 的先后顺序（发出顺序）排列；
  // 未发出的项排在同组末尾，同序内保持注册表原序（稳定排序）。
  return rows
    .map((row, idx) => ({ row, idx }))
    .sort((a, b) => (a.row.emitOrder - b.row.emitOrder) || (a.idx - b.idx))
    .map((x) => x.row)
}

// ─── 状态 Hook：载入 / 启停 / 编辑 / 防抖模板预览 / 保存 / 重置 ───────

const PREVIEW_DEBOUNCE_MS = 600

export interface UseIdentityPromptResult {
  rows: IdentityRow[]
  rawSections: Record<string, IdentityRawSection>
  summary: IdentitySummary | null
  template: string
  templateLoading: boolean
  loading: boolean
  saving: boolean
  applying: boolean
  dirty: boolean
  error: string
  msg: string
  onToggle: (key: string) => void
  onEditContent: (key: string, content: string) => void
  onSave: () => void
  /** 保存 + 用后端模板引擎组装并写入运行时 data/system_prompt.txt（立即对后续 LLM 调用生效） */
  onApply: () => void
  onReset: () => void
  onReload: () => void
}

export function useIdentityPrompt(): UseIdentityPromptResult {
  const [sections, setSections] = useState<Record<string, IdentityRawSection>>({})
  const [registry, setRegistry] = useState<IdentityMeta[]>([])
  const [stats, setStats] = useState<Record<string, IdentityStatsItem>>({})
  const [emitInfo, setEmitInfo] = useState<Record<string, IdentityEmitInfo>>({})
  const [emitStageLabels, setEmitStageLabels] = useState<Record<string, string>>({})
  const [summary, setSummary] = useState<IdentitySummary | null>(null)
  const [template, setTemplate] = useState('')
  const [templateLoading, setTemplateLoading] = useState(false)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [applying, setApplying] = useState(false)
  const [dirty, setDirty] = useState(false)
  const [error, setError] = useState('')
  const [msg, setMsg] = useState('')
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const mountedRef = useRef(true)
  const sectionsRef = useRef(sections)
  // 【为什么是 useLayoutEffect 而不是 useEffect】sectionsRef 是「最新配置」的镜像，供
  // onToggle / onEditContent 在**不重建回调**的前提下读当前值（回调要稳定，否则每次输入
  // 都会重建整张卡片的 handler）。passive effect 在提交**之后**才跑，于是存在一段
  // 「配置刚到、卡片已渲染、effect 还没跑」的窗口：此时第一次点击进入 onToggle 会读到空
  // ref（cur 为 undefined）而**静默早退** —— 不报错、不发请求，开关也不翻。
  //   实证（2026-10-18）：CI run 39083064797 attempt 1 在 promptLabRequirements 的
  //   「技能指令联动」上红，失败形态是"模板仍是全启用"；本机加探针复现到同一形态，日志
  //   为 `key=skill_instructions refKeys=[] found=false` —— 即点击进了 handler，但 ref
  //   仍是空对象。layout effect 在提交阶段同步执行，该窗口不复存在。
  useLayoutEffect(() => {
    sectionsRef.current = sections
  }, [sections])

  /** 用后端模板引擎按当前（可未保存）配置生成注入文本 */
  const refreshTemplate = useCallback(async (sec: Record<string, IdentityRawSection>) => {
    if (!sec || Object.keys(sec).length === 0) return
    setTemplateLoading(true)
    try {
      const r = await hubPost<{ template?: string }>(SYSTEM_PROMPT_CONFIG_PREVIEW, {
        config: { sections: sec },
      })
      const text = String((r as { template?: string })?.template ?? '')
      if (mountedRef.current) setTemplate(text)
    } catch {
      // 预览失败（后端瞬时不可达等）：保留最近一次模板，不打断编辑
      if (mountedRef.current) setError('模板预览失败：保持最近一次注入内容（可稍后重试）')
    } finally {
      if (mountedRef.current) setTemplateLoading(false)
    }
  }, [])

  /** 完整载入配置（GET → 立即生成模板） */
  const reload = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const resp = unwrapObj<IdentityConfigResponse>(await hubGet(SYSTEM_PROMPT_CONFIG))
      const secs = resp.sections ?? {}
      setSections(secs)
      setRegistry(Array.isArray(resp.registry) ? resp.registry : [])
      setStats((resp.stats ?? {}) as Record<string, IdentityStatsItem>)
      setEmitInfo((resp.emit_info ?? {}) as Record<string, IdentityEmitInfo>)
      setEmitStageLabels((resp.emit_stage_labels ?? {}) as Record<string, string>)
      setSummary((resp.summary ?? null) as IdentitySummary | null)
      setDirty(false)
      await refreshTemplate(secs)
    } catch (e) {
      setError(`身份提示词配置加载失败：${e instanceof Error ? e.message : String(e)}（请确认后端已启动）`)
    } finally {
      if (mountedRef.current) setLoading(false)
    }
  }, [refreshTemplate])

  useEffect(() => {
    mountedRef.current = true
    void reload()
    return () => {
      mountedRef.current = false
      if (timerRef.current) clearTimeout(timerRef.current)
    }
  }, [reload])

  /** 编辑防抖：任何启停/文本变化 → 600ms 后重建真实模板（保证预览与注入一致） */
  const schedulePreview = useCallback((sec: Record<string, IdentityRawSection>) => {
    if (timerRef.current) clearTimeout(timerRef.current)
    timerRef.current = setTimeout(() => {
      void refreshTemplate(sec)
    }, PREVIEW_DEBOUNCE_MS)
  }, [refreshTemplate])

  const onToggle = useCallback((key: string) => {
    const prev = sectionsRef.current
    const cur = prev[key]
    if (!cur) return
    const moduleAvailable = ((cur.extra_params ?? {}) as Record<string, unknown>).module_available !== false
    const next = { ...prev, [key]: { ...cur, enabled: moduleAvailable ? !cur.enabled : false } }
    sectionsRef.current = next
    setSections(next)
    setDirty(true)
    schedulePreview(next)
  }, [schedulePreview])

  const onEditContent = useCallback((key: string, content: string) => {
    const prev = sectionsRef.current
    const cur = prev[key]
    if (!cur) return
    const next = { ...prev, [key]: { ...cur, custom_content: content } }
    sectionsRef.current = next
    setSections(next)
    setDirty(true)
    schedulePreview(next)
  }, [schedulePreview])

  const onSave = useCallback(async () => {
    if (saving) return
    setSaving(true)
    setMsg('')
    try {
      await hubPost(SYSTEM_PROMPT_CONFIG, { sections })
      if (timerRef.current) clearTimeout(timerRef.current)
      setMsg('系统提示词（身份提示词）配置已保存')
      await reload()
    } catch (e) {
      setMsg(`保存失败：${e instanceof Error ? e.message : String(e)}`)
    } finally {
      if (mountedRef.current) setSaving(false)
    }
  }, [sections, saving, reload])

  const onReset = useCallback(async () => {
    try {
      await hubPost(SYSTEM_PROMPT_CONFIG_RESET)
      setMsg('身份提示词已重置为默认')
      await reload()
    } catch (e) {
      setError(`重置失败：${e instanceof Error ? e.message : String(e)}`)
    }
  }, [reload])

  /**
   * 应用：保存当前配置 → 后端按 registry 顺序组装模板 → 写入运行时
   * data/system_prompt.txt（_sync_to_template_file），即时对后续 LLM 调用生效。
   * 返回的模板文本直接作为预览注入文本，免去二次 preview 请求。
   */
  const onApply = useCallback(async () => {
    if (applying) return
    setApplying(true)
    setMsg('')
    try {
      const r = await hubPost<{ template?: string; template_length?: number; synced?: boolean }>(
        SYSTEM_PROMPT_CONFIG_APPLY,
        { config: { sections: sectionsRef.current } },
      )
      if (timerRef.current) clearTimeout(timerRef.current)
      const text = String(r?.template ?? '')
      if (mountedRef.current) {
        if (text) setTemplate(text)
        setDirty(false)
        setMsg(
          `已应用：模板(${r?.template_length ?? text.length} 字符)已写入运行时 data/system_prompt.txt` +
            (r?.synced === false ? '（文件写入未成功，请检查 data 目录权限）' : '，后续 LLM 调用立即生效'),
        )
      }
      await reload()
    } catch (e) {
      if (mountedRef.current) {
        setMsg(`应用失败：${e instanceof Error ? e.message : String(e)}（确认后端已启动）`)
      }
    } finally {
      if (mountedRef.current) setApplying(false)
    }
  }, [applying, reload])

  return {
    rows: buildRows(sections, registry, stats, emitInfo, emitStageLabels, template),
    rawSections: sections,
    summary,
    template,
    templateLoading,
    loading,
    saving,
    applying,
    dirty,
    error,
    msg,
    onToggle,
    onEditContent,
    onSave,
    onApply,
    onReset,
    onReload: () => void reload(),
  }
}
// ─── 分身角色方案（按角色类型多套身份提示词） ──────────────────────────
//
// 数据源：`GET /api/subagent/list` 的 `role.prompt_sets`（后端 role_catalog 投影，
// 正文在 agent/subagent/role_prompt_library.py，与受控角色词表单一来源）。
// 这里只是把「有什么可复制的成稿」拿上屏；真正写进分身的仍是用户的 role_text（≤2000 字）。

export interface RolePromptSet {
  id: string
  title: string
  /** 适用场景（一句话） */
  scene: string
  /** 可整段复制的提示词正文 */
  body: string
  /** 正文字符数（后端算好一并给出，前端不再重复数） */
  chars?: number
  /** 用户自定义模板（data/role_prompt_templates.json）；静态方案库不带此字段 */
  custom?: boolean
}

export interface RolePromptSetGroup {
  role_id: string
  role_title: string
  role_note?: string
  sets: RolePromptSet[]
}

/** 自定义身份提示词模板（后端 role_prompt_templates 记录） */
export interface RolePromptTemplate {
  id: string
  role_id: string
  title: string
  scene: string
  body: string
  created_at?: string
  updated_at?: string
}

/** 新建自定义模板（POST /api/subagent/prompt-templates） */
export function createRolePromptTemplate(roleId: string, title: string, scene: string, body: string):
  Promise<{ ok?: boolean; error?: string; template?: RolePromptTemplate }> {
  return hubPost(SUBAGENT_PROMPT_TEMPLATES, { role_id: roleId, title, scene, body })
}

/** 更新自定义模板（PUT /api/subagent/prompt-templates/<id>） */
export function updateRolePromptTemplate(id: string, fields: { title?: string; scene?: string; body?: string }):
  Promise<{ ok?: boolean; error?: string; template?: RolePromptTemplate }> {
  return hubPut(SUBAGENT_PROMPT_TEMPLATES + '/' + encodeURIComponent(id), fields)
}

/** 删除自定义模板（DELETE /api/subagent/prompt-templates/<id>） */
export function deleteRolePromptTemplate(id: string):
  Promise<{ ok?: boolean; error?: string; deleted?: string }> {
  return hubDelete(SUBAGENT_PROMPT_TEMPLATES + '/' + encodeURIComponent(id))
}

export interface UseRolePromptSetsResult {
  groups: RolePromptSetGroup[]
  loading: boolean
  /** 取不到时 groups 为空（页面上只是少一块参考模板，不该报错刷屏） */
  error: string
}

/**
 * 从 `GET /api/subagent/list` 的载荷里取方案库。
 *
 * 【为什么单独一个纯函数】后端返回**统一信封**（`{code, data:{role:{prompt_sets}}}`），
 * 而这里也容忍平铺形状（测试替身/未来换信封）。取错层级的结果不是报错而是"整块不渲染"，
 * 属于最难发现的静默失败——所以把它抽出来单测两种形状。
 */
export function pickRolePromptSets(payload: unknown): RolePromptSetGroup[] {
  const root = payload && typeof payload === 'object' && 'data' in (payload as Record<string, unknown>)
    ? (payload as Record<string, unknown>).data
    : payload
  const role = root && typeof root === 'object' ? (root as Record<string, unknown>).role : undefined
  const list = role && typeof role === 'object' && Array.isArray((role as Record<string, unknown>).prompt_sets)
    ? ((role as Record<string, unknown>).prompt_sets as RolePromptSetGroup[])
    : []
  return list.filter((g) => g && Array.isArray(g.sets) && g.sets.length > 0)
}

export function useRolePromptSets(): UseRolePromptSetsResult {
  const [groups, setGroups] = useState<RolePromptSetGroup[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  useEffect(() => {
    let alive = true
    ;(async () => {
      try {
        const payload = await hubGet<unknown>(SUBAGENT_LIST)
        if (!alive) return
        setGroups(pickRolePromptSets(payload))
      } catch (e) {
        if (!alive) return
        setError(e instanceof Error ? e.message : String(e))
        setGroups([])
      } finally {
        if (alive) setLoading(false)
      }
    })()
    return () => {
      alive = false
    }
  }, [])

  return { groups, loading, error }
}
