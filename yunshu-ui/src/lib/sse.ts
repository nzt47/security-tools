/**
 * 真实 SSE 客户端
 * ------------------------------------------------
 * 契约边界（【不易】约束）：对外暴露 AsyncGenerator<StreamEvent>，
 * 上层 store / UI 不感知传输实现。接后端：POST /api/chat/stream
 * （Flask 版见 app_server.py，事件格式与本节一致）。
 *
 * SSE 解析要点：
 *  1. 事件块以空行（\n\n）分隔，逐块解析 `data:` 行（兼容多行 data 拼接与 CRLF）
 *  2. `:` 开头的注释行跳过
 *  3. chunk 事件携带 seq 序号，供上层做乱序/丢包检测
 */

import { authHeader } from './apiToken';

export type ThinkingStatus = 'pending' | 'running' | 'done' | 'error';

/** 计划模式状态（与后端 /api/plan-mode/* 扁平口径一致，E1-1） */
export type PlanStatus = 'idle' | 'planning' | 'pending_approval' | 'approved' | 'rejected';

export interface PlanRevision {
  version: number;
  at: string;
  status: string;
  chars?: number;
  rollback_of?: number;
}

/** 目标状态（与后端 /api/goal/* 及 SSE goal 事件同口径，E1-2） */
export type GoalStatus = 'idle' | 'active' | 'paused' | 'blocked' | 'completed';

export interface GoalState {
  session_id: string;
  goal_id: string;
  title: string;
  why?: string;
  acceptance: string[];
  state: GoalStatus;
  round: number;
  max_rounds: number;
  blocked?: { code: string; reason: string } | null;
  evidence?: string;
  recent_events?: { seq: number; at: string; type: string }[];
}

/** 工作模式（2026-12-27 Owner #149）：manual（默认关）/ auto（自动推进） */
export type WorkMode = 'manual' | 'auto';

export interface WorkModeState {
  session_id: string;
  mode: WorkMode;
  is_auto?: boolean;
  round: number;
  max_rounds: number;
  stop_reason?: string;
  /** 仅 SSE work_mode 事件携带：是否自动续跑 / 续跑提示（普通用户消息发出） */
  auto_continue?: boolean;
  next_prompt?: string;
  todo_total?: number;
  todo_remaining?: number;
}

/** 结构化提问（E1-3a） */
export interface AskOption {
  id: string;
  label: string;
  description?: string;
}

export interface AskState {
  question_id: string;
  question: string;
  options: AskOption[];
  allow_multiple: boolean;
  allow_custom: boolean;
  context?: string;
}

/** 交付声明里的一个文件（E1-3a；只回显路径，不读内容） */
export interface PresentedFile {
  path: string;
  title?: string;
}

export interface PlanState {
  session_id: string;
  plan_mode: boolean;
  status: PlanStatus;
  version: number;
  /** 最新计划全文（Markdown） */
  plan: string;
  revisions: PlanRevision[];
  feedback?: { at: string; text: string; kind: string }[];
  created_at?: string;
  updated_at?: string;
}

/** L3 换会话（2026-12-19）：后端已判定 l3_rollover 并执行了 交接→新会话→注入→旧会话标记。
 *  客户端收到后应切到 to_session_id（新会话的首条消息是渲染后的交接文档）。 */
export interface RolloverNotice {
  from_session_id: string
  to_session_id: string
  title?: string
  handoff_version?: number | null
  deduped?: boolean
}

