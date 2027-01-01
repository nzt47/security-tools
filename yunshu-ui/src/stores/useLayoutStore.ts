/**
 * 工作台全局状态（Zustand）
 * ------------------------------------------------
 * 职责分层：
 *  - layout   ：Mosaic 布局树 —— 唯一持久化字段（LocalStorage）
 *  - messages ：对话消息，含流式增量（内存态）
 *  - thinking ：右侧"思考过程"面板的推理/工具事件流
 * 持久化仅针对 layout，借助 persist 中间件 + sanitizeLayout 防御脏数据。
 */
import { create } from 'zustand';
import { persist, createJSONStorage } from 'zustand/middleware';
import type { MosaicNode } from 'react-mosaic-component';
import {
  DOCK_DEFAULT_PERCENT,
  DEFAULT_LAYOUT,
  LAYOUT_STORAGE_KEY,
  RETIRED_PANEL_IDS,
  PANEL,
  addPanelToLayout,
  defaultLayoutFor,
  layoutHasPanel,
  navPercentFor,
  removePanelFromLayout,
  sanitizeLayout,
  shrinkNavToFit,
  stripPanels,
  type PanelId,
} from '../lib/mosaic';
import { createChatStream, type AskState, type GoalState, type PlanState, type PresentedFile, type ThinkingStatus, type WorkModeState } from '../lib/sse';
import type { RolloverNotice } from '../lib/sse';
import type { ChangesState } from '../lib/changesApi';
import { useChatPrefsStore } from './useChatPrefsStore';
import { authHeader } from '@/lib/apiToken';

export interface ChatMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  createdAt: number;
  status?: 'streaming' | 'done' | 'error';
  /**
   * 该条回复的执行步骤（思考过程 / 工具调用），由 SSE 的 thinking 事件按序累积。
   * 这是「思考过程 / 工具调用」的**唯一展示位**（原右侧「思考过程」面板已下线）：
   * 步骤归属到具体那条回复，可折叠、受显示开关控制。
   * 历史消息（从后端加载）不含步骤，仅本次流式产生的回复带步骤。
   */
  steps?: ThinkingEvent[];
}

/**
 * 历史消息 id 前缀：loadSessionHistory 从后端载入的消息一律用它生成 id。
 *
 * 【为什么需要】ChatPanel / MessageItem 据此区分「刷新或切会话时一次性载入的历史」
 * 与「本次会话新产生的消息」——前者应**直接落底且不播放入场动画**，后者才用
 * 平滑滚动 + 入场动画。否则长会话每次刷新都会"从头刷到尾"（先逐条淡入、再从顶部
 * 平滑滚到底，见 ChatPanel 的滚动 effect 与 MessageItem 的入场动画）。
 */
export const HISTORY_MSG_ID_PREFIX = 'hist-';

export function isHistoryMessageId(id: string): boolean {
  return id.startsWith(HISTORY_MSG_ID_PREFIX);
}

export interface ThinkingEvent {
  id: string;
  title: string;
  detail?: string;
  status: ThinkingStatus;
  at: number;
  /** 结构化读数（后端 thinking 事件的 meta；如上下文装配/会话统计的数值） */
  meta?: Record<string, unknown>;
}

/** 待人工审批（由 SSE approval 事件设置）：审批弹窗据此渲染「批准 / 拒绝」。 */
export interface PendingApproval {
  tool: string;
  approvalId: string;
  message: string;
}

/**
 * 繁忙时排队的一条消息（2026-12-13，对齐 DSH 的 QueueDock）。
 * 默认行为是排队：不打断正在跑的这一轮，本轮结束后按顺序自动发出；
 * 「插话」是**有意为之**的动作（⌘/Ctrl+Enter 或队列行上的按钮），会中止本轮。
 */
export interface QueuedMessage {
  id: string;
  text: string;
  createdAt: number;
}

interface LayoutStore {
  layout: MosaicNode<PanelId> | null;
  messages: ChatMessage[];
  thinking: ThinkingEvent[];
  streaming: boolean;
  activeStreamId: string | null;
  /** 历史问话跳转定位：需要滚动/高亮的消息 ID（由 ChatPanel 消费并在动画后清空） */
  highlightMsgId: string | null;
  /**
   * 轮次 / 历史问话面板是否打开（2026-11-30 合并入口）。
   * 入口在对话工具条（ChatPanel）的「轮次」，面板在会话页渲染 ⇒ 用 store 传，
   * 不再由页面本地 state + 页头按钮两处维护。
   */
  turnHistoryOpen: boolean;
  setTurnHistoryOpen: (open: boolean) => void;
  /**
   * 当前激活的会话 ID（会话任务页多会话视图的单一数据源）。
   * sendMessage 据此把流式请求归属到该会话（后端落盘持久化）；
   * 非会话页（独立窗口/单会话遗留场景）保持 null → 走后端全局当前会话。
   */
  activeSessionId: string | null;

