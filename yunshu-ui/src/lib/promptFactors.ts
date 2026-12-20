/**
 * 提示词影响因素 · 数据模型 / 默认因素 / 试跑提示词构建
 * ------------------------------------------------
 * 2026-12-17 全面重构（Owner 拍板）：
 *  - 只保留真正作用于「本页一次试跑」的因素：提示词内容、模型请求参数、6 维人格风格。
 *  - 人格 6 维不再冒充线上生效：它们只被渲染进试跑提示词（见 personalityStyleText），
 *    不和已经删除的 persona 节挂钩。旧 /api/personality 存档同步仍在页面层保留。
 *  - 原 clarity / context_completeness / task_clarity / word_precision / sentence_complexity
 *    / history_len / relevance / creativity / accuracy 全部移除：它们只改自评分显示或不进请求。
 *  - 自定义因素现在会被 buildPrompt 真正追加为「自定义补充」段（旧版本只是存着和导出）。
 *
 * 设计约束（不易）：
 *  - 默认因素 id 是 localStorage 的持久化锚点，保留不变。
 *  - 所有纯数据，无 React 依赖，便于单测与导出。
 */
import type { FactorCategory, PromptFactorDef, FactorValue } from './promptFactorTypes';
import { postEnvelope } from '@/api/envelope';
import { PROMPT_LAB_LLM_PREVIEW } from '@/api/endpoints';

export type { FactorCategory, PromptFactorDef, FactorValue };

/** 三类因素：每一类都在界面上明确写出作用范围 */
export const CATEGORIES: { id: FactorCategory; label: string; short: string; desc: string; color: string }[] = [
  {
    id: 'prompt',
    label: '提示词内容',
    short: '提示词',
    desc: '以下文字会进入本次试跑的 user 消息；不会改线上对话的身份提示词。',
    color: '#22d3ee',
  },
  {
    id: 'model',
    label: '模型参数',
    short: '模型',
    desc: '以下参数会随本次试跑请求发送；不改线上会话的模型、推理等级与上下文策略。',
    color: '#34d399',
  },
  {
    id: 'personality',
    label: '人格风格（仅试跑）',
    short: '人格',
    desc: '6 维会渲染为试跑提示词里的「表达风格」段；不进入线上身份提示词。数值也同步写入旧 /api/personality 存档（目前无线上消费者）。',
    color: '#e879f9',
  },
];

/** 开启「背景信息注入」时进入试跑提示词的固定背景段 */
export const BACKGROUND_INJECTION_TEXT = '请基于本项目的技术背景回答，聚焦可落地的建议。';

/**
 * 人格 6 维 —— 沿用后端 dimensions 的 key/label/left/right 与默认值（持久化 id 为 personality.<key>）。
 * 现在它们的唯一生效路径：buildPrompt → 「表达风格」段 → 本次试跑 user 消息。
 */
export const PERSONALITY_DIMENSIONS: {
  key: string;
  label: string;
  left: string;
  right: string;
  defaultValue: number;
  desc: string;
}[] = [
  { key: 'tone', label: '语气', left: '正式', right: '随意', defaultValue: 0.6, desc: '措辞的正式程度。左端正式克制，右端轻松口语。' },
  { key: 'emotion', label: '情感', left: '克制', right: '丰富', defaultValue: 0.7, desc: '情绪表达的多寡。左端只讲事实，右端会表达感受。' },
  { key: 'conciseness', label: '简练', left: '详细', right: '简洁', defaultValue: 0.4, desc: '回答的详略。左端展开说明，右端先给结论。' },
  { key: 'initiative', label: '主动', left: '被动', right: '主动', defaultValue: 0.5, desc: '是否主动补充或推进。左端问什么答什么，右端会接着给下一步。' },
  { key: 'humor', label: '幽默', left: '严肃', right: '幽默', defaultValue: 0.3, desc: '幽默的密度。左端一本正经，右端可以玩梗。' },
  { key: 'empathy', label: '同理心', left: '理性', right: '感性', defaultValue: 0.8, desc: '回应的落脚点。左端先分析，右端先接住情绪。' },
];

/** 人格维度的因素 id（持久化锚点，勿改） */
export const PERSONALITY_FACTOR_IDS: string[] = PERSONALITY_DIMENSIONS.map((d) => 'personality.' + d.key);

