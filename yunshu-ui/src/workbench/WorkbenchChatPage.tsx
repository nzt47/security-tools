/**
 * WorkbenchChatPage —— 统一工作台"会话任务"页（仿 DSH 会话界面）
 * ------------------------------------------------
 * 双栏布局：
 *  - 左侧 SessionRail：会话列表（新建/搜索/切换/重命名/删除/任务工作空间入口），
 *    选中态 + 相对时间 + 消息数，与后端 /api/sessions 双向同步；
 *  - 右侧对话区：当前会话标题 + ChatPanel（真实 SSE 流式）+ ContextManagerBar；
 *  - 抽屉：HistoryDrawer（历史问话）、WorkspaceDrawer（任务工作空间）。
 *
 * 会话持久化链路（2026-09-07 修复）：
 *  1) 页面激活会话时 store.activeSessionId 同步 → sendMessage 携带 session_id
 *     → 后端 /api/chat/stream 按会话落盘（此前不落盘，刷新即丢）；
 *  2) 流结束后刷新会话列表（标题自动命名/消息数/活跃时间回显）；
 *  3) 当前会话 ID 记忆在 localStorage，重开页面自动恢复；
 *  4) 新建/删除会话直接调后端 API，删除当前会话后自动落到最近会话或新建。
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import { AnimatePresence } from 'framer-motion'
import { Lightbulb, ListChecks, MessageSquare, RotateCcw, Share2, X } from 'lucide-react'
import { Badge, Button } from '@/components/ui'
import { ChatPanel } from '../components/workbench/panels/ChatPanel'
import { ContextManagerBar } from '../components/workbench/panels/ContextManagerBar'
import { HistoryDrawer } from '../components/workbench/panels/HistoryDrawer'
// 2026-10-18：会话交接文档（POST /api/handoff）—— generate_handoff 的唯一 HTTP 入口。
// 放在**真正被路由的**会话页（本页），不是 pages/hub/session（那个组件没有被任何导航指向）。
import HandoffPanel from './panels/HandoffPanel'
import { SubagentMenu } from '../components/workbench/chat/SubagentMenu'
import { SessionAgentMenu } from '../components/workbench/chat/SessionAgentMenu'
import { SessionLineMenu } from '../components/workbench/chat/SessionLineMenu'
import { BackgroundTasksMenu } from '../components/workbench/chat/BackgroundTasksMenu'
import { InterruptedTurnsCard } from '../components/workbench/chat/InterruptedTurnsCard'
import { SessionMoreMenu } from '../components/workbench/chat/SessionMoreMenu'
import { SessionRail } from '../components/workbench/sessions/SessionRail'
import { ShareSessionDialog } from '../components/workbench/panels/ShareSessionDialog'
import { WorkspaceDrawer } from '../components/workbench/sessions/WorkspaceDrawer'
import {
  pickSessionId,
  projectApi,
  sessionApi,
  type Project,
  type SessionGroup,
  type SessionMeta,
} from '../lib/sessionApi'
import { ApiError } from '../lib/apiClient'
import { useLayoutStore } from '../stores/useLayoutStore'
import GenerateRequirementModal from '@/pages/hub/memory/generate-requirement-modal'

/** 最近一次使用的会话（localStorage 记忆，重开页面恢复） */
const LAST_SESSION_KEY = 'yunshu.session.last'

/** 【2026-12-27 #149】自动工作模式换会话后的续跑提示（普通用户消息；后端继续自动驱动） */
const AUTO_ROLLOVER_PROMPT =
  '【自动模式 · 续跑】已自动换到新会话（交接文档见上）。请继续按交接文档与 todo 清单推进未完成的任务；' +
  '无需等待用户确认；遇需要决策确认的节点自主判断并说明理由；有新任务列入清单；' +
  '全部完成后说明「自动模式任务全部完成」。'

/** 把 API 错误转成可读提示：401（FLASK_API_TOKEN 保护）给出重试指引 */
function toHumanError(e: unknown): string {
  if (e instanceof ApiError && e.status === 401) {
    return '写操作需要有效的 API 令牌（401）：请重试，并在弹出的令牌输入框中填入 .env 的 FLASK_API_TOKEN'
  }
  return e instanceof Error ? e.message : String(e)
}