  setLayout: (next: MosaicNode<PanelId> | null) => void;
  resetLayout: () => void;
  /**
   * 显示/隐藏面板（顶栏图标开关与"关掉后再打开"的入口）。
   * 摘除复用 removePanelFromLayout、重开走 addPanelToLayout 插回默认位置 ⇒
   * 关掉任何面板都能重新打开（此前只能「重置布局」，那是本轮要修的缺陷）。
   * 右坞（code）也走同一套：**它是布局树里的真列**（主内容收缩、可拖宽），
   * 只是默认不在树里；percent 用于按视口折算 320px（省略则用 22%）。
   */
  showPanel: (panelId: PanelId, percent?: number) => void;
  hidePanel: (panelId: PanelId) => void;
  togglePanel: (panelId: PanelId) => void;
  sendMessage: (text: string) => Promise<void>;
  /** 繁忙时进入队列的待发消息（本轮结束后按顺序自动发出） */
  queued: QueuedMessage[];
  /** 繁忙时排队（不打断本轮）；空闲时会直接发出 */
  queueMessage: (text: string) => void;
  /** 插话：中止本轮并立刻发送这条（排在队首，本轮结束后先发它） */
  steerMessage: (text: string) => void;
  /** 插话发送某条已排队的消息 */
  steerQueued: (id: string) => void;
  /** 插话发送全部排队消息（保持原顺序，只中止一次） */
  steerAllQueued: () => void;
  /** 删除某条排队消息 */
  removeQueued: (id: string) => void;
  /** 编辑某条排队消息的文本（只改文本，不动顺序；空串忽略） */
  editQueued: (id: string, text: string) => void;
  stopStreaming: () => void;
  clearConversation: () => void;
  /** 从后端会话加载历史消息（messages 为空时使用，刷新后恢复对话） */
  loadSessionHistory: (sessionId: string, opts?: { force?: boolean }) => Promise<void>;
  /** 请求滚动定位到某条消息（由 ChatPanel 渲染层消费，动画结束后自动置空） */
  setHighlightMsg: (id: string | null) => void;
  /** 设置当前激活会话（会话切换/新建/删除后由页面调用） */
  setActiveSession: (id: string | null) => void;
  /** L3 换会话事件（2026-12-19）：后端已建续接会话并注入交接文档；WorkbenchChatPage 消费后切过去。 */
  rolloverNotice: RolloverNotice | null;
  setRolloverNotice: (v: RolloverNotice | null) => void;
  /** 【2026-12-29】旧会话锁定原因（续接会话已有内容）：非空时禁止再输入；由会话列表的 rollover_* 字段驱动 */
  rolloverBlock: string | null;
  setRolloverBlock: (v: string | null) => void;
  /** 当前待人工审批（SSE approval 事件驱动；弹窗消费，点头即批并自动续跑） */
  pendingApproval: PendingApproval | null;
  setPendingApproval: (v: PendingApproval | null) => void;
  /**
   * 当前会话的计划模式状态（E1-1）。
   * 来源有三：`GET /api/plan-mode/state` 回填（切会话/刷新）、SSE plan 事件、
   * 计划卡按钮操作后的响应。只存"当前会话"这一份，切会话即清空重取。
   */
  plan: PlanState | null;
  setPlan: (v: PlanState | null) => void;
  /** 当前会话的目标状态（E1-2；GoalBar 在 E1-2d 消费，driver 在 c 片即刻生效） */
  goal: GoalState | null;
  setGoal: (v: GoalState | null) => void;
  /** 当前会话的工作模式（2026-12-27 #149；plan 旁「自动」开关 + SSE work_mode 事件） */
  workMode: WorkModeState | null;
  setWorkMode: (v: WorkModeState | null) => void;
  /** 当前待回答的结构化问题（E1-3a；QuestionCard 消费） */
  pendingAsk: AskState | null;
  setPendingAsk: (v: AskState | null) => void;
  /** 最近一轮的交付声明（E1-3a；PresentCard 消费） */
  presented: { files: PresentedFile[]; note: string } | null;
  setPresented: (v: { files: PresentedFile[]; note: string } | null) => void;
  /** 本轮工作区变更（E1-3b；ChangeCard 消费；数据来自 /api/changes） */
  changes: ChangesState | null;
  setChanges: (v: ChangesState | null) => void;
  /** 变更卡口径（E1-3 余项）：session=只看本会话（按 manifest.session_id 过滤）；
   * workspace=看全部（工作区级最近一次，含老快照） */
  changeScope: 'session' | 'workspace';
  setChangeScope: (v: 'session' | 'workspace') => void;
}