export type StreamEvent =
  | {
      type: 'thinking'
      id: string
      title: string
      detail?: string
      status: ThinkingStatus
      /** 【2026-10-14 对齐 DSH】结构化读数（如 context-budget / session-stats 的数值），
       *  面板据此上屏；此前只有 detail 文本，无法机器读取。 */
      meta?: Record<string, unknown>
    }
  | { type: 'chunk'; text: string; seq?: number }
  /**
   * 服务端**显式报错**（2026-10-12 新增）。
   *
   * 【为什么必须有】后端 plugins/chat.py 的 gen() 原来在 except Exception 里只
   * logger.error 就结束流——既不补发 done 也不发 error。而本客户端的读取循环把 EOF
   * 当『正常结束』，于是用户看到的是『答到一半没了、不报错、也不继续』。
   * 现在后端异常分支补发本事件，客户端据此把该条回复标红并在正文写明原因。
   */
  | { type: 'error'; message: string }
  /**
   * 工具调用落在**人工审批边界**（等待审批 / 被否决 / 审批流不可用）。
   *
   * 后端在工具循环里从工具结果的 error_code 识别，作为**独立事件**发给界面；
   * 这样『等待审批』不再是静默的（此前界面既不显示等待、也不显示超时）。
   */
  | {
      type: 'approval';
      tool: string;
      status: 'pending' | 'rejected' | 'unavailable';
      approvalId?: string;
      message?: string;
    }
  /**
   * 计划模式状态变化（E1-1）。
   *
   * 后端在两处发：① `/plan` 命令的即时结果（进入/退出/批准/拒绝/反馈）；
   * ② 计划模式下每轮回复收尾时（**必须先于 done**，否则前端 break 后收不到）。
   * 客户端只把它写进 store，由 PlanCard 渲染——不是消息，不进对话正文。
   */
  | { type: 'plan'; plan: PlanState }
  /**
   * 目标状态（E1-2）：命令/收尾时下发。``auto_continue`` 为真时带 ``next_prompt``，
   * 客户端用普通 ``sendMessage`` 续跑一轮（同一对话链路；轮次上限由服务端控制）。
   */
  | { type: 'goal'; goal: GoalState; auto_continue?: boolean; next_prompt?: string }
  /**
   * 工作模式（自动）状态（2026-12-27 Owner #149）：每轮收尾时下发（先于 done）。
   * auto_continue 为真时带 next_prompt，客户端用普通 sendMessage 续跑下一轮。
   */
  | { type: 'work_mode'; work_mode: WorkModeState }
  /** 结构化提问（E1-3a）：工具返回 USER_INPUT_REQUIRED 时下发；前端内联成卡。 */
  | { type: 'ask'; ask: AskState }
  /** 交付声明（E1-3a）：present 工具成功后下发；前端在回复下方成卡。 */
  | { type: 'present'; files: PresentedFile[]; note?: string }
  /** L3 换会话：必须先于 done 到达；前端据此自动切到续接会话。 */
  | { type: 'rollover'; rollover: RolloverNotice }
  | { type: 'done' };

/**
 * 后端地址：
 *  - Web/Flask 同域部署：相对路径 /api/chat/stream
 *  - Electron 桌面版：由构建时 VITE_API_BASE 指向本地/远程后端（file:// 下无相对 API）
 */
const API_URL = `${import.meta.env.VITE_API_BASE ?? ''}/api/chat/stream`;

/** 将 SSE 文本块中第一个 data: 载荷解析为事件对象 */
function parseEventBlock(block: string): StreamEvent | null {
  const dataLine = block
    .split('\n')
    .map((l) => (l.endsWith('\r') ? l.slice(0, -1) : l))
    .find((l) => l.startsWith('data:'));
  if (!dataLine) return null; // 注释行 / 心跳 / 空块
  const payload = dataLine.slice(5).trim();
  if (!payload) return null;
  try {
    return JSON.parse(payload) as StreamEvent;
  } catch {
    console.error('[云枢·SSE] 解析事件失败，原始载荷:', payload);
    return null;
  }
}

/**
 * 建立真实 SSE 流并逐事件产出。
 * - 由调用方传入 AbortSignal 以支持"停止生成"
 * - HTTP 非 2xx 或响应体缺失时抛出带状态码的错误
 * - 可选 onError 回调：网络/HTTP 失败时触发（默认行为不变，调用方可不传）
 * - 可选 sessionId：随请求体传给后端 /api/chat/stream，实现会话归属与持久化
 *   （会话任务页多会话场景必传；缺省时后端按全局当前会话处理）
 *
 * 三类终止语义（调用方判定）：
 *   1. 正常结束：产出 type:'done' 事件（或流自然读完）——非错误
 *   2. 主动停止：AbortError（isAbortError 判定）——非错误，保留已生成内容
 *   3. 异常终止：HTTP 非 2xx / 解析失败 —— 抛出 Error，可经 onError 通知
 */