/** 人格 6 维的因素定义（category='personality'） */
const PERSONALITY_FACTORS: PromptFactorDef[] = PERSONALITY_DIMENSIONS.map((d) => ({
  id: 'personality.' + d.key,
  category: 'personality',
  name: d.label,
  desc: d.desc + ' 只影响试跑提示词的表达风格段。',
  control: 'slider',
  min: 0,
  max: 1,
  step: 0.01,
  unit: '',
  leftLabel: d.left,
  rightLabel: d.right,
  defaultValue: d.defaultValue,
}));

/** 术语密度的三档会各自生成一句写进试跑提示词的表达要求（不再是摆设下拉） */
const TERMINOLOGY_INSTRUCTIONS: Record<string, string> = {
  none: '避免专业术语；必须使用时给出通俗解释。',
  moderate: '可以使用领域术语，首次出现时用一句话解释。',
  heavy: '使用准确的领域术语，保持专业表达。',
};

/**
 * 默认因素（唯一 id，值为持久化锚点，勿随意修改 id）。
 * 2026-12-17：只保留在试跑里有实际路由的 13 项（4 个提示词内容 + 3 个模型参数 + 6 个人格）。
 */
export const DEFAULT_FACTORS: PromptFactorDef[] = [
  // ── 1. 提示词内容（强制要求：每一项都必须改变 buildPrompt 的输出） ──
  {
    id: 'role_setting', category: 'prompt', name: '角色设定', control: 'text',
    desc: '会写进试跑 user 消息的「角色」段；不是线上身份提示词。',
    placeholder: '例如：你是一位资深技术顾问', defaultValue: '你是一位资深技术顾问',
  },
  {
    id: 'task_instruction', category: 'prompt', name: '任务指令', control: 'text',
    desc: '会写进试跑 user 消息的「任务」段。说清这次要让模型做什么；试跑不带线上会话历史。',
    placeholder: '例如：请用三步说明如何排查接口超时',
    defaultValue: '请完成用户提出的任务，并给出可执行的结论。',
  },
  {
    id: 'background_inject', category: 'prompt', name: '背景信息注入', control: 'toggle',
    desc: '开启时会把固定背景段写进试跑提示词：' + BACKGROUND_INJECTION_TEXT,
    defaultValue: true,
  },
  {
    id: 'terminology', category: 'prompt', name: '专业术语使用', control: 'select',
    desc: '所选档位会生成一句表达要求写进试跑提示词：通俗 / 适度 / 专业。',
    options: [
      { value: 'none', label: '不使用（通俗）' },
      { value: 'moderate', label: '适度（混合）' },
      { value: 'heavy', label: '大量（专业）' },
    ],
    defaultValue: 'moderate',
  },
  // ── 2. 模型参数（实际请求参数；后端代理与自定义直连都透传） ──
  {
    id: 'temperature', category: 'model', name: '温度系数', control: 'slider',
    desc: '本次试跑的 temperature 请求参数。越低越确定，越高越发散。',
    min: 0, max: 2, step: 0.1, unit: '', defaultValue: 0.7,
  },
  {
    id: 'top_p', category: 'model', name: 'Top-P', control: 'slider',
    desc: '本次试跑的 top_p 请求参数。核采样越接近 1 候选范围越大。',
    min: 0, max: 1, step: 0.05, unit: '', defaultValue: 0.9,
  },
  {
    id: 'max_tokens', category: 'model', name: '最大输出长度', control: 'slider',
    desc: '本次试跑的 max_tokens 请求参数；过小会截断（推理模型还需给思考 token 留量）。',
    min: 512, max: 8192, step: 256, unit: 'tok', defaultValue: 2048,
  },
  // ── 3. 人格风格（只渲染进试跑提示词） ──
  ...PERSONALITY_FACTORS,
];

/** 默认 id → 默认值映射（重置用） */
export const DEFAULT_VALUES: Record<string, FactorValue> = Object.fromEntries(
  DEFAULT_FACTORS.map((f) => [f.id, f.defaultValue]),
);

/** 0–1 夹紧：后端只接受 0–1，越界只可能来自脏 LocalStorage */
const clamp01 = (n: number): number => Math.min(1, Math.max(0, n));

/**
 * 从因素值取出人格 6 维参数（{tone, emotion, conciseness, initiative, humor, empathy}）。
 * 页面仍用它们读写旧 /api/personality 存档；试跑则由 personalityStyleText 渲染成文本。
 */
export function personalityParamsOf(values: Record<string, FactorValue>): Record<string, number> {
  const out: Record<string, number> = {};
  for (const d of PERSONALITY_DIMENSIONS) out[d.key] = clamp01(numOf(values, 'personality.' + d.key));
  return out;
}

