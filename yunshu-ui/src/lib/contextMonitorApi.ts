/**
 * 上下文监视器 API 客户端
 *
 * 对接后端 app_server.py 的 /api/context/* 端点：
 * - GET  /api/context/status   → 上下文 token 用量、压缩次数、最近消息
 * - POST /api/context/config   → 保存 token_limit / send_limit / recv_limit
 * - POST /api/context/compress → 手动压缩，返回释放的 token 数
 *
 * 不变量【不易】：字段名与后端 api_context_status 返回值严格对齐
 */
import { request } from './apiClient';

import { CONTEXT_STATUS, CONTEXT_CONFIG, CONTEXT_COMPRESS } from '@/api/endpoints';
// 【P1-front 第七批】GET /api/context/status 已带 X-Envelope: v2；
// 【P1-front 第九批】POST /api/context/config 与 /api/context/compress 也已迁移。
// 本模块走的是 lib/apiClient.request()（它**不拆信封**、返回原始体），
// 故三个方法都用 unwrapEnvelopeBody 显式拆 —— 否则那些字段会**静默读到 undefined**
// （`percentage`/`status_level` 变成 undefined，面板不报错只是显示空）。
// 纪律与页面层同源：**只认信封**，不是信封体就抛错，不做「兼容两态」的宽解析。
import { unwrapEnvelopeBody } from '@/api/envelope';

export type ContextStatusLevel = 'ok' | 'info' | 'warning' | 'critical';

export interface RecentMessage {
  role: string;
  tokens: number;
  content_preview: string;
}

export interface ContextStatus {
  /** 分子 = 本会话最近 percentage_window_messages 条正文（与压缩触发同源） */
  current_tokens: number;
  /** 会话「收+发」累计（仅供参考） */
  session_total_tokens?: number;
  percentage_semantics?: string;
  percentage_note?: string;
  percentage_window_messages?: number;
  token_limit: number;
  percentage: number;
  per_message_send_limit: number;
  per_message_recv_limit: number;
  compress_threshold: number;
  compress_rounds: number;
  status_level: ContextStatusLevel;
  send_tokens: number;
  recv_tokens: number;
  messages_count: number;
  recent_messages: RecentMessage[];
  /** 【2026-11-26 · E0-2④】实测口径：最近一轮真实装配量；无样本为 null，不折算成 0 */
  metered?: {
    prompt_tokens?: number;
    window_tokens?: number | null;
    limit_tokens?: number | null;
    percentage?: number | null;
    source?: string;
    sampled_at?: string;
    samples?: number;
    watermark_tokens?: number;
    compactions?: number;
  } | null;
  metered_percentage?: number | null;
  metered_note?: string;
  /** 最近一次压缩的触发口径（memory_window / tool_results / token_meter） */
  compression_trigger?: {
    source?: string;
    prompt_tokens?: number;
    limit_tokens?: number;
    percentage?: number | null;
    watermark_tokens?: number;
    counted_tokens?: number;
    tool_tokens?: number;
  } | null;
  /** 【2026-12-15 会话任务管理重构】窗口策略：减法阈值 + 多信号判定（off/shadow/on） */
  context_policy?: {
    valid?: boolean;
    window?: number;
    mode?: string;
    output_reserve?: number;
    compress_budget?: number;
    safety?: number;
    l1?: number;
    l2?: number;
    l3?: number;
    hard?: number;
    turn_trigger?: number;
    toolcall_trigger?: number;
    task_boundary_min_ratio?: number;
    task_boundary_min_tokens?: number;
  } | null;
  /** 【2026-12-22】L3 自动换会话开关（CP_CONTEXT_ROLLOVER，on/off）：与手动「交接文档」（LLM 摘要）区分 */
  rollover_mode?: string;
  /** 【2026-12-15】shadow 判定落盘汇总（全局；仅 shadow 模式有数据） */
  context_policy_shadow?: {
    total?: number;
    would_trigger?: number;
    sessions?: number;
    by_action?: Record<string, number>;
    by_reason?: Record<string, number>;
    by_day?: Record<string, number>;
    first_at?: string | null;
    last_at?: string | null;
    source?: string;
  } | null;
  /** 【2026-12-15】压缩事件落盘汇总（JSONL 持久；按所选会话筛选） */
  compaction_metrics?: {
    total?: number;
    ok?: number;
    failed?: number;
    failed_by_reason?: Record<string, number>;
    by_trigger?: Record<string, number>;
    token_savings?: {
      samples?: number;
      avg_saved_ratio?: number | null;
      before_tokens_sum?: number;
      summary_tokens_sum?: number;
      saved_tokens_sum?: number;
    };
    last_at?: string | null;
  } | null;
  /** 未分会话历史池（会话分家前没有 session_id 的消息）：按「冻结」披露，不参与压缩/摘要/最近消息 */
  legacy_pool?: {
    available?: boolean;
    policy?: string;
    legacy_messages?: number;
    legacy_chars?: number;
    messages_total?: number;
    note?: string;
  };
}

export interface ContextConfig {
  token_limit?: number;
  per_message_send_limit?: number;
  per_message_recv_limit?: number;
}

export interface CompressResult {
  ok: boolean;
  freed_tokens?: number;
  error?: string;
}

export const contextMonitorApi = {
  status: async (signal?: AbortSignal) =>
    unwrapEnvelopeBody<ContextStatus>(
      await request<unknown>(CONTEXT_STATUS, { signal }),
      CONTEXT_STATUS,
    ),

  saveConfig: async (config: ContextConfig) =>
    unwrapEnvelopeBody<{ ok: boolean }>(
      await request<unknown>(CONTEXT_CONFIG, { method: 'POST', body: config }),
      CONTEXT_CONFIG,
    ),

  compress: async () =>
    unwrapEnvelopeBody<CompressResult>(
      await request<unknown>(CONTEXT_COMPRESS, { method: 'POST' }),
      CONTEXT_COMPRESS,
    ),
};
