/**
 * 主权分身 API 客户端 + 组装台**唯一**请求体序列化器
 * ------------------------------------------------------------------
 * 契约来源：`agent/server_routes/routes_subagent.py`（前缀 `/api/subagent`）。
 *
 * 【为什么把 buildCreatePayload 放在这里而不是组件里】
 *   组装台同时要展示「装配预览」和真的发「创建请求」。两处各拼一份 body，
 *   迟早分叉 —— 而"分叉的预览"比没有预览更坏：它会让人以为已经看过了。
 *   因此序列化只有一个纯函数，预览与请求**共用它**；守卫见 assembly.test.tsx
 *   （把预览文本与真实 POST body 做深比较，回退成分开拼立刻红）。
 *
 * 【为什么清单数据由后端给】`fetchSovereignty()` 直接取 `capabilities.py` 的三态
 *   投影；前端不自己判"某字段是否已接线"——那是第二份口径。
 */

import { request } from './apiClient'
import { SUBAGENT_CAPABILITIES, SUBAGENT_TEMPLATES, subagentTemplate } from '@/api/endpoints'
import { normalizeTopics } from '@/lib/topics'  // 词表唯一来源（与后端 agent/topics.py 对拍）

// ═══════════════════════════════════════════════════════════
//  主权清单（与 agent/subagent/capabilities.py 的投影对齐）
// ═══════════════════════════════════════════════════════════

export type SovereigntyState = 'owned' | 'partial' | 'missing'

export interface SovereigntyFace {
  key: string
  layer: string
  label: string
  question: string
  state: SovereigntyState
  /** 开箱是否生效：true=默认开 / false=需显式开启 / null=该面不适用（后端机器派生，别手写） */
  default_on?: boolean | null
  default_on_label?: string
  /** 「需开启」面**怎么开**：键 / 等级 / 措辞全由后端按 settings registry 派生（前端不判断等级） */
  enable_switch?: {
    key: string
    risk: string
    /** 徽章用的短句（如「A 直接切」「B 二次认证」），后端给，前端不拼 */
    short: string
    /** 悬停/展开用的长句（去哪开、要不要二次认证、要不要重启） */
    howto: string
    /** A/B 级可就地改；C 级只读（出现 C 级说明"需开启却改不了"，是缺口） */
    editable: boolean
    needs_restart: boolean
  }
  /** 后端派生的人读标签（拥有 / 声明未接线 / 未做）——前端不另立 */
  state_label: string
  evidence: string
  evidence_files: string[]
  gap: string
  /** 计划补齐的阶段（S3/S4/S5）；owned 的残余边界也可能标阶段 */
  next_stage: string
}

export interface SovereigntyLayer {
  key: string
  label: string
  question: string
  /** 该层包含的面键（有序） */
  faces: string[]
}

export interface MaturityLevel { key: string; label: string; note: string }

export interface SovereigntyReport {
  layers: SovereigntyLayer[]
  faces: SovereigntyFace[]
  summary: {
    owned: number
    partial: number
    missing: number
    total: number
    /** 需要显式开启才生效的面数（后端按真实开关派生；0 才是"开箱全可用"） */
    needs_enable?: number
  }
  maturity: { levels: MaturityLevel[]; current: string }
}

interface CapabilitiesPayload { ok?: boolean; capabilities?: SovereigntyReport }

/** 取主权清单（只读投影；失败时抛出，由调用方显示错误态） */
export async function fetchSovereignty(): Promise<SovereigntyReport> {
  const res = await request<CapabilitiesPayload>(SUBAGENT_CAPABILITIES)
  const report = res?.capabilities
  if (!report || !Array.isArray(report.faces)) {
    throw new Error('主权清单载荷异常：缺少 capabilities.faces')
  }
  return report
}

// ═══════════════════════════════════════════════════════════
//  角色档位兜底（与 agent/subagent/role_templates.ROLE_TIERS 同序同值）
// ═══════════════════════════════════════════════════════════

export const DEFAULT_ROLE_TIERS = [
  { value: 'template', label: '受控模板', red: false },
  { value: 'template+text', label: '模板 + 自由文本（进约束）', red: false },
  { value: 'full-system', label: '自由文本进系统提示词（红档）', red: true },
]

// ═══════════════════════════════════════════════════════════
//  组装台：唯一请求体序列化器
// ═══════════════════════════════════════════════════════════

export interface AssembleForm {
  name: string
  roleTemplate: string
  roleMode: string
  roleText: string
  modelId: string
  temperature: string
  memoryProvider: string
  /** 记忆档位：'' = 不表态（后端默认 none）；当前只提供 none/brokered */
  memoryMode: string
  /** 可装载的主题类（仅在 brokered 下随 memory_scope 发出） */
  topics: string[]
  toolSources: string
  permissions: string[]
  ttlSeconds: string
  /** 模板指定的主线 id（'' = 未指定）。只用于**收窄**委派工具集，不会放大能力。 */
  lineId: string
}

