/**
 * 主线管理 API 客户端（能力平面 / 主线档案 / 装配预览）
 * ------------------------------------------------------------------
 * 契约来源：`agent/server_routes/routes_agent_lines.py`（前缀 `/api/agent-lines`）。
 *
 * 【设计取舍】
 *   - 复用既有 `lib/apiClient.request`（fetch + 自动附带 `Authorization: Bearer`，
 *     见 `lib/apiToken.ts`），**不新建 HTTP 层**；
 *   - 装配口径**只有一个**：预览一律由后端 `assemble()` 计算并原样回传
 *     （`AssemblyResult.to_dict()` 已含保底/打分/被拒理由的 trace），
 *     前端**不自行复算** —— 否则迟早出现第二份口径。
 */

import { request } from './apiClient'
import type { CallabilityInfo } from './callability'

import {
  AGENT_LINES,
  AGENT_LINES_PREVIEW,
  AGENT_LINES_VALIDATE,
  agentLineById as agentLineByIdPath,
} from '@/api/endpoints';

const PREFIX = AGENT_LINES

// ═══════════════════════════════════════════════════════════
//  类型（与后端 LineProfile.to_dict / AssemblyResult.to_dict 对齐）
// ═══════════════════════════════════════════════════════════

export type PlaneKey = 'resident' | 'perceive' | 'act' | 'govern'
export type EffectKey = 'read' | 'write' | 'execute' | 'extend'
export type RiskKey = 'low' | 'medium' | 'high' | 'critical'

/** 一条主线档案（= `data/agent_lines/<id>.yaml`） */
export interface LineProfile {
  id: string
  name: string
  description: string
  enabled: boolean
  /** 平面权重：0 = 该平面不参与；越大越优先且召回越多 */
  plane_weights: Record<string, number>
  /** 每个平面的保底召回数（解决「高优先级平面吃光名额」的饥饿问题） */
  plane_floors: Record<string, number>
  /** 主线核心工具：权重加成（可跨平面） */
  boost: string[]
  /** 明确排除的工具 */
  mute: string[]
  /** 关注的标签：命中者获得小幅加成 */
  tags: string[]
  /** 单轮最多暴露给模型的工具数 */
  max_tools: number
  /**
   * 本主线默认的**上下文窗口**（token；0 或未声明 = 用全局默认）。
   * 优先级：面板/接口的运行时覆盖 > 本字段 > 内置默认（见 agent/lines/context_window.py）。
   */
  context_window_tokens?: number
  /** 效果上限（偏序 read < write < execute < extend） */
  effect_allow: string[]
  /** 需要人工确认的效果等级 */
  requires_approval: string[]
  /** 是否允许本主线调用 govern 平面（改变自身能力集） */
  allow_govern: boolean
  skills: string[]
  prompt_note: string
  /**
   * 可装载的主题类（agent/topics.py 的闭集）。
   * 读侧按它过滤三库检索；**未声明 ⇒ 只读 general**（不是全读）。
   */
  topics: string[]
}

/** 工具目录条目（来自 data/tool_definitions/*.yaml，唯一权威） */
export interface ToolCatalogEntry {
  name: string
  category: string
  plane: PlaneKey
  effect: EffectKey
  risk: RiskKey
  tags: string[]
  needs_approval: boolean
  /** 内部工具：保留注册，但不进模型可见集 */
  internal: boolean
  description?: string
  /** 该工具「可被 LLM 调用」的统一标注；清单不可用时为 `{}`（见 lib/callability.ts） */
  callability?: CallabilityInfo
}

export interface LineListResponse {
  ok: boolean
  /** null = 不装线（全量工具） */
  active: string | null
  lines: LineProfile[]
  /** 读取失败的档案文件（如实回报，不静默吞掉） */
  broken: string[]
  defaults?: Partial<LineProfile>
  note?: string
}

