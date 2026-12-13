/**
 * 对话显示与风格偏好（Zustand + LocalStorage 持久化）
 * ------------------------------------------------
 * 两块相互独立的偏好：
 *  1. 显示开关（display）：思考过程 / 工具调用 —— 对应 legacy「💭 Thought / 🔧 工具」
 *     两个开关（legacy 的 localStorage 键为 yunshu_display_<key>，此处沿用同名语义）。
 *  2. 对话风格（style）：输出格式（气泡 / 紧凑 / 终端）+ 颜色主题 + 气泡样式 + 字号，
 *     选项与 legacy「🎨 对话风格」一致（颜色主题 5 套、气泡 3 档、字号 3 档），
 *     另加「输出格式」用于切换**对话输出展示样式**。
 *
 * 样式落地方式：组件把 style 折算成 CSS 变量（--chat-*）挂在容器上，
 * 由 workbench.css 的 .wb-chat-format-* 规则消费（不改动全局主题变量）。
 */
import { create } from 'zustand'
import { persist, createJSONStorage } from 'zustand/middleware'

// ─── 对话输出格式（对话输出展示样式） ───────────────────────────

export type ChatFormat = 'bubble' | 'compact' | 'terminal'

export const CHAT_FORMATS: Record<ChatFormat, { label: string; hint: string }> = {
  bubble: { label: '气泡', hint: '经典聊天气泡：头像 + 气泡 + 时间（默认）' },
  compact: { label: '紧凑', hint: '紧凑列表：隐藏头像，双栏角色标签，信息密度更高' },
  terminal: { label: '终端', hint: '等宽终端风格：适合看代码/日志类长回答' },
}

// ─── 对话模式（后端 /api/chat/stream 的 mode 参数） ──────────────
// 【为什么做成可选而不是替他定档】每档对应一种**行为与成本的取舍**（见各 hint）：
//   auto      = 按输入自动选（2026-10-20 新增）：确定性输入本地直答；任务型/长输入升 full_stream；
//               其余落 plain。**永不**自动选 full（非流式且最贵，必须用户显式选）
//   plain     = 现状（真流式、1 次模型调用、不查记忆/知识库）
//   retrieval = 在 plain 之上注入检索到的记忆/知识片段（+≤3k token/轮，仍是真流式）
//   full      = 走编排器全链路（意图分层 + 检索 + 规划 + 工具）—— 最准，但**非流式**且最贵
//   full_stream = 编排前段（语义层技能命中 + 检索装配）+ **工作台流式工具循环**回答 ——
//                 2026-10-03 实测：full 在长答问题上首字 = 完成 = 8.80s（全程无输出），
//                 plain 首字 2.61s / retrieval 2.94s ⇒ 于是补这一档，兼顾"编排前段"与首字延迟。
// 默认 plain：与"改这一行之前"的行为逐字一致；想要更准由用户自己按场景切换。

export type ChatMode = 'auto' | 'plain' | 'retrieval' | 'full' | 'full_stream'

export const CHAT_MODES: Record<ChatMode, { label: string; icon: string; hint: string }> = {
  auto: {
    label: '自动',
    icon: '🤖',
    hint: '按输入自动选档：问候/道谢/时间本地直答（0 调用）；任务型、长输入或含代码块升「完整·流式」；其余走「轻量」——选中哪档会用「自动档」事件如实告诉你',
  },
  plain: {
    label: '轻量',
    icon: '⚡',
    hint: '只用本会话历史（默认）：最快最省，但不会去查长期记忆/知识库；纯问候/道谢本地直答、不调用模型',
  },
  retrieval: {
    label: '检索',
    icon: '🔎',
    hint: '在轻量之上注入检索到的记忆/知识片段（约 +3k token/轮，仍是真流式）；纯问候/道谢同样本地直答',
  },
  full: {
    label: '完整',
    icon: '🧠',
    hint: '走编排器全链路：意图分层 + 检索 + 规划 + 工具。回答最完整，但非流式且最贵（可能多轮模型调用）',
  },
  full_stream: {
    label: '完整·流式',
    icon: '🧠⚡',
    hint: '编排前段（语义层技能命中 + 检索装配）+ 流式工具循环回答：兼顾"编排器前段"与逐字输出；不跑意图拒识/规划',
  },
}