function getLastUsedSession(): string | null {
  try {
    return localStorage.getItem(LAST_SESSION_KEY)
  } catch {
    return null
  }
}

function setLastUsedSession(id: string | null) {
  try {
    if (id) localStorage.setItem(LAST_SESSION_KEY, id)
    else localStorage.removeItem(LAST_SESSION_KEY)
  } catch {
    /* localStorage 不可用时静默 */
  }
}

export default function WorkbenchChatPage() {
  const clearConversation = useLayoutStore((s) => s.clearConversation)
  const loadSessionHistory = useLayoutStore((s) => s.loadSessionHistory)
  const setActiveSession = useLayoutStore((s) => s.setActiveSession)
  const messageCount = useLayoutStore((s) => s.messages.length)
  const streaming = useLayoutStore((s) => s.streaming)
  const rolloverNotice = useLayoutStore((s) => s.rolloverNotice)
  const setRolloverNotice = useLayoutStore((s) => s.setRolloverNotice)
  const setRolloverBlock = useLayoutStore((s) => s.setRolloverBlock)

  const [sessions, setSessions] = useState<SessionMeta[]>([])
  const [sessionId, setSessionId] = useState('')
  const [groups, setGroups] = useState<SessionGroup[]>([])
  const [membership, setMembership] = useState<Record<string, string>>({})
  const [projects, setProjects] = useState<Project[]>([])
  /** 当前项目；null =「未归属项目」视图（只显示无项目会话与无项目分组） */
  const [activeProjectId, setActiveProjectId] = useState<string | null>(null)
  const [listBusy, setListBusy] = useState(true)
  const [listError, setListError] = useState<string | null>(null)
  // 轮次 / 历史问话：入口在对话工具条（ChatPanel），面板在本页渲染 ⇒ 走 layout store
  const turnHistoryOpen = useLayoutStore((s) => s.turnHistoryOpen)
  const setTurnHistoryOpen = useLayoutStore((s) => s.setTurnHistoryOpen)
  /** 交接文档面板（就地展开，不新开抽屉：它只产出一份 Markdown，不需要遮蔽对话） */
  const [handoffOpen, setHandoffOpen] = useState(false)
  // E4-5 第六批：会话分享（只读链接；默认关，关时对话框如实提示未启用）
  const [shareOpen, setShareOpen] = useState(false)
  const [wsSession, setWsSession] = useState<SessionMeta | null>(null)
  const [skillGenOpen, setSkillGenOpen] = useState(false)
  const [genIntent, setGenIntent] = useState<string>('')
  const [ctx, setCtx] = useState<{ x: number; y: number; text: string } | null>(null)
  const errorTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const streamRefreshSkippedFirst = useRef(true)

  // 快捷入口预填：最近一条用户消息作为“对话要求”
  const lastUserMsg = useLayoutStore((s) => {
    const msgs = (s.messages ?? []) as { role?: string; content?: string }[]
    for (let i = msgs.length - 1; i >= 0; i -= 1) {
      if (msgs[i]?.role === 'user') return msgs[i]?.content ?? ''
    }
    return ''
  })

  useEffect(() => () => {
    if (errorTimer.current) clearTimeout(errorTimer.current)
  }, [])

  /** 瞬态错误提示（显示在会话栏顶部，3 秒后消失） */
  const flashError = useCallback((msg: string) => {
    setListError(msg)
    if (errorTimer.current) clearTimeout(errorTimer.current)
    errorTimer.current = setTimeout(() => setListError(null), 3200)
  }, [])

  /**
   * 拉取当前项目下的分组 + 归属表（分组数据非关键，失败静默，下次窗口再同步）。
   * projectId=null 时后端不筛项目，由前端只保留「无项目」分组。
   */
  const syncGroupsState = useCallback(async (projectId: string | null) => {
    try {
      const resp = await sessionApi.groups(projectId)
      const all = Array.isArray(resp.groups) ? resp.groups : []
      setGroups(projectId ? all : all.filter((g) => !g.project_id))
      setMembership(
        resp.membership && typeof resp.membership === 'object' ? resp.membership : {},
      )
    } catch {
      /* 静默 */
    }
  }, [])

  /** 拉取项目列表（项目选择条；失败静默，新建项目时会重试） */
  const syncProjects = useCallback(async () => {
    try {
      const resp = await projectApi.list()
      setProjects(Array.isArray(resp?.projects) ? resp.projects : [])
    } catch {
      /* 静默 */
    }
  }, [])

  /**
   * 激活会话：本地选中态 + store 归属（决定消息落盘会话）+ 后端当前态同步 +
   * 清空并加载该会话历史。会话不同时触发加载；相同 id 仅幂等刷新归属。
   */
  const activateSession = useCallback(
    (id: string, opts?: { reload?: boolean }) => {
      if (!id) return Promise.resolve()
      const changed = id !== useLayoutStore.getState().activeSessionId
      setSessionId(id)
      setActiveSession(id)
      setLastUsedSession(id)
      setTurnHistoryOpen(false)
      if (changed || opts?.reload) {
        clearConversation()
        const loaded = loadSessionHistory(id)
        void sessionApi.setCurrent(id).catch(() => {})
        return loaded
      }
      return Promise.resolve()
    },
    [clearConversation, loadSessionHistory, setActiveSession],
  )

  // 挂载：加载会话列表并恢复上次会话（无会话时自动新建一个）
  useEffect(() => {
    let cancelled = false
    const boot = async () => {
      setListBusy(true)
      try {
        const resp = await sessionApi.list()
        if (cancelled) return
        const list = Array.isArray(resp.sessions) ? resp.sessions : []
        setSessions(list)
        setListError(null)
        let target = pickSessionId(resp.current_id, list, getLastUsedSession())
        if (!target) {
          // 后端启动通常会保证至少一个会话；极端空库下自动新建，保证可直接对话
          try {
            const created = await sessionApi.create('新会话')
            if (cancelled) return
            setSessions([created])
            target = created.id
          } catch {
            /* 保持空列表，用户可手动新建 */
          }
        }
        if (cancelled) return
        if (target) {
          setSessionId(target)
          setActiveSession(target)
          setLastUsedSession(target)
          // 【2026-10-13 修「切到别的面板就断会话」】挂载时**不能无条件清空/重载**：
          //   流跑在 useLayoutStore 里（模块级 AbortController），**不随本组件卸载中止**；
          //   但 clearConversation() 会把流式中那条 assistant 消息从 store 抹掉，之后
          //   每个 chunk 都 append 到不存在的消息 id 上被静默丢弃 ⇒ 用户从别的面板切回来
          //   看到的就是"回答断在这儿了"。
          //   判据：正在流式 **且** 目标会话就是当前会话（= 典型的重挂载，而不是真的切会话）。
          //   真切会话（target 变了）仍然清空重载：那是语义上另一段对话。
          const _st = useLayoutStore.getState()
          if (_st.streaming && target === _st.activeSessionId) {
            // 保持 store 里的实时消息与流式归属，什么都不做
          } else {
            clearConversation()
            void loadSessionHistory(target)
          }
          void sessionApi.setCurrent(target).catch(() => {})
        } else {
          setActiveSession(null)
        }
        void syncProjects()
      } catch (e) {
        if (!cancelled) setListError(e instanceof Error ? e.message : '会话列表加载失败')
      } finally {
        if (!cancelled) setListBusy(false)
      }
    }
    void boot()
    return () => {
      cancelled = true
    }
  }, [clearConversation, loadSessionHistory, setActiveSession, syncProjects])

  // 项目切换：重新拉取该项目的分组（「未归属项目」只保留无项目分组）
  useEffect(() => {
    void syncGroupsState(activeProjectId)
  }, [activeProjectId, syncGroupsState])

  // 流结束（流式 → 空闲）后刷新会话列表：标题自动命名 / 消息数 / 活跃时间回显
  useEffect(() => {
    if (streamRefreshSkippedFirst.current) {
      streamRefreshSkippedFirst.current = false
      return
    }
    if (streaming) return
    let cancelled = false
    const sync = async () => {
      try {
        const resp = await sessionApi.list()
        if (!cancelled) setSessions(Array.isArray(resp.sessions) ? resp.sessions : [])
      } catch {
        /* 静默：下次发送/操作会再刷新 */
      }
    }
    void sync()
    return () => {
      cancelled = true
    }
  }, [streaming])

  // 【2026-12-29】旧会话锁定：当前会话的续接会话已有内容时，store 记录原因 ⇒ ChatPanel 禁用输入并提示。
  useEffect(() => {
    const active = sessions.find((s) => s.id === sessionId)
    const msg = active?.rollover_blocked
      ? (active.rollover_block_message
        || `本会话已换到续会话${active.rollover_target_title ? `「${active.rollover_target_title}」` : ''}，且续会话已有新内容；当前会话已锁定，请到续会话继续。`)
      : null
    setRolloverBlock(msg)
  }, [sessions, sessionId, setRolloverBlock])

  // 【2026-12-29】窗口回到前台时刷新会话列表：别的窗口在续接会话里发过消息后，旧会话能及时看到锁定状态。
  useEffect(() => {
    const sync = () => {
      sessionApi.list().then((resp) => {
        setSessions(Array.isArray(resp.sessions) ? resp.sessions : [])
      }).catch(() => { /* 静默：下次操作/轮询再刷新 */ })
    }
    window.addEventListener('focus', sync)
    return () => window.removeEventListener('focus', sync)
  }, [])
  // L3 换会话（2026-12-19）：SSE rollover → 流结束后自动切到续接会话（后端已建会话 + 注入交接）。
  // 必须等 streaming=false 再切：提前 clearConversation 会把正在收尾的流打断。
  useEffect(() => {
    if (!rolloverNotice || !rolloverNotice.to_session_id) return
    if (streaming) return
    const to = rolloverNotice.to_session_id
    // 【2026-12-27 #149】换会话前记住是否处于自动工作模式（新会话会继承自动模式）
    const wasAuto = useLayoutStore.getState().workMode?.mode === 'auto'
    setRolloverNotice(null)
    void (async () => {
      try {
        const resp = await sessionApi.list()
        setSessions(Array.isArray(resp.sessions) ? resp.sessions : [])
      } catch {
        /* 静默：列表还会随 streaming 变化再刷一次 */
      }
      await activateSession(to, { reload: true })
      // 自动工作模式：切到新会话并等历史（交接文档）加载完后，自动发一条续跑提示，流程不断
      if (wasAuto) {
        try {
          await useLayoutStore.getState().sendMessage(AUTO_ROLLOVER_PROMPT)
        } catch {
          /* 发不出去就停在新会话，用户可手动继续 */
        }
      }
    })()
  }, [rolloverNotice, streaming, activateSession, setRolloverNotice])

  // ── 会话操作 ──────────────────────────────────────────────

  const handleCreateSession = useCallback(async () => {
    try {
      // 新会话沿用当前项目（「未归属项目」时不带 project_id）
      const created = await sessionApi.create('新会话', activeProjectId)
      const normalized = { ...created, project_id: created.project_id ?? activeProjectId }
      setSessions((prev) => [normalized, ...prev.filter((s) => s.id !== normalized.id)])
      activateSession(normalized.id)
      void syncGroupsState(activeProjectId)
    } catch (e) {
      flashError(toHumanError(e))
    }
  }, [activateSession, activeProjectId, flashError, syncGroupsState])

  /** 导入会话完成（E4-5 第四批）：刷新列表并切到第一个新会话。
   *  导入的会话未归属项目 ⇒ 先把视图切回「未归属项目」，否则新会话会被项目筛选挡住。 */
  const handleImportedSessions = useCallback(
    async (ids: string[]) => {
      try {
        const resp = await sessionApi.list()
        setSessions(Array.isArray(resp.sessions) ? resp.sessions : [])
      } catch {
        /* 静默：下次发送/操作会再刷新 */
      }
      if (!ids.length) return
      if (activeProjectId !== null) setActiveProjectId(null)
      void syncGroupsState(null)
      activateSession(ids[0], { reload: true })
    },
    [activateSession, activeProjectId, syncGroupsState],
  )

  const handleRenameSession = useCallback(
    async (id: string, title: string) => {
      try {
        await sessionApi.rename(id, title)
      } catch (e) {
        flashError(toHumanError(e))
        return
      }
      setSessions((prev) => prev.map((s) => (s.id === id ? { ...s, title } : s)))
    },
    [flashError],
  )

  const handleDeleteSession = useCallback(
    async (id: string) => {
      if (wsSession?.id === id) setWsSession(null)
      if (id === useLayoutStore.getState().activeSessionId) {
        clearConversation()
        setActiveSession(null)
      }
      try {
        await sessionApi.remove(id)
      } catch (e) {
        flashError(toHumanError(e))
        if (id === useLayoutStore.getState().activeSessionId) setActiveSession(id)
        return
      }
      const remaining = sessions.filter((s) => s.id !== id)
      setSessions(remaining)
      // 后端已清理该会话的分组归属，同步本地 membership
      void syncGroupsState(activeProjectId)
      if (id === sessionId) {
        setSessionId('')
        const next = remaining[0]?.id ?? null
        if (next) {
          activateSession(next)
        } else {
          // 全部删光 → 自动新建一个空白会话（保持可对话）
          try {
            const created = await sessionApi.create('新会话', activeProjectId)
            setSessions([{ ...created, project_id: created.project_id ?? activeProjectId }])
            activateSession(created.id)
          } catch (e2) {
            flashError(toHumanError(e2))
          }
        }
      }
    },
    [
      activateSession,
      activeProjectId,
      clearConversation,
      flashError,
      sessionId,
      sessions,
      setActiveSession,
      syncGroupsState,
      wsSession,
    ],
  )

  const handleOpenWorkspace = useCallback(
    (id: string) => {
      const target = sessions.find((s) => s.id === id) ?? null
      setWsSession(target)
    },
    [sessions],
  )

  const handleClearConversation = useCallback(async () => {
    const id = useLayoutStore.getState().activeSessionId
    if (!id) return
    try {
      await sessionApi.clearMessages(id)
    } catch (e) {
      flashError(toHumanError(e))
      return
    }
    clearConversation()
  }, [clearConversation, flashError])

  // ── 分组操作 ──────────────────────────────────────────────

  const handleCreateGroup = useCallback(
    async (name: string) => {
      try {
        // 分组归属当前项目（「未归属项目」时建的是无项目分组）
        const g = await sessionApi.createGroup(name, activeProjectId)
        const normalized = { ...g, project_id: g.project_id ?? activeProjectId }
        setGroups((prev) => (prev.some((x) => x.id === normalized.id) ? prev : [...prev, normalized]))
      } catch (e) {
        flashError(toHumanError(e))
      }
    },
    [activeProjectId, flashError],
  )

  const handleRenameGroup = useCallback(
    async (id: string, name: string) => {
      try {
        await sessionApi.renameGroup(id, name)
      } catch (e) {
        flashError(toHumanError(e))
        return
      }
      setGroups((prev) => prev.map((g) => (g.id === id ? { ...g, name } : g)))
    },
    [flashError],
  )

  const handleDeleteGroup = useCallback(
    async (id: string) => {
      try {
        await sessionApi.deleteGroup(id)
      } catch (e) {
        flashError(toHumanError(e))
        return
      }
      setGroups((prev) => prev.filter((g) => g.id !== id))
      setMembership((prev) => {
        const next = { ...prev }
        for (const [sid, gid] of Object.entries(next)) {
          if (gid === id) delete next[sid]
        }
        return next
      })
    },
    [flashError],
  )

  const handleAssignGroup = useCallback(
    async (sessionId: string, groupId: string | null) => {
      try {
        await sessionApi.assignSessionGroup(sessionId, groupId)
      } catch (e) {
        flashError(toHumanError(e))
        return
      }
      setMembership((prev) => {
        const next = { ...prev }
        if (groupId) next[sessionId] = groupId
        else delete next[sessionId]
        return next
      })
    },
    [flashError],
  )

  // ── 项目操作 ──────────────────────────────────────────────

  /** 切换当前项目（分组随 activeProjectId effect 重新拉取） */
  const handleSelectProject = useCallback((projectId: string | null) => {
    setActiveProjectId(projectId)
  }, [])

  /** 新建项目（失败抛出交给弹窗上屏；成功后刷新列表并回传给弹窗选中） */
  const handleCreateProject = useCallback(
    async (input: { name: string; path: string; create: boolean }) => {
      const created = await projectApi.create(input.name, input.path, input.create)
      setProjects((prev) =>
        prev.some((p) => p.id === created.id)
          ? prev.map((p) => (p.id === created.id ? created : p))
          : [...prev, created],
      )
      return created
    },
    [],
  )

  /** 把已有会话移到项目（projectId=null → 未归属项目） */
  const handleMoveSessionProject = useCallback(
    async (id: string, projectId: string | null) => {
      try {
        await sessionApi.setProject(id, projectId)
      } catch (e) {
        flashError(toHumanError(e))
        return
      }
      setSessions((prev) => prev.map((s) => (s.id === id ? { ...s, project_id: projectId } : s)))
    },
    [flashError],
  )

  /** 会话智能体切换成功 → 同步会话列表本地状态（与后端 GET /api/sessions 对齐） */
  const handleAgentChange = useCallback(
    (agent: string | null) => {
      setSessions((prev) => prev.map((s) => (s.id === sessionId ? { ...s, agent } : s)))
    },
    [sessionId],
  )

  /** 会话主线切换成功 → 同步会话列表本地状态（与 GET /api/sessions 对齐） */
  const handleLineChange = useCallback(
    (line: string | null) => {
      setSessions((prev) => prev.map((s) => (s.id === sessionId ? { ...s, line } : s)))
    },
    [sessionId],
  )

  // 右键选中文本 → 「生成技能要求」
  const openFromSelection = () => {
    if (!ctx) return
    setGenIntent(ctx.text.slice(0, 2000))
    setCtx(null)
    setSkillGenOpen(true)
  }
  useEffect(() => {
    if (!ctx) return
    const close = () => setCtx(null)
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setCtx(null)
    }
    window.addEventListener('mousedown', close)
    window.addEventListener('scroll', close, true)
    window.addEventListener('keydown', onKey)
    return () => {
      window.removeEventListener('mousedown', close)
      window.removeEventListener('scroll', close, true)
      window.removeEventListener('keydown', onKey)
    }
  }, [ctx])

  const activeSession = sessions.find((s) => s.id === sessionId) ?? null
  const activeTitle = activeSession?.title ?? (sessionId ? '…' : '未选择会话')

  return (
    <div
      className="relative flex h-full min-h-0 overflow-hidden"
      onContextMenu={(e) => {
        const sel = window.getSelection()?.toString().trim()
        if (sel) {
          e.preventDefault()
          setCtx({ x: e.clientX, y: e.clientY, text: sel })
        }
      }}
    >
      {/* ═══ 左栏：会话列表（仿 DSH，支持分组）═══ */}
      <SessionRail
        sessions={sessions}
        activeId={sessionId || null}
        groups={groups}
        membership={membership}
        busy={listBusy}
        error={listError}
        onSelect={(id) => activateSession(id)}
        onCreate={() => void handleCreateSession()}
        onRename={(id, title) => void handleRenameSession(id, title)}
        onDelete={(id) => void handleDeleteSession(id)}
        onOpenWorkspace={handleOpenWorkspace}
        onCreateGroup={(name) => void handleCreateGroup(name)}
        onRenameGroup={(id, name) => void handleRenameGroup(id, name)}
        onDeleteGroup={(id) => void handleDeleteGroup(id)}
        onAssignGroup={(sid, gid) => void handleAssignGroup(sid, gid)}
        projects={projects}
        activeProjectId={activeProjectId}
        onSelectProject={handleSelectProject}
        onCreateProject={handleCreateProject}
        onMoveProject={(sid, pid) => void handleMoveSessionProject(sid, pid)}
        onImported={(ids) => void handleImportedSessions(ids)}
      />

      {/* ═══ 右栏：对话区 ═══ */}
      <div className="flex h-full min-h-0 min-w-0 flex-1 flex-col">
        {/* 页头：当前会话标题 + 操作
            2026-11-15 B 步：右侧留 32px（pr-8）—— 面板右上角悬浮 ⋮ 菜单只有 20px 宽，
            不留白的话会压住「交接文档」那颗按钮的右半。 */}
        <div className="wb-strip justify-between gap-3 border-b border-slate-800 bg-slate-900/40 pl-4 pr-8">
          <div className="flex min-w-0 items-center gap-2">
            <MessageSquare size={13} className="shrink-0 text-cyan-400" />
            <span className="min-w-0 max-w-[260px] truncate text-body font-medium text-slate-200" title={activeTitle}>
              {activeTitle}
            </span>
            <Badge tone="neutral" size="sm" className="shrink-0">
              SSE 流式
            </Badge>
          </div>
          <div className="flex shrink-0 items-center gap-1.5">
            {/* 本会话智能体：选母体或某个分身承接这段对话（写入 session.agent） */}
            <SessionAgentMenu
              sessionId={sessionId || null}
              agent={activeSession?.agent ?? null}
              onChanged={handleAgentChange}
            />
            {/* 本会话主线：只影响装配（prompt/工具/记忆/窗口），不是换身份；空会话才可改 */}
            <SessionLineMenu
              sessionId={sessionId || null}
              line={activeSession?.line ?? null}
              messageCount={activeSession?.message_count ?? 0}
              onChanged={handleLineChange}
            />
            {/* 子代理：展示并选择当前任务委托的子代理 */}
            <SubagentMenu defaultTask={lastUserMsg} />
            {/* 后台任务：查看/管理系统后台运行的任务 */}
            <BackgroundTasksMenu />
            {/* 【2027-01-02 Owner 问「会话任务管理重构没有前端 UI 吗」】任务台账在 操作（可改）→
                任务台账；从会话页也留一个直达入口，免得在导航里找不着。 */}
            <Button
              type="button"
              // 【2027-01-02 生产事故】不能静态 import navStore：hubNav.tsx 静态 import 本页，
              // navStore 又 import hubNav ⇒ 循环依赖让 navStore 的 DEFAULT_NAV_KEY 在入口求值成
              // undefined，ContentPanel 的 activeKey.startsWith 崩溃、整页空白（Vitest 因 ESM
              // 求值顺序没复现，只有打包产物暴露）。改成点击时动态取 store。
              onClick={() => {
                void import('./navStore').then((m) => {
                  m.useWorkbenchNav.getState().setActiveKey('governance/session-tasks')
                })
              }}
              data-testid="session-tasks-ledger-open"
              variant="accent"
              size="toolbar"
              hint="任务台账：本会话与全部会话的排队 / 运行 / 阻塞 / 失败任务，可取消、恢复与人工裁决"
            >
              <ListChecks size={11} />
              任务台账
            </Button>
            {/* 低频入口收进「更多」（2026-11-30）：工作空间 / 技能要求 / 交接文档 */}
            <SessionMoreMenu
              sessionId={sessionId}
              onOpenWorkspace={() => { if (sessionId) handleOpenWorkspace(sessionId) }}
              onOpenSkillGen={() => { setGenIntent(''); setSkillGenOpen(true) }}
              onToggleHandoff={() => setHandoffOpen((v) => !v)}
              handoffOpen={handoffOpen}
            />
            <Button
              type="button"
              onClick={() => setShareOpen(true)}
              title="分享这个会话：只读链接（免登录、可随时撤销、默认 24h 过期）"
              aria-expanded={shareOpen}
              data-testid="session-share-open"
              variant="accent"
              size="toolbar"
              disabled={!sessionId}
            >
              <Share2 size={11} />
              分享
            </Button>
          </div>
        </div>

        {/* P3 P1：上次中断的会话回合「待决定」卡片（默认关；无候选时静默隐藏） */}
        <InterruptedTurnsCard
          activeSessionId={sessionId}
          onResumed={(sid) => activateSession(sid, { reload: true })}
          onRefresh={(sid) => { void loadSessionHistory(sid, { force: true }) }}
        />

        {/* 流式聊天主体 */}
        <div className="min-h-0 flex-1">
          <ChatPanel />
        </div>

        {/* 上下文管理器（从 legacy 对话移植） */}
        <ContextManagerBar />

        {/* 交接文档：就地展开 **在右栏内部**。
            2026-11-01 修：原先把这块写成右栏的**兄弟节点**，而外层是「横向 flex + h-full +
            overflow-hidden」⇒ 面板被排到右栏右侧并被裁掉，页头那个「交接文档」按钮却还在 ⇒
            用户看到的就是「点开了却关不掉」（其实是面板被裁得看不见）。 */}
        {handoffOpen && (
          <div className="border-t border-slate-800 bg-slate-950/60 px-4 py-3">
            <div className="mb-2 flex items-center justify-between">
              {/* 2026-12-22：补一句与自动换会话的分工（手动 LLM 摘要 vs L3 结构化交接），避免被当成唯一换会话入口 */}
              <span className="text-caption text-slate-500">交接文档（Markdown，含脱敏；手动 LLM 摘要，自动换会话为 L3 结构化交接；生成后落盘到临时目录）</span>
              <Button type="button" onClick={() => setHandoffOpen(false)} aria-label="关闭交接文档" hint="关闭交接文档" variant="ghost" size="icon-sm">
                <X size={12} />
              </Button>
            </div>
            <HandoffPanel sessionId={sessionId ?? ''} />
          </div>
        )}
      </div>

      {/* E4-5 第六批：会话分享（只读链接的建/复制/撤销） */}
      <ShareSessionDialog
        open={shareOpen}
        onClose={() => setShareOpen(false)}
        sessionId={sessionId}
        sessionTitle={activeTitle}
      />

      {/* 历史问话侧滑面板 */}
      <AnimatePresence>
        {turnHistoryOpen && (
          <HistoryDrawer sessionId={sessionId} onClose={() => setTurnHistoryOpen(false)} />
        )}
      </AnimatePresence>

      {/* 任务工作空间抽屉（右侧滑入） */}
      <AnimatePresence>
        {wsSession && <WorkspaceDrawer session={wsSession} onClose={() => setWsSession(null)} />}
      </AnimatePresence>

      {/* 右键菜单：选中文本 → 生成技能要求 */}
      {ctx && (
        <div
          className="fixed z-80 w-56 rounded-lg border border-slate-700 bg-slate-900 p-1 shadow-2xl"
          style={{
            left: Math.min(ctx.x, window.innerWidth - 232),
            top: Math.min(ctx.y, window.innerHeight - 96),
          }}
          onContextMenu={(e) => e.preventDefault()}
        >
          <div className="px-2 py-1 text-micro text-slate-500">对话内容 → 技能要求（选中 {ctx.text.length} 字）</div>
          <Button type="button" onClick={openFromSelection} className="w-full justify-center" variant="accent" size="xs">
            <Lightbulb size={12} /> 生成技能（自动评审-评估）
          </Button>
        </div>
      )}

      {/* 从对话要求生成技能（自动评审-评估） */}
      {skillGenOpen && (
        <GenerateRequirementModal
          initialIntent={genIntent || lastUserMsg}
          onClose={() => {
            setSkillGenOpen(false)
            setGenIntent('')
          }}
          onDone={() => {
            setSkillGenOpen(false)
            setGenIntent('')
          }}
        />
      )}
    </div>
  )
}