/**
 * 只挑出真正变了的键。
 * 后端 update_params() 是合并语义；只发变动项，避免在其它页面改过后被旧值覆盖。
 */
export function personalityParamsDiff(
  prev: Record<string, number>,
  next: Record<string, number>,
): Record<string, number> {
  const diff: Record<string, number> = {};
  for (const d of PERSONALITY_DIMENSIONS) {
    if (prev[d.key] !== next[d.key]) diff[d.key] = next[d.key];
  }
  return diff;
}

/** 取值辅助：从 values 取 id 的数值，非法时回退默认 */
export function numOf(values: Record<string, FactorValue>, id: string): number {
  const v = values[id] ?? DEFAULT_VALUES[id];
  return typeof v === 'number' ? v : Number(DEFAULT_VALUES[id] ?? 0);
}

/** 取值辅助：字符串 */
export function strOf(values: Record<string, FactorValue>, id: string): string {
  const v = values[id] ?? DEFAULT_VALUES[id];
  return typeof v === 'string' ? v : String(DEFAULT_VALUES[id] ?? '');
}

/** 取值辅助：布尔 */
export function boolOf(values: Record<string, FactorValue>, id: string): boolean {
  const v = values[id] ?? DEFAULT_VALUES[id];
  return typeof v === 'boolean' ? v : Boolean(DEFAULT_VALUES[id]);
}

/** 把一个因素的当前值转成显示文本（界面导出与试跑提示词共用的唯一口径） */
export function displayFactorValue(def: PromptFactorDef, value: FactorValue): string {
  if (def.control === 'toggle') return value === true ? '开启' : '关闭';
  if (def.control === 'select') return def.options?.find((o) => o.value === value)?.label ?? String(value);
  if (typeof value === 'number' && def.unit) return value + def.unit;
  return String(value);
}

/**
 * 人格 6 维 → 写进试跑 user 消息的「表达风格」段。
 * 每个值都带精确两位小数与两端语义：任何一维数值改变，都会改变这段文本（因此在试跑里可观测）。
 */
export function personalityStyleText(values: Record<string, FactorValue>): string {
  return PERSONALITY_DIMENSIONS.map((d) => {
    const v = clamp01(numOf(values, 'personality.' + d.key));
    return '- ' + d.label + '（0 = ' + d.left + '，1 = ' + d.right + '）：' + v.toFixed(2);
  }).join('\n');
}

/** 单个自定义因素在「自定义补充」段里的那一行（buildPrompt 与预览高亮共用） */
function customFactorLine(def: PromptFactorDef, value: FactorValue): string {
  const shown = displayFactorValue(def, value).replace(/\s*\n+\s*/g, ' ');
  return '- ' + def.name + '：' + shown;
}

/** 试跑提示词的分段（固定顺序；buildPrompt 与因素高亮共用，避免两处口径漂移） */
function promptSectionSpecs(
  values: Record<string, FactorValue>,
  customFactors: PromptFactorDef[],
): { key: string; text: string }[] {
  const specs: { key: string; text: string }[] = [];
  const role = strOf(values, 'role_setting').trim();
  if (role) specs.push({ key: 'role_setting', text: '## 角色\n' + role });

  if (boolOf(values, 'background_inject')) {
    specs.push({ key: 'background_inject', text: '## 背景\n' + BACKGROUND_INJECTION_TEXT });
  }

  const task = strOf(values, 'task_instruction').trim();
  if (task) specs.push({ key: 'task_instruction', text: '## 任务\n' + task });

  const terminology = TERMINOLOGY_INSTRUCTIONS[strOf(values, 'terminology')];
  if (terminology) specs.push({ key: 'terminology', text: '## 术语要求\n- ' + terminology });

  specs.push({ key: 'personality', text: '## 表达风格\n' + personalityStyleText(values) });

  if (customFactors.length > 0) {
    specs.push({
      key: 'custom',
      text: '## 自定义补充\n' + customFactors.map((def) =>
        customFactorLine(def, values[def.id] ?? def.defaultValue)).join('\n'),
    });
  }
  return specs;
}

/**
 * 由当前因素值构建一份可复制/试跑用的 user 消息文本。
 * customFactors 必须传入：自定义因素会以「名称：值」追加，真正参与本次试跑。
 */