// ─── 权限档位（对齐 DSH 的 sandbox/permission modes；随每次请求发给后端） ──
//   档位只改"这次对话里工具要不要一条条点审批"，不改任何能力本身：
//   read_only 只放行只读能力；workspace 让读写免审批、执行命令仍逐次确认；
//   auto 保持既有 L0–L3 分级（默认）；full 跳过全部审批（可信环境才用）。

export type PermissionMode = 'read_only' | 'workspace' | 'auto' | 'full'

export const PERMISSION_MODES: Record<PermissionMode, { label: string; icon: string; hint: string }> = {
  read_only: {
    label: '仅可查看',
    icon: '🔒',
    hint: '只放行只读能力（读文件/列目录/检索）。写盘与执行命令一律拒绝，最安全',
  },
  workspace: {
    label: '工作区修改',
    icon: '📁',
    hint: '读写工作区文件免审批；执行命令（shell 等）仍需逐次确认',
  },
  auto: {
    label: '自动审查',
    icon: '🤖',
    hint: '默认：按 L0–L3 分级与描述符/伦理规则逐条判定，该确认的才确认',
  },
  full: {
    label: '完全权限',
    icon: '⚡',
    hint: '跳过全部审批（含 L2/L3）。黑名单与受限会话判定仍生效；仅可信环境使用',
  },
}

// ─── 繁忙时的发送行为（对齐 DSH「settings.enter」，2026-12-13） ──────
// 语义：智能体正在跑的时候，**Enter 与发送按钮**按这里的模式走，**⌘/Ctrl+Enter 走另一个模式**。
//   排队（默认）：不打断本轮，消息进停靠栏，本轮结束后按顺序自动发出；
//   插话：立刻中止本轮并把这句送进去（已生成的内容保留在对话里）。
// 为什么默认排队：繁忙时最常用的动作是"补充说明"，而"打断"是不可逆的（丢掉半截回答），
// 所以把安全的那一个设为默认，把破坏性的那一个留给人主动按（⌘/Ctrl+Enter 或按钮）。
export type BusySendMode = 'queue' | 'steer'

/**
 * 解析一次发送的实际动作（纯函数，单测直接打这个）：
 *  · primary   = Enter / 发送按钮 ⇒ **排队**（安全、可逆）；
 *  · alternate = ⌘/Ctrl+Enter      ⇒ **插话**（中止本轮，破坏性）。
 * 空闲时调用方根本不会用它（两种模式都只是"立刻发送"）。
 *
 * 【2026-12-13 去掉模式开关】此前这里读用户偏好二选一（DSH 的 settings.enter 那一套）。
 * Owner 看到"排队卡片自己带编辑/删除/插话发送"之后说「繁忙时那个按钮可以不要了」——
 * 再留一个模式开关就是同一个决定的第二个入口，而且一旦把偏好切成"插话"，
 * 不熟悉的人回车就会打断正在跑的一轮（不可逆）。所以键位改成**固定语义**：
 * 排队永远在 Enter 上，插话必须显式按 ⌘/Ctrl+Enter（或点卡片里的「插话发送」）。
 */
export function resolveBusyAction(kind: 'primary' | 'alternate'): BusySendMode {
  return kind === 'alternate' ? 'steer' : 'queue'
}

export const BUSY_SEND_MODES: Record<BusySendMode, { label: string; icon: string; hint: string }> = {
  queue: {
    label: '排队发送',
    icon: '⏳',
    hint: '不打断本轮：消息进队列，本轮结束后按顺序自动发出（⌘/Ctrl+Enter 走另一模式）',
  },
  steer: {
    label: '插话发送',
    icon: '⚡',
    hint: '立刻中止本轮并发送（已生成的内容保留在对话里）；想等它说完就用排队发送',
  },
}

// ─── 颜色主题（5 套，取自 legacy CHAT_THEMES） ──────────────────

export type ChatThemeKey = 'midnight' | 'ocean' | 'forest' | 'warm' | 'purple'