/** 组装台的初始（空白）表单：全部取"最小权限 / 不干预"的默认值 */
export const EMPTY_ASSEMBLE_FORM: AssembleForm = {
  name: '',
  roleTemplate: '',
  roleMode: 'template',
  roleText: '',
  modelId: '',
  temperature: '',
  memoryProvider: 'default',
  memoryMode: '',
  topics: ['general'],
  toolSources: '',
  permissions: ['read'],
  ttlSeconds: '',
  lineId: '',
}

/**
 * 表单 → `POST /api/subagent/create` 请求体（唯一权威；预览与请求共用）。
 *
 * 三条"不发这个键"的纪律（发了就等于替使用者表态）：
 *   · 温度留空 ⇒ 不发 `llm_temperature`（None = 不干预执行器默认，不是 0.0）；
 *   · 自由文本留空 ⇒ 不发 `role_text`（默认档下发非空值后端会 400）；
 *   · TTL 留空 ⇒ 不发 `ttl_seconds`（0 = 永久，是后端默认）。
 */
export function buildCreatePayload(form: AssembleForm): Record<string, unknown> {
  const sources = form.toolSources
    .split(',')
    .map((t) => t.trim())
    .filter(Boolean)
  const memoryMode = form.memoryMode === 'brokered' ? 'brokered' : ''
  const topics = normalizeTopics(form.topics)
  const body: Record<string, unknown> = {
    name: form.name.trim(),
    model_id: form.modelId.trim(),
    memory_provider: form.memoryProvider.trim() || 'default',
    tool_sources: sources,
    permissions: form.permissions.length ? form.permissions : ['read'],
    tags: ['hub', 'assembly-console'],
    role_template: form.roleTemplate.trim(),
    role_mode: form.roleMode,
  }
  const temperature = form.temperature.trim()
  if (temperature) body.llm_temperature = Number(temperature)
  const roleText = form.roleText.trim()
  if (roleText) body.role_text = roleText
  const ttl = form.ttlSeconds.trim()
  if (ttl) body.ttl_seconds = Number(ttl)
  // 记忆档：只有选了才发（不表态 = 后端默认 none）
  if (memoryMode) body.memory_mode = memoryMode
  // 可装载的主题类走**顶层** memory_topics（与记忆档位无关；none 档也能声明）。
  // 【为什么不发 general】只有 general 与"不发"在语义上等价（未声明 ⇒ 只读 general），
  // 发了只会给每个分身写一条冗余声明。
  const onlyDefault = topics.length === 1 && topics[0] === 'general'
  if (!onlyDefault) body.memory_topics = topics
  // 模板指定的主线：只有非空才发（空 = 未点名，后端按旧行为；发了空串等于替用户表态）
  const line = form.lineId.trim()
  if (line) body.line_id = line
  return body
}

// ═══════════════════════════════════════════════════════════
//  编辑已有分身的角色：热更新请求体（POST /api/subagent/<name>/reload）
// ═══════════════════════════════════════════════════════════

/**
 * 角色编辑草稿（弹窗里的即时状态，不是后端配置）。
 *
 * [为什么单独一个类型] 弹窗要区分"人没动正文"与"人要清空正文"——两者在
 * 请求体里是**完全不同**的（不发键 vs 发空串），而在输入框里都表现为"空"。
 */
export interface RoleDraft {
  /** 受控模板 id；空 = 不装角色（system prompt 里没有角色片段，旧行为） */
  template: string
  /** 档位：template / template+text / full-system */
  mode: string
  /** 本次要写入的自由文本（trim 后为空 = 交给人选的"保留 / 清空"决定） */
  text: string
  /** 显式清空该分身现有的自由文本（正文不回显，所以不能靠"留空"猜意图） */
  clearText: boolean
}

/**
 * 草稿 → `POST /api/subagent/<name>/reload` 的角色三字段（**唯一**序列化口径）。
 *
 * 后端规矩（agent/server_routes/routes_subagent.py::api_subagent_reload）：
 * **没传的字段沿用存活容器的现值** —— 这条是防止"改个模板顺手把 role_text 抹了"。
 * 所以本函数的三条分支必须与它对齐：
 *
 *  1. 有输入正文 ⇒ 发 `role_text`（替换）；
 *  2. 没输入正文 ⇒ **默认不发这个键**（保留现有正文）；
 *  3. 但三种情况必须显式发空串，否则永远切不回去：
 *     · 选了「不装角色」（无模板时自由文本没有可依附的受控来源，后端会 400）；
 *     · 档位切回 `template`（默认档配非空正文后端 400）；
 *     · 人勾了「清空现有自由文本」。
 *
 * [为什么不在这里判长度/词表] 那两条是后端的权威校验（400 + error_code），
 * 前端只做提示；在这里再判一次就是第二份口径。
 */