export async function* createChatStream(
  question: string,
  signal?: AbortSignal,
  options?: {
    onError?: (err: Error) => void
    sessionId?: string
    /** 对话模式（轻量/检索/完整）—— 后端据此选链路；缺省时后端按轻量处理 */
    mode?: string
    /** 权限档位（read_only/workspace/auto/full）—— 后端工具闸门即时读；缺省按 auto */
    permissionMode?: string
  },
): AsyncGenerator<StreamEvent> {
  const startedAt = performance.now();
  console.debug('[云枢·SSE] 请求发出:', { url: API_URL, ts: Date.now() });

  let res: Response;
  try {
    res = await fetch(API_URL, {
      method: 'POST',
      // 【必须带令牌】POST /api/chat/stream 是变更型请求，会命中 app_server 的
      // 全局鉴权闸门（_api_auth_gate）。此前这里没带 Authorization，
      // 一旦 CP_API_AUTH_MODE=enforce，**整个聊天功能直接 401 不可用**。
      headers: { 'Content-Type': 'application/json', ...authHeader() },
      body: JSON.stringify({
        message: question,
        ...(options?.sessionId ? { session_id: options.sessionId } : {}),
        // 【为什么显式带上】后端按 mode 选链路（轻量 / 检索 / 完整）；不带时后端默认轻量，
        // 与引入该开关之前的行为逐字一致。
        ...(options?.mode ? { mode: options.mode } : {}),
        // 权限档位：决定本次对话里多少工具需要人工审批（后端按 contextvar 即时生效）
        ...(options?.permissionMode ? { permission_mode: options.permissionMode } : {}),
      }),
      signal,
    });
  } catch (err) {
    const e = err instanceof Error ? err : new Error(String(err));
    options?.onError?.(e);
    throw e;
  }

  if (!res.ok || !res.body) {
    const body = await res.text().catch(() => '');
    let message = `SSE 请求失败: HTTP ${res.status} ${body.slice(0, 200)}`;
    try {
      const parsed = JSON.parse(body) as { code?: string; task_id?: string; error?: string };
      if (parsed?.code === 'session_busy') {
        const tid = parsed.task_id ? `（任务 ${parsed.task_id}）` : '';
        message = `同会话已有运行中的任务${tid}，请等待完成，或到「会话任务」页取消后再发送（HTTP ${res.status}）`;
      }
    } catch { /* 非 JSON 响应：保留原有的状态码 + 摘要文案 */ }
    const e = new Error(message);
    options?.onError?.(e);
    throw e;
  }
  console.debug('[云枢·SSE] 连接建立:', { httpStatus: res.status, connectMs: Math.round(performance.now() - startedAt) });

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let bytesReceived = 0; // 传输层字节数（SSE 帧 + 事件分隔符），用于与业务字符对账

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      bytesReceived += value.byteLength;
      buffer += decoder.decode(value, { stream: true });
      // 事件块之间以空行分隔；最后一截留在 buffer 等待下一轮或收尾
      const blocks = buffer.split('\n\n');
      buffer = blocks.pop() ?? '';

      for (const block of blocks) {
        const event = parseEventBlock(block);
        if (event) yield event;
      }
    }

    // 流结束后可能残留未以空行结尾的最后一个事件
    if (buffer.trim()) {
      const event = parseEventBlock(buffer);
      if (event) yield event;
    }
  } finally {
    // 注意：调用方（store）收到 done 事件后会 break，触发生成器 return()，
    // 循环提前退出 —— 必须用 finally 保证"流结束"统计日志在正常/中止两条路径都上报
    console.debug('[云枢·SSE] 流结束:', {
      bytesReceived,
      durationMs: Math.round(performance.now() - startedAt),
    });
  }
}