// 仅暴露给 persist 的字段（layout 之外的动态数据不做本地持久化）
type PersistedState = Pick<LayoutStore, 'layout'>;

// 模拟流的中止控制器（非响应式，仅控制生成器）
let abortController: AbortController | null = null;

// 用户点了「停止生成」：本轮结束后**不要再自动补发**队列。
// 【为什么必须记这个（2026-12-13）】停止是"我不想再看到它继续"的明确意图；
// 若 finally 里照样补发下一条，Stop 看起来就像没生效。队列本身保留在 state 里，
// 等用户自己插话/删除（UI 会说明「已停止，队列待发送」）。
let stopRequested = false;

// ─── 流式过程日志订阅（供 ChatPanel 打印排查断流/乱序，非响应式） ───
export type StreamLogKind = 'send' | 'thinking' | 'chunk' | 'done' | 'error' | 'abort';

export interface StreamLogEvent {
  kind: StreamLogKind;
  ts: number;
  streamId?: string;
  seq?: number;
  text?: string;
  accumulated?: number;
  title?: string;
  status?: ThinkingStatus;
  detail?: string;
}

type StreamLogListener = (e: StreamLogEvent) => void;

const streamLogListeners = new Set<StreamLogListener>();

/** 订阅流式过程日志，返回取消订阅函数 */
export function subscribeStreamLog(listener: StreamLogListener): () => void {
  streamLogListeners.add(listener);
  return () => streamLogListeners.delete(listener);
}

function emitStreamLog(event: StreamLogEvent) {
  streamLogListeners.forEach((fn) => fn(event));
}

/**
 * 把后端落盘的步骤恢复为可渲染的 ThinkingEvent[]（宽容解析：脏数据一律丢弃）。
 * 后端形状见 agent/session_manager.py::add_message(steps=...)：
 *   [{id, title, detail, status, at}]
 */
export function restoreSteps(raw: unknown): ThinkingEvent[] {
  if (!Array.isArray(raw)) return [];
  const out: ThinkingEvent[] = [];
  for (const item of raw) {
    if (!item || typeof item !== 'object') continue;
    const s = item as Record<string, unknown>;
    const id = typeof s.id === 'string' ? s.id : '';
    if (!id) continue;
    const status = s.status === 'running' || s.status === 'error' || s.status === 'pending' ? s.status : 'done';
    out.push({
      id,
      title: typeof s.title === 'string' && s.title ? s.title : id,
      detail: typeof s.detail === 'string' ? s.detail : undefined,
      status,
      at: typeof s.at === 'number' ? s.at : Date.now(),
    });
  }
  return out;
}

/**
 * 合并同一步骤的 detail（思考过程 / 工具调用共用）。
 *
 * 后端 SSE 的事件节奏（plugins/chat.py::_workbench_real_stream）：
 *  - 阶段事件（intent/retrieve/plan/tool/generate）：先 `running` 且**带 detail**，
 *    紧接着 `done` **不带 detail**；
 *  - 推理事件（DeepSeek reasoning_content）：若干 `running` 增量，末尾一个 `done` 不带 detail；
 *  - 工具调用：`running`（参数）→ `done`（结果），两个事件都带 detail。
 *
 * 规则：**没有新内容的事件绝不覆盖已有内容**。早期实现把「非 running→running」一律按
 * 覆盖处理 ⇒ done 事件（detail 为空）把累积的推理文本与阶段说明清空，线上表现就是
 * 「思考过程/工具调用先出现、回复完成后凭空消失，显示开关也随之失效」。
 */
export function mergeStepDetail(
  prev: { detail?: string; status?: ThinkingStatus } | undefined,
  evt: { detail?: string; status: ThinkingStatus },
): string | undefined {
  const incoming = typeof evt.detail === 'string' ? evt.detail : '';
  if (!incoming) {
    // done / 无内容事件：保留已累积文本（没有则保持 undefined）
    return prev?.detail ?? undefined;
  }
  const accumulating = prev?.status === 'running' && evt.status === 'running';
  return accumulating ? `${prev?.detail ?? ''}${incoming}` : incoming;
}