export interface PlanesResponse {
  ok: boolean
  planes: { key: PlaneKey; label: string; hint: string; count: number }[]
  plane_counts: Record<string, number>
  effects: { key: EffectKey; label: string; rank: number }[]
  effect_order: EffectKey[]
  effect_note: string
  risks: { key: RiskKey; label: string; rank: number }[]
  tools: ToolCatalogEntry[]
  tool_count: number
  /** 运行时存在但没有 plane/effect 声明 ⇒ 装配时 fail-closed 拒绝（应为空） */
  tools_without_declaration: string[]
  /** 候选工具名来源：registry=运行时注册表；declarations=退回已声明集合 */
  tool_source: 'registry' | 'declarations'
  /** 三档标识的计数（形如 `{"⚠️ 条件可调用": 10, "✅ 可调用": 80}`；无标注时缺省/空表） */
  callability_marks?: Record<string, number>
  /** 三档标识的说明文案（图例直接用；取不到时前端有本地兜底） */
  callability_note?: string
  defaults?: Partial<LineProfile>
}

/** 本线的技能包判定（后端 `agent/lines/skillpack.py::SkillPack`；前端只呈现不重算） */
export interface SkillPackInfo {
  /** 生效主线 id；null = 未装线 */
  line_id: string | null
  /** 'unrestricted' | 'whitelist' */
  mode: string
  /** true = 本线对技能注入不设边界（未装线 / skills 为空） */
  unrestricted: boolean
  /** YAML 里声明的技能 id（去重保序） */
  requested: string[]
  /** 本线允许注入的技能 id（白名单模式下 = requested ∩ 运行时目录） */
  allowed: string[]
  /** 声明了但运行时目录里不存在的 id（如实回报，不静默吞掉） */
  unknown: string[]
  /** 判定来源（机器可读） */
  source: string
  /** 判定来源的人读文案（中文，单一来源在后端） */
  source_label: string
}

/** 一次装配的结果（含可解释 trace） */
export interface AssemblyPreview {
  line_id: string
  tools: string[]
  count: number
  by_plane: Record<string, string[]>
  denied_by_effect: string[]
  denied_unknown: string[]
  muted: string[]
  truncated: string[]
  reasons: Record<string, string>
  needs_approval: string[]
  max_tools: number
  over_budget: boolean
  tools_meta?: Record<string, ToolCatalogEntry>
  /** `tools_meta` 里 `callability` 的出处（派生清单路径，与 `/planes` 同源） */
  callability_source?: string
}

export interface PreviewResponse {
  ok: boolean
  line_id: string
  line: LineProfile
  preview: AssemblyPreview
  /** 技能包判定；旧后端不返回该字段（⇒ 面板不渲染技能区块） */
  skills?: SkillPackInfo
  issues: string[]
  /** 后端自动规范化说明（如 allow_govern 自动放行 extend） */
  notes: string[]
  tool_source: string
  saved: boolean
  /** 第 4 面（分身面）；旧后端不返回该字段（⇒ 面板不渲染该区块，见 readSubagentAssembly） */
  subagent_assembly?: SubagentAssemblyInfo
}

export interface ValidateResponse {
  ok: boolean
  valid: boolean
  issues: string[]
  line: LineProfile
  /** 技能包判定（与 /preview 同源同算） */
  skills?: SkillPackInfo
  notes: string[]
  saved: boolean
}

export interface LineDetailResponse {
  ok: boolean
  line: LineProfile
  preview: AssemblyPreview
  issues: string[]
  tool_source: string
  /** 技能包判定（详情端点同样回传，与 /preview 同源同算；旧后端缺省） */
  skills?: SkillPackInfo
  /**
   * 会注入系统提示词的片段（详情端点同样回传，与 /preview 同源；旧后端缺省）。
   * 形状由调用方按需规范化（权威形状见 routes_agent_lines.py::_prompt_fragments_payload）。
   */
  prompt_fragments?: unknown
  /** 片段为空时后端给的人读原因 */
  prompt_fragments_note?: string
  /** 第 4 面（分身面）；旧后端不返回该字段 */
  subagent_assembly?: SubagentAssemblyInfo
}