export const CHAT_THEMES: Record<ChatThemeKey, {
  label: string
  icon: string
  vars: Record<string, string>
}> = {
  midnight: {
    label: '午夜',
    icon: '🌙',
    vars: {
      '--chat-user-bg': '#1f6feb30',
      '--chat-user-border': '#1f6feb50',
      '--chat-user-text': '#c9d1d9',
      '--chat-bot-bg': '#161b22',
      '--chat-bot-border': '#30363d',
      '--chat-bot-text': '#c9d1d9',
    },
  },
  ocean: {
    label: '海洋',
    icon: '🌊',
    vars: {
      '--chat-user-bg': '#0ea5e920',
      '--chat-user-border': '#0ea5e950',
      '--chat-user-text': '#e0f2fe',
      '--chat-bot-bg': '#0f172a',
      '--chat-bot-border': '#1e3a5f',
      '--chat-bot-text': '#e0f2fe',
    },
  },
  forest: {
    label: '森林',
    icon: '🌿',
    vars: {
      '--chat-user-bg': '#22c55e20',
      '--chat-user-border': '#22c55e40',
      '--chat-user-text': '#dcfce7',
      '--chat-bot-bg': '#052e16',
      '--chat-bot-border': '#166534',
      '--chat-bot-text': '#dcfce7',
    },
  },
  warm: {
    label: '暖阳',
    icon: '☀️',
    vars: {
      '--chat-user-bg': '#f9731620',
      '--chat-user-border': '#f9731640',
      '--chat-user-text': '#fff7ed',
      '--chat-bot-bg': '#1c1917',
      '--chat-bot-border': '#7c2d12',
      '--chat-bot-text': '#fff7ed',
    },
  },
  purple: {
    label: '紫韵',
    icon: '🔮',
    vars: {
      '--chat-user-bg': '#a855f720',
      '--chat-user-border': '#a855f740',
      '--chat-user-text': '#f3e8ff',
      '--chat-bot-bg': '#150e1f',
      '--chat-bot-border': '#4a245e',
      '--chat-bot-text': '#f3e8ff',
    },
  },
}

// ─── 浅色主题下的气泡配色（2026-11-28）─────────────────────────
// 【为什么单独一张表】气泡颜色是 chatStyleVars 生成的**内联 CSS 变量**，
// html.light 的 CSS 覆盖不到内联样式，所以浅色模式必须在 JS 侧换一套值。
// 口径：bot = 近白卡片 + 深字；user = 主题色 12%~16% 淡底 + 深字；边线同色系 30%。
export const LIGHT_CHAT_THEMES: Record<ChatThemeKey, {
  vars: Record<string, string>
}> = {
  midnight: {
    vars: {
      '--chat-user-bg': '#0f172a14',
      '--chat-user-border': '#0f172a33',
      '--chat-user-text': '#0f172a',
      '--chat-bot-bg': '#ffffff',
      '--chat-bot-border': '#cbd5e1',
      '--chat-bot-text': '#1e293b',
    },
  },
  ocean: {
    vars: {
      '--chat-user-bg': '#0ea5e91f',
      '--chat-user-border': '#0284c759',
      '--chat-user-text': '#0c4a6e',
      '--chat-bot-bg': '#f8fbff',
      '--chat-bot-border': '#bae6fd',
      '--chat-bot-text': '#0c4a6e',
    },
  },
  forest: {
    vars: {
      '--chat-user-bg': '#22c55e1f',
      '--chat-user-border': '#16a34a59',
      '--chat-user-text': '#14532d',
      '--chat-bot-bg': '#f7fdf9',
      '--chat-bot-border': '#bbf7d0',
      '--chat-bot-text': '#14532d',
    },
  },
  warm: {
    vars: {
      '--chat-user-bg': '#f973161f',
      '--chat-user-border': '#ea580c59',
      '--chat-user-text': '#7c2d12',
      '--chat-bot-bg': '#fffbf5',
      '--chat-bot-border': '#fed7aa',
      '--chat-bot-text': '#7c2d12',
    },
  },
  purple: {
    vars: {
      '--chat-user-bg': '#a855f71f',
      '--chat-user-border': '#7c3aed59',
      '--chat-user-text': '#4c1d95',
      '--chat-bot-bg': '#fcfaff',
      '--chat-bot-border': '#e9d5ff',
      '--chat-bot-text': '#4c1d95',
    },
  },
}

// ─── 气泡样式 / 字号（legacy 同款三档） ────────────────────────

export type ChatBubbleKey = 'rounded' | 'modern' | 'minimal'