export const useLayoutStore = create<LayoutStore>()(
  persist(
    (set, get) => ({
      layout: null,
      messages: [],
      thinking: [],
      streaming: false,
      activeStreamId: null,
      queued: [],
      highlightMsgId: null,
  turnHistoryOpen: false,
      activeSessionId: null,
      rolloverNotice: null,
      rolloverBlock: null,
      pendingApproval: null,
      plan: null,
      goal: null,
      workMode: null,
      pendingAsk: null,
      presented: null,
      changes: null,
      changeScope: 'workspace',

      setLayout: (next) => set({ layout: next }),

      // 重置布局 = 回到默认树（右坞收起，与首次打开工作台一致）
      // 【2026-11-19】默认布局按视口算：导航宽度 = "刚好放得下所有叶子"的像素宽（见 mosaic.NAV_FIT_WIDTH）
  resetLayout: () => set({
    layout: defaultLayoutFor(typeof window === 'undefined' ? 1440 : window.innerWidth),
  }),

      showPanel: (panelId, percent) =>
        set((state) => {
          // layout 为 null 表示"用默认布局" ⇒ 以默认树为基准插入，避免把另一个面板弄丢
          const base = state.layout ?? DEFAULT_LAYOUT;
          // 【2026-12-08】导航按"刚好放得下"的视口百分比插回（180px），不写死 11%：
          // 否则隐藏再打开，导航从 180px 变 154px，一来一回就窄了。
          const vw = typeof window === 'undefined' ? 1440 : window.innerWidth;
          const pct = percent ?? (panelId === PANEL.NAV ? navPercentFor(vw) : undefined);
          return { layout: addPanelToLayout(base, panelId, pct) };
        }),

      hidePanel: (panelId) =>
        set((state) => {
          const base = state.layout ?? DEFAULT_LAYOUT;
          // 本就不在树里：不改布局（否则会把 null 实体化成默认树，多一次无谓写入）
          return layoutHasPanel(base, panelId)
            ? { layout: removePanelFromLayout(base, panelId) }
            : {};
        }),

      togglePanel: (panelId) => {
        const base = get().layout ?? DEFAULT_LAYOUT;
        if (layoutHasPanel(base, panelId)) get().hidePanel(panelId);
        else get().showPanel(panelId);
      },

      sendMessage: async (text) => {
        const { streaming } = get();
        if (!text.trim()) return;
        // 【2026-12-29】旧会话已锁定（续接会话已有内容）：不发送、不排队；输入区会显示锁定提示。
        if (get().rolloverBlock) return;
        if (streaming) {
          // 【E1-3a 修补 → 2026-12-13 扩成"默认排队"】
          // 繁忙时不能静默丢弃：结构化提问的答案就是一条"普通用户消息"，而卡片出现的那一刻
          // 本轮可能还没结束 —— 丢了就变成"服务端记了答案、对话里没有、模型也不再继续"。
          // 现在统一进**队列**（可多条、可逐条插话/删除），本轮结束后按顺序自动发出；
          // "立刻打断"是另一个显式动作（steerMessage），由 UI 的 ⌘/Ctrl+Enter 或按钮触发。
          get().queueMessage(text);
          return;
        }
        stopRequested = false;

        const userMsg: ChatMessage = {
          id: `user-${Date.now()}`,
          role: 'user',
          content: text.trim(),
          createdAt: Date.now(),
          status: 'done',
        };
        const streamId = `asst-${Date.now()}`;
        const assistantMsg: ChatMessage = {
          id: streamId,
          role: 'assistant',
          content: '',
          createdAt: Date.now(),
          status: 'streaming',
        };

        set((state) => ({
          messages: [...state.messages, userMsg, assistantMsg],
          streaming: true,
          activeStreamId: streamId,
          thinking: [],
          presented: null,   // 新一轮开始：上一轮交付卡收起
          changes: null,     // 同上：变更卡也只反映最近一轮
        }));

        emitStreamLog({ kind: 'send', ts: Date.now(), streamId, detail: text });

        abortController = new AbortController();
        const upsertThinking = (evt: {
          id: string;
          title: string;
          detail?: string;
          status: ThinkingStatus;
          meta?: Record<string, unknown>;
        }) => {
          emitStreamLog({
            kind: 'thinking',
            ts: Date.now(),
            streamId,
            title: evt.title,
            status: evt.status,
            detail: evt.detail,
          });
          set((state) => {
            const at = Date.now();
            const exists = state.thinking.some((t) => t.id === evt.id);
            const prev = state.thinking.find((t) => t.id === evt.id);
            const mergedDetail = mergeStepDetail(prev, evt);
            const nextEvent: ThinkingEvent = { ...evt, detail: mergedDetail, at };
            return {
              thinking: exists
                ? state.thinking.map((t) => (t.id === evt.id ? nextEvent : t))
                : [...state.thinking, nextEvent],
              // 同一份步骤同步挂到当前流式回复上（对话内联显示用，见 ChatMessage.steps）
              messages: state.messages.map((m) => {
                if (m.id !== streamId) return m;
                const steps = m.steps ?? [];
                const has = steps.some((s) => s.id === evt.id);
                const stepPrev = steps.find((s) => s.id === evt.id);
                const step: ThinkingEvent = {
                  ...evt,
                  detail: mergeStepDetail(stepPrev, evt),
                  at,
                };
                return {
                  ...m,
                  steps: has ? steps.map((s) => (s.id === evt.id ? step : s)) : [...steps, step],
                };
              }),
            };
          });
        };

        let accumulated = 0;
        // 【2026-10-12】区分『正常收尾』与『读到 EOF 却从未收到 done』
        let sawDone = false;
        // E1-2c：goal 事件的 auto_continue（等本轮收尾、streaming=false 后再发下一轮）
        let pendingGoalPrompt: string | null = null;
        // 【2026-12-27 #149】工作模式（自动）的 auto_continue 续跑提示（与 goal 二选一，goal 优先）
        let pendingWorkModePrompt: string | null = null;
        try {
          // 携带当前激活会话 ID → 后端按该会话落盘（多会话持久化关键）
          const sessionId = get().activeSessionId ?? undefined;
          // 对话模式来自用户偏好（轻量/检索/完整）；每次发送时现取，切换后立即生效
          const mode = useChatPrefsStore.getState().mode;
          // 权限档位同样现取：切换后立即对下一条消息生效
          const permissionMode = useChatPrefsStore.getState().permissionMode;
          for await (const event of createChatStream(
            text,
            abortController.signal,
            { sessionId, mode, permissionMode },
          )) {
            if (event.type === 'chunk') {
              accumulated += event.text.length;
              emitStreamLog({
                kind: 'chunk',
                ts: Date.now(),
                streamId,
                seq: event.seq,
                text: event.text,
                accumulated,
              });
              set((state) => ({
                messages: state.messages.map((m) =>
                  m.id === streamId ? { ...m, content: m.content + event.text } : m,
                ),
              }));
            } else if (event.type === 'thinking') {
              upsertThinking(event);
            } else if (event.type === 'approval') {
              // 人工审批边界：把『等待审批 / 被否决』作为**可见步骤**挂出来。
              // 此前这些信息只藏在工具结果 JSON 里，界面完全看不到。
              const pending = event.status === 'pending';
              upsertThinking({
                id: `approval-${event.tool}`,
                title: pending
                  ? `等待人工审批：${event.tool}`
                  : `审批未通过：${event.tool}`,
                detail:
                  event.message ||
                  (pending
                    ? `已挂审批单${event.approvalId ? ` ${event.approvalId}` : ''}；人工确认后重发即可`
                    : '本次调用被否决，模型应改用其他方式'),
                status: pending ? 'running' : 'error',
              });
              // 待审批 ⇒ 拉起内联审批弹窗（点头即批，不必去审批面板、也不必手打「继续」）
              set({
                pendingApproval: pending
                  ? {
                      tool: event.tool,
                      approvalId: event.approvalId || '',
                      message: event.message || '',
                    }
                  : null,
              });
            } else if (event.type === 'plan') {
              // 计划模式状态（E1-1）：不是消息、不进正文，只驱动计划卡。
              // 后端保证它先于 done 到达（先 break 就收不到）。
              set({ plan: event.plan });
            } else if (event.type === 'ask') {
              // 结构化提问（E1-3a）：内联成卡，等用户回答；本轮随 done 结束。
              set({ pendingAsk: event.ask });
            } else if (event.type === 'present') {
              // 交付声明（E1-3a）：回复下方成卡。
              set({ presented: { files: event.files || [], note: event.note || '' } });
            } else if (event.type === 'rollover') {
              // L3 换会话（2026-12-19）：后端已建新会话并注入交接文档；由页面在流结束后切换。
              // 收到它时清掉 goal 的自动续跑，避免下一轮又发回旧会话。
              pendingGoalPrompt = null;
              pendingWorkModePrompt = null;
              set({ rolloverNotice: event.rollover });
            } else if (event.type === 'goal') {
              // 目标状态（E1-2）：只驱动 GoalBar/driver，不进对话正文。
              set({ goal: event.goal });
              if (event.auto_continue && event.next_prompt) {
                pendingGoalPrompt = event.next_prompt;
              }
            } else if (event.type === 'work_mode') {
              // 【2026-12-27 #149】工作模式（自动）状态 + 自动续跑（先于 done 到达）
              set({ workMode: event.work_mode });
              if (event.work_mode?.auto_continue && event.work_mode?.next_prompt) {
                pendingWorkModePrompt = event.work_mode.next_prompt;
              }
            } else if (event.type === 'error') {
              // 服务端显式报错：在正文里留下证据，并把该条回复标为 error（不再假装正常结束）
              const msg = event.message || '服务端异常，本轮回复中断';
              accumulated += msg.length;
              emitStreamLog({
                kind: 'error',
                ts: Date.now(),
                streamId,
                accumulated,
                detail: msg,
              });
              set((state) => ({
                messages: state.messages.map((m) =>
                  m.id === streamId
                    ? {
                        ...m,
                        content: `${m.content}${m.content ? '\n\n' : ''}> ⚠️ ${msg}`,
                        status: 'error' as const,
                      }
                    : m,
                ),
                streaming: false,
                activeStreamId: null,
              }));
              return;
            } else if (event.type === 'done') {
              sawDone = true;
              break;
            }
          }
          if (!sawDone) {
            // 读到 EOF 却没有 done：服务端崩溃 / 连接被截断。**绝不能当正常结束**
            // （这正是『答到一半没了、不报错』的客户端一半）。
            const msg = '流在收到 done 之前结束，回复可能不完整。';
            emitStreamLog({ kind: 'error', ts: Date.now(), streamId, accumulated, detail: msg });
            set((state) => ({
              messages: state.messages.map((m) =>
                m.id === streamId
                  ? {
                      ...m,
                      content: `${m.content}${m.content ? '\n\n' : ''}> ⚠️ ${msg}`,
                      status: 'error' as const,
                    }
                  : m,
              ),
              streaming: false,
              activeStreamId: null,
            }));
            return;
          }
          emitStreamLog({ kind: 'done', ts: Date.now(), streamId, accumulated });
          set((state) => ({
            messages: state.messages.map((m) =>
              m.id === streamId ? { ...m, status: 'done' as const } : m,
            ),
            streaming: false,
            activeStreamId: null,
          }));
          if (pendingGoalPrompt) {
            const next = pendingGoalPrompt;
            pendingGoalPrompt = null;
            // 服务端已按 max_rounds 控制轮次；这里只是"把下一轮交给同一条对话链路"。
            void get().sendMessage(next);
          } else if (pendingWorkModePrompt) {
            const next = pendingWorkModePrompt;
            pendingWorkModePrompt = null;
            // 【2026-12-27 #149】自动模式续跑：由后端判据决定是否续跑与轮次上限。
            void get().sendMessage(next);
          }
        } catch (err) {
          // 主动停止（AbortError）不视为错误，保留已生成内容
          const isAbort = err instanceof DOMException && err.name === 'AbortError';
          const errMsg = err instanceof Error ? err.message : String(err);
          emitStreamLog({
            kind: isAbort ? 'abort' : 'error',
            ts: Date.now(),
            streamId,
            accumulated,
            detail: errMsg,
          });
          set((state) => ({
            messages: state.messages.map((m) =>
              m.id === streamId
                ? (isAbort
                  ? { ...m, status: 'done' as const }
                  : {
                      ...m,
                      status: 'error' as const,
                      content: `${m.content}${m.content ? '\n\n' : ''}> ⚠️ ${errMsg}`,
                    })
                : m,
            ),
            streaming: false,
            activeStreamId: null,
          }));
        } finally {
          abortController = null;
          // 【队列补发】正常收尾 / 出错都继续发下一条；用户点了「停止」则保留队列不动
          // （见模块级 stopRequested 的说明）。先把这条移出队列再发，避免重复投递。
          const stopped = stopRequested;
          stopRequested = false;
          if (!stopped && !get().rolloverNotice) {
            // L3 换会话时不要把这轮排队的消息补发到旧会话（下一步会切到新会话）。
            const next = get().queued[0];
            if (next) {
              get().removeQueued(next.id);
              void get().sendMessage(next.text);
            }
          }
        }
      },

      queueMessage: (text) => {
        const t = text.trim();
        if (!t) return;
        const at = Date.now();
        set((s) => ({
          queued: [...s.queued, { id: `q-${at}-${s.queued.length}`, text: t, createdAt: at }],
        }));
      },

      steerMessage: (text) => {
        const t = text.trim();
        if (!t) return;
        if (!get().streaming) {
          void get().sendMessage(t);
          return;
        }
        // 插到**队首**：本轮 finally 补发时先发它，其余排队消息跟在后面（顺序不乱）
        const at = Date.now();
        set((s) => ({ queued: [{ id: `q-${at}-steer`, text: t, createdAt: at }, ...s.queued] }));
        stopRequested = false;
        abortController?.abort();
      },

      steerQueued: (id) => {
        const item = get().queued.find((q) => q.id === id);
        if (!item) return;
        if (!get().streaming) {
          get().removeQueued(id);
          void get().sendMessage(item.text);
          return;
        }
        set((s) => ({ queued: [item, ...s.queued.filter((q) => q.id !== id)] }));
        stopRequested = false;
        abortController?.abort();
      },

      steerAllQueued: () => {
        const { streaming } = get();
        if (!streaming) {
          const first = get().queued[0];
          if (!first) return;
          get().removeQueued(first.id);
          void get().sendMessage(first.text);
          return;
        }
        // 顺序保持不变：中止后 finally 从队首开始补发
        stopRequested = false;
        abortController?.abort();
      },

      removeQueued: (id) => {
        set((s) => ({ queued: s.queued.filter((q) => q.id !== id) }));
      },

      // 编辑只改文本：id / createdAt / 队列顺序都不动 —— 「改一句话」不该让它在队列里换位置，
      // 也不该重置「已经排了多久」（createdAt 用于将来展示排队时长）。空串按未改处理（与 queueMessage 同口径）。
      editQueued: (id, text) => {
        const t = text.trim();
        if (!t) return;
        set((s) => ({ queued: s.queued.map((q) => (q.id === id ? { ...q, text: t } : q)) }));
      },

      stopStreaming: () => {
        stopRequested = true;
        abortController?.abort();
      },

      clearConversation: () => {
        stopRequested = true;   // 清空 = 明确不要队列继续发
        abortController?.abort();
        set({ messages: [], thinking: [], streaming: false, activeStreamId: null, highlightMsgId: null, queued: [] });
      },

      loadSessionHistory: async (sessionId, opts) => {
        // 仅当当前无消息时加载，避免覆盖进行中的对话；force=true 时无视该保护
        // （历史问话删除后需强制同步被删条目的会话视图）
        if (!sessionId) return;
        if (get().messages.length > 0 && !opts?.force) return;
        try {
          // 【2026-10-01 修：裸 fetch 不带令牌】同上 —— 实测有令牌时该端点仍 401，
          //   导致切换会话读不到历史消息。统一走 authHeader()。
          const res = await fetch(
            `/api/sessions/${encodeURIComponent(sessionId)}/messages`,
            { headers: authHeader() },
          );
          if (!res.ok) return;
          // 竞态防护：加载期间用户已切到其他会话 → 丢弃过期响应
          const activeNow = get().activeSessionId;
          if (activeNow && activeNow !== sessionId) return;
          const hist = (await res.json()) as {
            role?: string;
            content?: string;
            timestamp?: string;
            /** 落盘的「思考过程 / 工具调用」步骤（后端 plugins/chat.py 随 assistant 消息写入） */
            steps?: unknown;
          }[];
          if (activeNow && activeNow !== sessionId) return;
          if (!Array.isArray(hist) || hist.length === 0) {
            if (opts?.force) set({ messages: [] });
            return;
          }
          const loaded: ChatMessage[] = hist
            .filter((m) => m.content)
            .map((m, i) => ({
              id: `${HISTORY_MSG_ID_PREFIX}${sessionId}-${i}`,
              role: (m.role === 'assistant' ? 'assistant' : 'user') as ChatMessage['role'],
              content: String(m.content),
              createdAt: m.timestamp ? new Date(m.timestamp).getTime() : Date.now(),
              status: 'done' as const,
              // 历史消息同样恢复步骤 → 刷新/切会话后思考与工具调用不会"消失"
              ...(restoreSteps(m.steps).length > 0 ? { steps: restoreSteps(m.steps) } : {}),
            }));
          if (loaded.length > 0) set({ messages: loaded });
        } catch {
          // 历史加载失败静默（不影响新对话）
        }
      },

      setHighlightMsg: (id) => set({ highlightMsgId: id }),
  setTurnHistoryOpen: (open) => set({ turnHistoryOpen: !!open }),
      setPendingApproval: (v) => set({ pendingApproval: v }),
      setPlan: (v) => set({ plan: v }),
      setGoal: (v) => set({ goal: v }),
      setWorkMode: (v) => set({ workMode: v }),
      setPendingAsk: (v) => set({ pendingAsk: v }),
      setPresented: (v) => set({ presented: v }),
      setChanges: (v) => set({ changes: v }),
      setChangeScope: (v) => set({ changeScope: v }),

      setRolloverNotice: (v) => set({ rolloverNotice: v }),
      setRolloverBlock: (v) => set({ rolloverBlock: v }),

      setActiveSession: (id) => {
        // 会话切换/新建/删除后由页面调用；只更新归属标记，不清空消息流
        // （消息流的清空由页面 clearConversation + loadSessionHistory 负责）
        // 计划状态跟着会话走：换会话先清空，由 ChatPanel 重新 GET 回填
        // （不清会让新会话短暂显示上一个会话的计划卡）。
        set((s) => ({
          activeSessionId: id,
          plan: s.activeSessionId === id ? s.plan : null,
          goal: s.activeSessionId === id ? s.goal : null,
          workMode: s.activeSessionId === id ? s.workMode : null,
          pendingAsk: s.activeSessionId === id ? s.pendingAsk : null,
          presented: s.activeSessionId === id ? s.presented : null,
          changes: s.activeSessionId === id ? s.changes : null,
          // 队列跟着会话走（2026-12-13）：排队消息是"在哪个会话里打的"就发给哪个会话，
          // 换会话必须清空 —— 否则会把 A 会话的补充说明发进 B 会话（错目标比丢消息更糟）。
          queued: s.activeSessionId === id ? s.queued : [],
        }));
      },
    }),
    {
      name: LAYOUT_STORAGE_KEY,
      // v2（2026-11-19）：右坞从"默认收起"改为"默认打开" ⇒ 旧布局需要把 code 加回来
      // v3（2026-11-19）：导航宽度改为"刚好放得下所有叶子"的像素宽 ⇒ 比它宽的旧布局收窄（只收不放）
      version: 3,
      migrate: (persisted, from) => {
        const saved = persisted as Partial<PersistedState>;
        if (!saved.layout) return saved;
        let layout: MosaicNode<PanelId> | string | null = saved.layout as MosaicNode<PanelId>;
        if (from < 2) {
          const stripped = stripPanels(layout, RETIRED_PANEL_IDS);
          if (stripped) {
            layout = addPanelToLayout(
              stripped as MosaicNode<PanelId>,
              PANEL.CODE,
              DOCK_DEFAULT_PERCENT,
            );
          }
        }
        if (from < 3) {
          layout = shrinkNavToFit(
            layout as MosaicNode<PanelId>,
            typeof window === 'undefined' ? 1440 : window.innerWidth,
          );
        }
        return { ...saved, layout };
      },
      storage: createJSONStorage(() => localStorage),
      partialize: (state): PersistedState => ({ layout: state.layout }),
      // 反序列化：先剔除已下线面板（迁移），再校验；非法布局回退默认，保证"刷新不丢布局"且不白屏
      merge: (persisted, current) => {
        const saved = persisted as Partial<PersistedState>;
        // 布局迁移（2026-11-15）：
        //  1) `think`（右侧「思考过程」）面板已下线（并入对话内联显示）；
        //  2) `code`（右栏/右坞）**默认收起** ⇒ 历史布局里的这一格剔除（= 收起），
        //     用户点顶栏右栏图标即可插回（插回后主内容收缩、可拖宽）。
        // 两者都从历史布局中剔除，并保留其余布局意图（比例/拆分），避免整份被
        // 判脏后回退默认 —— 那会让用户的拖拽比例全丢。剔除后外层 16/84 仍在。
        // 【2026-11-19】右坞改为默认打开 ⇒ 水合时**不再剔除 code**（之前剔除是为了"默认收起"）。
        // 旧布局由上面的 migrate（v1 → v2）把 code 加回来。
        const migrated = saved.layout
          ? stripPanels(saved.layout, RETIRED_PANEL_IDS)
          : null;
        const sanitized = migrated ? sanitizeLayout(migrated) ?? null : null;
        return {
          ...current,
          // 兜底再收一次：即使 zustand 没走 migrate（版本已是最新、但 nav 仍偏宽），
          // 也让"比刚好放得下还宽"的导航收窄（只收不放）。
          layout: sanitized
            ? shrinkNavToFit(sanitized, typeof window === 'undefined' ? 1440 : window.innerWidth)
            : null,
        };
      },
    },
  ),
);