export function buildRoleUpdatePayload(draft: RoleDraft): Record<string, unknown> {
  const template = String(draft.template || '').trim()
  // 没有模板时档位无意义：后端 normalize_tier 会照收，但存一个 full-system 的空角色
  // 只会让人以后误读 —— 归一为默认档。
  const mode = template ? String(draft.mode || 'template') : 'template'
  const text = String(draft.text || '').trim()
  const body: Record<string, unknown> = { role_template: template, role_mode: mode }
  if (text) body.role_text = text
  else if (!template || mode === 'template' || draft.clearText) body.role_text = ''
  return body
}

// ═══════════════════════════════════════════════════════════
//  分身模板（P1，2026-12-10）
// ------------------------------------------------------------------
//  【为什么类型这么窄】模板只收**有消费者的字段**（后端 agent/subagent/templates.py
//  的 FIELD_CONSUMERS 是权威）：身份（角色模板/档位/自由文本）、治理（权限/记忆档）、
//  运行时（模型/TTL），以及 capability.line（2026-12-10 起：SubagentConfig.line_id
//  已接线，消费方是 agent/subagent/assembly.py::narrow_tools_for_line）。
//  【capability.line 只收窄】工具集 = 原本要授的集合 ∩ 该主线装配集 —— 绝不放大：
//  分身侧没有审批闸门（needs_approval 只是标注），"钉一条更宽的线"等于按模板放大执行权。
// ═══════════════════════════════════════════════════════════

export interface SubagentTemplate {
  schema_version?: number
  id: string
  version?: number
  title: string
  description?: string
  builtin?: boolean
  capability?: { line?: string }
  identity?: { role_template?: string; role_mode?: string; role_text?: string }
  governance?: { permissions?: string[]; memory_mode?: string }
  runtime?: { model_id?: string; ttl_seconds?: number }
}

/** 读模板列表（内置只读 + 用户可改）。失败抛出，由页面如实显示 —— 不静默用前端常量兜底。 */
export async function fetchSubagentTemplates(): Promise<SubagentTemplate[]> {
  const res = await request<{ ok?: boolean; templates?: SubagentTemplate[] }>(SUBAGENT_TEMPLATES)
  return Array.isArray(res?.templates) ? res.templates : []
}

/** 模板 → 表单（只映射表单能表达的字段；表达不了的字段不会出现在模板里） */
export function templateToForm(t: SubagentTemplate): Partial<AssembleForm> {
  const perms = t.governance?.permissions?.length ? t.governance.permissions : ['read']
  const ttl = t.runtime?.ttl_seconds
  return {
    lineId: t.capability?.line || '',
    roleTemplate: t.identity?.role_template || '',
    roleMode: t.identity?.role_mode || 'template',
    roleText: t.identity?.role_text || '',
    modelId: t.runtime?.model_id || '',
    permissions: perms,
    ttlSeconds: ttl ? String(ttl) : '',
    memoryMode: t.governance?.memory_mode === 'brokered' ? 'brokered' : '',
  }
}

/**
 * 表单 → 模板请求体（保存用）。
 *
 * 【两条如实】① 默认档不带 role_text（后端默认档给非空值会 400，带空串等于替用户表态）；
 * ② 记忆档只有 brokered 会发出去，其余按 none（与创建请求同一口径）。
 */
export function buildTemplatePayload(
  form: AssembleForm,
  meta: { id: string; title: string; description?: string },
): Record<string, unknown> {
  const ttl = form.ttlSeconds.trim()
  const line = form.lineId.trim()
  const body: Record<string, unknown> = {
    schema_version: 1,
    id: meta.id.trim(),
    version: 1,
    title: meta.title.trim(),
    description: (meta.description || '').trim(),
    identity: {
      role_template: form.roleTemplate.trim(),
      role_mode: form.roleMode,
      role_text: form.roleMode === 'template' ? '' : form.roleText,
    },
    governance: {
      permissions: form.permissions.length ? form.permissions : ['read'],
      memory_mode: form.memoryMode === 'brokered' ? 'brokered' : 'none',
    },
    runtime: { model_id: form.modelId.trim(), ttl_seconds: ttl ? Number(ttl) : 0 },
  }
  // 主线：只有非空才发（与创建请求同一条"未表态不发键"纪律）。capability.line 只收窄工具集。
  if (line) body.capability = { line }
  return body
}

/** 保存模板（同 id = 覆盖；内置模板后端回 409） */
export async function saveSubagentTemplate(payload: Record<string, unknown>): Promise<SubagentTemplate> {
  const res = await request<{ ok?: boolean; template?: SubagentTemplate; issues?: string[]; error?: string }>(
    SUBAGENT_TEMPLATES,
    { method: 'POST', body: payload },
  )
  if (!res || !res.template) {
    const issues = Array.isArray(res?.issues) ? res.issues.join('；') : ''
    throw new Error((res?.error || '模板保存失败') + (issues ? ('：' + issues) : ''))
  }
  return res.template
}

/** 删除用户模板（内置模板后端回 409）。 */
export async function deleteSubagentTemplate(id: string): Promise<void> {
  const res = await request<{ ok?: boolean; error?: string }>(subagentTemplate(id), {
    method: 'DELETE',
  })
  if (res && res.ok === false) throw new Error(res.error || '删除失败')
}