export const CHAT_BUBBLE_STYLES: Record<ChatBubbleKey, {
  label: string
  vars: Record<string, string>
}> = {
  rounded: {
    label: '圆润',
    vars: {
      '--chat-bubble-radius': '14px',
      '--chat-bubble-radius-user': '14px 14px 4px 14px',
      '--chat-bubble-radius-bot': '14px 14px 14px 4px',
    },
  },
  modern: {
    label: '现代',
    vars: {
      '--chat-bubble-radius': '10px',
      '--chat-bubble-radius-user': '10px 10px 2px 10px',
      '--chat-bubble-radius-bot': '10px 10px 10px 2px',
    },
  },
  minimal: {
    label: '简约',
    vars: {
      '--chat-bubble-radius': '6px',
      '--chat-bubble-radius-user': '6px',
      '--chat-bubble-radius-bot': '6px',
    },
  },
}

// ─── 工作细节（对齐 DSH「工作细节」：四档密度 + 折叠时机 + 折叠保留） ─────
// 【四档到底差在哪】不是"显示多少文字"，而是三个能力位的组合（与 DSH 同构）：
//   foldCompletedTurns  完成的轮次是否把过程收成一行；
//   liveDetail          折叠行是否带"最后动作/首行推理"这类可扫读的细节；
//   historyOnly         是否只折叠历史轮次（当前/新产生的轮次保持展开）。
// 旧的两个显隐开关（showThinking / showToolCalls）保留为**总闸**：关掉＝整块不渲染，
// 与档位正交（档位管"怎么收"，总闸管"要不要"）。

export type TranscriptViewMode = 'compact' | 'standard' | 'detailed' | 'verbose'

export const TRANSCRIPT_VIEW_MODES: Record<TranscriptViewMode, { label: string; hint: string }> = {
  compact: {
    label: '紧凑',
    hint: '完成的轮次把过程收成一行（只留步数）；点一下可展开。最省版面',
  },
  standard: {
    label: '标准',
    hint: '同紧凑，但折叠行带最后动作/首行推理，扫一眼就知道刚做了什么',
  },
  detailed: {
    label: '详细',
    hint: '只有历史轮次折叠；本次会话新产生的轮次保持展开（默认，最接近改版前）',
  },
  verbose: {
    label: '冗长',
    hint: '永不自动折叠：思考与工具逐条展开（与改版前完全一致）',
  },
}

export type CollapseTiming = 'completion' | 'next-input'

export const COLLAPSE_TIMINGS: Record<CollapseTiming, { label: string; hint: string }> = {
  completion: { label: '完成即折叠', hint: '这一轮一结束就收起来（默认）' },
  'next-input': { label: '下次输入时折叠', hint: '完成后先留着看，等你发下一条消息再收起' },
}

export type FoldedReplies = 'all' | 'final'

export const FOLDED_REPLIES: Record<FoldedReplies, { label: string; hint: string }> = {
  all: { label: '全部回复', hint: '折叠只收过程，回复一条不少（默认）' },
  final: { label: '仅最终回复', hint: '折叠时连同一轮里的中间回复一起收起，只留最后一条' },
}

export type ChatFontKey = 'small' | 'normal' | 'large'

export const CHAT_FONT_SIZES: Record<ChatFontKey, { label: string; value: string }> = {
  small: { label: '小', value: '13px' },
  normal: { label: '中', value: '14px' },
  large: { label: '大', value: '16px' },
}

// ─── Store ────────────────────────────────────────────────────

interface ChatPrefsState {
  /** 显示思考过程（💭 Thought） */
  showThinking: boolean
  /** 显示工具调用步骤（🔧 工具） */
  showToolCalls: boolean
  /** 对话输出格式 */
  format: ChatFormat
  /** 对话模式（决定后端跑哪条链路；见 CHAT_MODES 的说明） */
  mode: ChatMode
  /** 权限档位（决定工具要不要逐条审批；随请求体 permission_mode 发给后端） */
  permissionMode: PermissionMode
  // 【2026-12-13 移除】繁忙时不再有"模式偏好"：Enter 固定排队、⌘/Ctrl+Enter 固定插话
  //   （见 resolveBusyAction 的说明）。旧 localStorage 里残留的 busySend 键会在读档时被忽略。
  /** 工作细节密度（四档；见 TRANSCRIPT_VIEW_MODES） */
  transcriptView: TranscriptViewMode
  /** 折叠时机（完成即折叠 / 下次输入时折叠） */
  collapseTiming: CollapseTiming
  /** 折叠时保留哪些回复（全部 / 仅最终） */
  foldedReplies: FoldedReplies
  theme: ChatThemeKey
  bubbleStyle: ChatBubbleKey
  fontSize: ChatFontKey