// ═══════════════════════════════════════════════════════════
//  第 4 面 · 分身面（派一个分身时它到底拿到什么）
// ═══════════════════════════════════════════════════════════

/**
 * 分身的只读装配单（后端 `agent/subagent/assembly.py::SubagentAssembly.to_dict()`
 * + 四个投影字段 `available` / `reason` / `semantics` / `semantics_note`）。
 *
 * 【为什么前端必须用后端这份】装配算法与子代理权限矩阵（§7.0 / §5.7 机制 3）的唯一
 * 权威在后端，且**与派发路径共用同一个入口**（`agent/tools/fan_out_tools.py` 把
 * `resolve_subagent_assembly(...)` 塞进委派契约）。前端自己拼一遍就是第二份
 * "分身能拿到什么"的口径 —— 与本页技能面 / 提示词片段同一条纪律。
 *
 * 【锚定已保存档案】装配单按 line_id 从 registry 取档案（派发时就是这个状态）：
 * 草案里尚未保存的**新** id 会如实显示"装不上"，那不是渲染失败，那正是派发的结果。
 */
export interface SubagentAssemblyInfo {
  /** 装配单是否成立；false = 点名的线不存在 / 已停用 / 损坏 ⇒ 派发时该任务会失败 */
  available: boolean
  /** 'line' | 'default-readonly' | 'unavailable'（直接取装配单自己的 mode，不重判） */
  mode: string
  /**
   * 'named-resolved'（沿主线装配）
   * | 'unnamed-default-readonly'（未点名 ⇒ 只读默认集，**不是降级**）
   * | 'named-but-unavailable'（点名了却装不上 ⇒ fail-closed）
   * | 'degraded'（投影层故障降级，只影响本块）
   */
  semantics: string
  /** 该档的人读语义说明（后端原文，前端只上屏、不重述判断） */
  semantics_note: string
  /** 生效主线 id；空串 = 未点名 */
  line_id: string
  /** 授权给分身的工具名（已去 govern 平面、已去 §5.7 机制 3 硬禁） */
  tools: string[]
  /** 其中需要人工确认的工具名 */
  needs_approval: string[]
  /** 装配单的人读说明：被剔的 govern / 硬禁项与原因都在这段原文里 */
  note: string
  /** 分身侧技能面（授权面，不是正文） */
  skills: string[]
  skills_mode: string
  /** 分身侧技能面的人读说明（含"私人记忆类被收紧"等事实） */
  skills_note: string
  prompt_note: string
  prompt_source: string
  /** available=false 时的原因（后端原文） */
  reason: string
  /**
   * 模板钉这条线后"派一个分身**实际**能拿到什么"（= 装配集 ∩ 只读默认集，A2 只减不增）。
   * 由后端按派发路径同一份实现投影；zero=true 表示零交集（派出去没有任何工具可用）。
   */
  delegate_grant?: {
    requested?: string[]
    tools?: string[]
    dropped?: string[]
    note?: string
    zero?: boolean
  }
}

function _strList(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((x): x is string => typeof x === 'string') : []
}

/**
 * 读后端给的分身面（**只做形状规范化，不做任何判定**）。
 *
 * `present=false` 表示后端根本没返回该字段（旧后端 / 未部署）⇒ 面板整块不渲染，
 * 行为与接上它之前一致；异形载荷（不是对象、缺 `available` 布尔标志）同样按"没给"
 * 处理 —— **宁可不说，也不说错**（这一块讲的是分身拿到多少权限，猜错比不显示更糟）。
 */