export function buildPrompt(
  values: Record<string, FactorValue>,
  customFactors: PromptFactorDef[] = [],
): string {
  return ['# 试跑提示词（仅本页使用）',
    ...promptSectionSpecs(values, customFactors).map((s) => s.text)].join('\n\n');
}

/** 本次试跑请求参数摘要（右侧预览「本次请求参数」与模型参数因素高亮共用） */
export function requestSummaryOf(values: Record<string, FactorValue>): string {
  return `temperature=${numOf(values, 'temperature').toFixed(1)} · top_p=${numOf(values, 'top_p').toFixed(2)} · max_tokens=${numOf(values, 'max_tokens')}`;
}

/**
 * 左侧某个因素在右侧预览里对应的原文片段（悬停/聚焦高亮用）。
 *
 *  · 提示词内容类因素 → 试跑提示词里该段的完整原文（含 `##` 标题）；
 *  · 人格 6 维 → 「表达风格」里属于该维的那一行；
 *  · 自定义因素 → 「自定义补充」里属于它的那一行；
 *  · 模型参数 → 「本次请求参数」里的那一项（不在提示词文本中）；
 *  · 该因素当前没有产出（如角色设为空、背景关闭）→ 空串（不高亮）。
 */
export function factorHighlightText(
  factorId: string,
  values: Record<string, FactorValue>,
  customFactors: PromptFactorDef[] = [],
): string {
  const id = String(factorId || '');
  if (!id) return '';

  const section = promptSectionSpecs(values, customFactors).find((s) => s.key === id);
  if (section) return section.text;

  const dim = PERSONALITY_DIMENSIONS.find((d) => 'personality.' + d.key === id);
  if (dim) {
    return personalityStyleText(values).split('\n').find((line) => line.startsWith('- ' + dim.label + '（')) ?? '';
  }

  const custom = customFactors.find((f) => f.id === id);
  if (custom) return customFactorLine(custom, values[custom.id] ?? custom.defaultValue);

  return requestSummaryOf(values).split(' · ').find((part) => part.startsWith(id + '=')) ?? '';
}

/** Token 估算（近似，非精确）：CJK 约 0.7 token/字，其余按 4 字符/token。 */
export function estimateTokens(text: string): number {
  const cjk = (text.match(/[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]/g) ?? []).length;
  const other = text.length - cjk;
  return Math.max(1, Math.ceil(cjk * 0.7 + other / 4));
}

/**
 * Token 估算报告：只覆盖「身份提示词模板原样文本 + 试跑 user 提示词」。
 * 不含 tools、运行时注入、推理 token 或 cache 命中；不是 provider usage。
 */
export function usageReport(
  systemText: string,
  userText: string,
  contextWindow: number,
): {
  systemTotal: number;
  userTokens: number;
  total: number;
  windowSize: number;
  usedPct: number;
} {
  const systemTotal = estimateTokens(systemText);
  const userTokens = estimateTokens(userText);
  const total = systemTotal + userTokens;
  const usedPct = Math.min(100, Math.round((total / Math.max(1, contextWindow)) * 100));
  return { systemTotal, userTokens, total, windowSize: contextWindow, usedPct };
}

/** 分类 → 该分类下全部因素（默认 + 自定义） */
export function factorsOfCategory(defs: PromptFactorDef[], category: FactorCategory): PromptFactorDef[] {
  return defs.filter((f) => f.category === category);
}

/** 全部因素（默认 + 自定义） */
export function allFactors(customFactors: PromptFactorDef[]): PromptFactorDef[] {
  return [...DEFAULT_FACTORS, ...customFactors];
}

/** 因素 → 行文本（导出 CSV 用） */
export function factorRow(def: PromptFactorDef, value: FactorValue): Record<string, string> {
  return {
    分类: CATEGORIES.find((c) => c.id === def.category)?.label ?? def.category,
    因素: def.name,
    当前值: displayFactorValue(def, value),
    默认值: displayFactorValue(def, def.defaultValue),
    类型: def.custom ? '自定义' : '内置',
    说明: def.desc,
  };
}

/**
 * 导出为 JSON 字符串（不包含 apiKey）。
 * systemText = 后端「身份提示词」模板的当前预览文本（占位符未代入）。
 */