  toggleDisplay: (key: 'thinking' | 'toolcalls') => void
  setDisplay: (key: 'thinking' | 'toolcalls', value: boolean) => void
  setStyle: (patch: Partial<Pick<ChatPrefsState, 'format' | 'theme' | 'bubbleStyle' | 'fontSize'>>) => void
  setMode: (mode: ChatMode) => void
  setPermissionMode: (mode: PermissionMode) => void
  setTranscriptView: (mode: TranscriptViewMode) => void
  setCollapseTiming: (timing: CollapseTiming) => void
  setFoldedReplies: (replies: FoldedReplies) => void
  resetStyle: () => void
}

export const DEFAULT_STYLE = {
  format: 'bubble' as ChatFormat,
  // 默认轻量：与引入本开关之前的行为**逐字一致**（升级不该悄悄改变已有用户的对话成本）
  mode: 'plain' as ChatMode,
  // 默认自动审查：与"加这个档位之前"的行为一致（该确认的才确认）
  permissionMode: 'auto' as PermissionMode,
  // 默认「详细」：只有历史轮次折叠，新产生的轮次保持展开 —— 与改版前最接近
  transcriptView: 'detailed' as TranscriptViewMode,
  collapseTiming: 'completion' as CollapseTiming,
  foldedReplies: 'all' as FoldedReplies,
  theme: 'midnight' as ChatThemeKey,
  bubbleStyle: 'rounded' as ChatBubbleKey,
  fontSize: 'normal' as ChatFontKey,
}

/** 持久化键（带版本，升级结构时变更） */
export const CHAT_PREFS_STORAGE_KEY = 'yunshu:chat:prefs:v1'

export const useChatPrefsStore = create<ChatPrefsState>()(
  persist(
    (set) => ({
      // 与 legacy 默认一致：思考/工具默认显示
      showThinking: true,
      showToolCalls: true,
      ...DEFAULT_STYLE,

      toggleDisplay: (key) =>
        set((s) => (key === 'thinking' ? { showThinking: !s.showThinking } : { showToolCalls: !s.showToolCalls })),
      setDisplay: (key, value) =>
        set(key === 'thinking' ? { showThinking: value } : { showToolCalls: value }),
      setStyle: (patch) => set(patch),
      setMode: (mode) => set({ mode }),
      setPermissionMode: (mode) => set({ permissionMode: mode }),
      setTranscriptView: (mode) => set({ transcriptView: mode }),
      setCollapseTiming: (timing) => set({ collapseTiming: timing }),
      setFoldedReplies: (replies) => set({ foldedReplies: replies }),
      resetStyle: () => set({ ...DEFAULT_STYLE }),
    }),
    {
      name: CHAT_PREFS_STORAGE_KEY,
      version: 1,
      storage: createJSONStorage(() => localStorage),
      partialize: (s) => ({
        showThinking: s.showThinking,
        showToolCalls: s.showToolCalls,
        format: s.format,
        mode: s.mode,
        permissionMode: s.permissionMode,
        transcriptView: s.transcriptView,
        collapseTiming: s.collapseTiming,
        foldedReplies: s.foldedReplies,
        theme: s.theme,
        bubbleStyle: s.bubbleStyle,
        fontSize: s.fontSize,
      }),
    },
  ),
)

/**
 * 由偏好折算容器 CSS 变量（主题 + 气泡 + 字号），供消息列表容器直接铺开。
 * @param prefs - 对话主题/气泡/字号
 * @param resolved - 当前生效的界面主题；light 时换浅色气泡配色
 */
export function chatStyleVars(
  prefs: Pick<ChatPrefsState, 'theme' | 'bubbleStyle' | 'fontSize'>,
  resolved: 'light' | 'dark' = 'dark',
): Record<string, string> {
  const themeVars = resolved === 'light'
    ? (LIGHT_CHAT_THEMES[prefs.theme]?.vars ?? LIGHT_CHAT_THEMES.midnight.vars)
    : (CHAT_THEMES[prefs.theme]?.vars ?? CHAT_THEMES.midnight.vars)
  return {
    ...themeVars,
    ...(CHAT_BUBBLE_STYLES[prefs.bubbleStyle]?.vars ?? CHAT_BUBBLE_STYLES.rounded.vars),
    '--chat-fs': CHAT_FONT_SIZES[prefs.fontSize]?.value ?? '14px',
  }
}