export function readSubagentAssembly(resp: unknown): {
  present: boolean
  assembly: SubagentAssemblyInfo | null
} {
  const src = (resp ?? {}) as { subagent_assembly?: unknown }
  const raw = src.subagent_assembly
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
    return { present: false, assembly: null }
  }
  const o = raw as Record<string, unknown>
  if (typeof o.available !== 'boolean') return { present: false, assembly: null }
  const str = (v: unknown) => (typeof v === 'string' ? v : '')
  return {
    present: true,
    assembly: {
      available: o.available,
      mode: str(o.mode),
      semantics: str(o.semantics),
      semantics_note: str(o.semantics_note),
      line_id: str(o.line_id),
      tools: _strList(o.tools),
      needs_approval: _strList(o.needs_approval),
      note: str(o.note),
      skills: _strList(o.skills),
      skills_mode: str(o.skills_mode),
      skills_note: str(o.skills_note),
      prompt_note: str(o.prompt_note),
      prompt_source: str(o.prompt_source),
      reason: str(o.reason),
      // 委派授予面（模板钉线后分身实际能拿到什么）：旧后端没有 ⇒ undefined ⇒ 整块不渲染
      delegate_grant: (() => {
        const g = o.delegate_grant
        if (!g || typeof g !== 'object' || Array.isArray(g)) return undefined
        const gg = g as Record<string, unknown>
        return {
          requested: _strList(gg.requested),
          tools: _strList(gg.tools),
          dropped: _strList(gg.dropped),
          note: str(gg.note),
          zero: gg.zero === true,
        }
      })(),
    },
  }
}

// ═══════════════════════════════════════════════════════════
//  读
// ═══════════════════════════════════════════════════════════

/** 全部主线档案 + 当前激活指针 */
export function fetchLines(): Promise<LineListResponse> {
  return request<LineListResponse>(PREFIX)
}

/** 四平面/效果/风险分类法 + 全量工具目录（供选择器构建） */
export function fetchPlanes(): Promise<PlanesResponse> {
  return request<PlanesResponse>(`${PREFIX}/planes`)
}

/** 单条档案 + 现场装配预览 */
export function fetchLine(lineId: string): Promise<LineDetailResponse> {
  return request<LineDetailResponse>(agentLineByIdPath(lineId))
}

// ═══════════════════════════════════════════════════════════
//  预览 / 校验（零副作用：不落盘、不改激活指针）
// ═══════════════════════════════════════════════════════════

/** 按**未保存**的档案算装配结果（"改权重即时看效果"的动力来源） */
export function previewLine(
  profile: Partial<LineProfile>,
  signal?: AbortSignal,
): Promise<PreviewResponse> {
  return request<PreviewResponse>(AGENT_LINES_PREVIEW, {
    method: 'POST',
    body: profile,
    signal,
  })
}

/** 只校验档案并返回问题列表（不保存） */
export function validateLine(profile: Partial<LineProfile>): Promise<ValidateResponse> {
  return request<ValidateResponse>(AGENT_LINES_VALIDATE, { method: 'POST', body: profile })
}

// ═══════════════════════════════════════════════════════════
//  写（后端 require_token；删除另需 confirm）
// ═══════════════════════════════════════════════════════════

/** 新建档案（id 已存在时后端返回 409，绝不静默覆盖） */
export function createLine(
  profile: Partial<LineProfile>,
): Promise<{ ok: boolean; line: LineProfile; created: string }> {
  return request(`${PREFIX}`, { method: 'POST', body: profile })
}

/** 保存 / 覆盖档案（路径即身份；body.id 与路径冲突时后端 400） */
export function saveLine(
  lineId: string,
  profile: Partial<LineProfile>,
): Promise<{ ok: boolean; line: LineProfile; created: boolean; note: string }> {
  return request(agentLineByIdPath(lineId), {
    method: 'PUT',
    body: profile,
  })
}

/** 删除档案（破坏性：后端要求 `confirm: true`，此处固定带上） */
export function deleteLine(
  lineId: string,
): Promise<{ ok: boolean; deleted: string; active: string | null; note: string }> {
  return request(agentLineByIdPath(lineId), {
    method: 'DELETE',
    body: { confirm: true },
  })
}

/** 设置当前激活主线；`null` = 不装线（全量工具） */
export function setActiveLine(
  lineId: string | null,
): Promise<{ ok: boolean; active: string | null; note: string }> {
  return request(`${PREFIX}/active`, { method: 'POST', body: { line_id: lineId } })
}