export function exportJson(
  values: Record<string, FactorValue>,
  customFactors: PromptFactorDef[],
  systemText: string,
  contextWindow: number,
): string {
  const defs = allFactors(customFactors);
  const report = usageReport(systemText, buildPrompt(values, customFactors), contextWindow);
  return JSON.stringify(
    {
      app: '云枢 · 提示词影响因素',
      version: 4,
      scope: '仅本页试跑；不改变线上对话的身份提示词、模型、推理等级或工具',
      exportedAt: new Date().toISOString(),
      prompt: buildPrompt(values, customFactors),
      systemPrompt: systemText,
      tokenEstimate: {
        systemTokens: report.systemTotal,
        userPromptTokens: report.userTokens,
        totalTokens: report.total,
        contextWindow: report.windowSize,
        usedPct: report.usedPct,
        note: '启发式字符估算，仅覆盖两段明文；不含 tools / 运行时注入 / 推理 token，不是 provider usage',
      },
      factors: defs.map((d) => ({
        id: d.id,
        category: d.category,
        name: d.name,
        control: d.control,
        value: values[d.id] ?? d.defaultValue,
        scope: d.category === 'model' ? '试跑请求参数' : d.category === 'personality' ? '试跑提示词·表达风格' : '试跑提示词',
      })),
    },
    null,
    2,
  );
}

/** 导出为 CSV 字符串（当前没有导入功能，导出仅用于留档/比对） */
export function exportCsv(values: Record<string, FactorValue>, customFactors: PromptFactorDef[]): string {
  const defs = allFactors(customFactors);
  const header = ['分类', '因素', '当前值', '默认值', '类型', '说明'];
  const rows = defs.map((d) => factorRow(d, values[d.id] ?? d.defaultValue));
  const escape = (s: string) => '"' + s.replace(/"/g, '""') + '"';
  return [header.map(escape).join(','), ...rows.map((r) => header.map((h) => escape(r[h] ?? '')).join(','))].join('\n');
}

/** 试跑返回值：成功时带上后端实际返回的模型名（用于展示本次真实走到了哪里） */
export type LlmPreviewResult =
  | { ok: true; text: string; model?: string; provider?: string }
  | { ok: false; error: string };

/**
 * 走**云枢后端代理**的真实试跑（默认路径）。
 * 注意：不传 model —— 用 .env 当前配置的模型；以前前端把默认 gpt-4o-mini 硬塞给后端导致 502。
 * temperature / topP / maxTokens 现在都会被后端实际传入 LLMService.chat。
 */
export async function requestBackendLlmPreview(opts: {
  systemPrompt: string;
  prompt: string;
  maxTokens: number;
  temperature: number;
  topP: number;
}): Promise<LlmPreviewResult> {
  try {
    const body = await postEnvelope<{ text?: string; model?: string; provider?: string }>(PROMPT_LAB_LLM_PREVIEW, {
      systemPrompt: opts.systemPrompt,
      prompt: opts.prompt,
      temperature: opts.temperature,
      topP: opts.topP,
      maxTokens: opts.maxTokens,
    });
    return {
      ok: true,
      text: String(body?.text ?? ''),
      model: typeof body?.model === 'string' ? body.model : '',
      provider: typeof body?.provider === 'string' ? body.provider : '',
    };
  } catch (err) {
    return { ok: false, error: err instanceof Error ? err.message : String(err) };
  }
}

/**
 * 自定义 Endpoint 直连（高级）：兼容 OpenAI 风格 chat/completions。
 * 仅在用户显式取消「使用云枢默认 LLM」时使用；直连受浏览器 CORS 约束。
 */
export async function requestLlmPreview(opts: {
  endpoint: string;
  apiKey: string;
  model: string;
  systemPrompt: string;
  prompt: string;
  temperature: number;
  topP: number;
  maxTokens: number;
}): Promise<LlmPreviewResult> {
  try {
    const res = await fetch(opts.endpoint, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(opts.apiKey ? { Authorization: 'Bearer ' + opts.apiKey } : {}),
      },
      body: JSON.stringify({
        model: opts.model,
        messages: [
          { role: 'system', content: opts.systemPrompt },
          { role: 'user', content: opts.prompt },
        ],
        temperature: opts.temperature,
        top_p: opts.topP,
        max_tokens: opts.maxTokens,
      }),
    });
    if (!res.ok) return { ok: false, error: 'HTTP ' + res.status + '：' + (await res.text()).slice(0, 300) };
    const data = await res.json();
    const text = data?.choices?.[0]?.message?.content ?? data?.output?.text ?? JSON.stringify(data);
    return { ok: true, text: String(text), model: String(data?.model ?? opts.model ?? '') };
  } catch (err) {
    return { ok: false, error: err instanceof Error ? err.message : String(err) };
  }
}
