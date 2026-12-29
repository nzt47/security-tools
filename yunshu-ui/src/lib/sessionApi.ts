/**
 * 会话 API 客户端（会话任务页 · 多会话 + 会话工作空间）
 * ------------------------------------------------
 * 对接后端 plugins/chat.py（/api/sessions*）：
 *   GET    /api/sessions                        → 会话列表（sessions + current_id）
 *   POST   /api/sessions                        → 新建会话
 *   DELETE /api/sessions/<id>                   → 删除会话（含其工作空间目录）
 *   PUT    /api/sessions/<id>/rename            → 重命名
 *   POST   /api/sessions/current                → 切换当前会话（后端 UI 态）
 *   DELETE /api/sessions/<id>/messages          → 清空该会话消息
 *   GET    /api/sessions/<id>/workspace         → 会话工作空间文件树
 *   POST   /api/sessions/<id>/workspace/reveal  → 在系统文件管理器中打开
 *
 * 统一走 apiClient.request（自动注入 FLASK_API_TOKEN Bearer 头）。
 */
import { request } from './apiClient';

import {
  SESSIONS,
  SESSIONS_CURRENT,
  SESSION_GROUPS,
  WORKSPACES,
  PROJECTS,
  sessionById,
  sessionRename,
  sessionMessages,
  sessionWorkspace,
  sessionWorkspaceReveal,
  sessionWorkspaceRoot,
  sessionGroupSet,
  sessionGroupById,
  sessionProject,
  sessionAgent,
  sessionLine,
  sessionLlm,
  SESSIONS_INTERRUPTED,
  sessionResumeInterrupted,
  sessionDismissInterrupted,
  projectById,
} from '@/api/endpoints';

export interface SessionMeta {
  id: string;
  title: string;
  created_at?: string;
  updated_at?: string;
  message_count?: number;
  mode?: string;
  timezone?: string | null;
  device_type?: string | null;
  locale?: string | null;
  /** 归属项目 id（null/缺失 = 未归属项目） */
  project_id?: string | null;
  /** 本会话使用的分身名（null/缺失 = 母体） */
  agent?: string | null;
  /** 本会话绑定的主线 id（null/缺失 = 跟随全局激活指针） */
  line?: string | null;
  /** 标题来源（E1-4a）：manual 人工锁定 / auto 模型生成 / fallback 首条消息 / placeholder 占位 */
  title_source?: 'manual' | 'auto' | 'fallback' | 'placeholder' | null;
  /** 标题最近一次写入时间（ISO） */
  title_at?: string | null;
  /** 【2026-12-29】换会话：旧会话 → 续接目标 id / 目标标题 / 目标是否已有内容而锁定旧会话 */
  rollover_to?: string;
  rollover_target_title?: string;
  rollover_blocked?: boolean;
  rollover_block_message?: string;
}

/** 项目：会话/分组的工作空间归属容器 */
export interface Project {
  id: string;
  name: string;
  /** 项目工作空间根目录（后端绝对路径） */
  workspace_root: string;
  created_at?: string;
  updated_at?: string;
}

export interface ProjectListResponse {
  projects: Project[];
}

/** 新建/更新项目的输入（path 为本地绝对路径） */
export interface ProjectInput {
  name?: string;
  path?: string;
  /** 路径不存在时是否自动创建 */
  create?: boolean;
}

export interface ProjectRemoveResult {
  ok: boolean;
  detached_sessions?: number;
  removed_groups?: number;
}

export interface SessionListResponse {
  sessions: SessionMeta[];
  current_id: string | null;
}

/** 模型选择器里的一条 LLM 实例（不含任何密钥） */
export interface LlmInstanceOption {
  id: string;
  name: string;
  provider?: string;
  model?: string;
  enabled?: boolean;
  is_default?: boolean;
}

/** 会话级模型 / 推理等级状态（GET/PUT /api/sessions/<id>/llm） */
export interface SessionLlmState {
  ok: boolean;
  session_id: string;
  /** 会话显式选择的实例；null = 跟随全局默认 */
  instance_id: string | null;
  /** 会话显式选择的推理等级；null = 跟随模型默认 */
  reasoning_effort: string | null;
  effective?: {
    source?: string;
    provider?: string;
    model?: string;
    instance_id?: string;
    instance_name?: string;
    note?: string;
  };
  instances?: LlmInstanceOption[];
  effort_options?: { id: string | null; name: string; hint?: string }[];
  default_instance_id?: string | null;
  warning?: string;
}

export interface WorkspaceEntry {
  name: string;
  rel: string;
  type: 'file' | 'dir';
  size: number;
  mtime?: string;
}

export interface SessionWorkspace {
  session_id?: string;
  root: string;
  /** 是否绑定了自定义工作区（默认工作空间为 false） */
  custom?: boolean;
  exists: boolean;
  files: WorkspaceEntry[];
  truncated?: boolean;
  /** 工作空间来源：本会话自绑 / 随项目 / 默认 */
  source?: 'session' | 'project' | 'default';
  /** source='project' 时所属项目 id */
  project_id?: string | null;
}

export interface KnownWorkspace {
  path: string;
  name: string;
  added_at?: string;
}

export interface WorkspaceBindingResult {
  ok: boolean;
  root: string;
  created?: boolean;
  changed?: boolean;
}

export interface SessionGroup {
  id: string;
  name: string;
  created_at?: string;
  count?: number;
  /** 归属项目 id（null/缺失 = 无项目分组） */
  project_id?: string | null;
}

export interface SessionGroupsResponse {
  groups: SessionGroup[];
  /** 会话 → 分组 归属表（未分组的会话不在其中） */
  membership: Record<string, string>;
}

/** P3 P1：一个中断会话回合候选（GET /api/sessions/interrupted） */
export interface InterruptedTurn {
  session_id: string;
  turn_id: string;
  started_at?: string;
  prompt_preview?: string;
  mode?: string;
  line_id?: string;
  /** 会话是否还存在（后端读不到时为 null） */
  session_exists?: boolean | null;
  session_title?: string;
  /** 该会话已连续中断 >=2 轮（恢复需 confirm_crash_loop） */
  crash_loop?: boolean;
  consecutive_interrupted?: number;
}

export interface InterruptedTurnsResponse {
  ok: boolean;
  sessions: InterruptedTurn[];
  count: number;
  enabled?: boolean;
}

export interface InterruptedTurnActionResult {
  ok: boolean;
  code?: string;
  error?: string;
  session_id?: string;
  turn_id?: string;
  resumed_from?: string;
  new_turn_id?: string;
  already?: boolean;
  crash_loop?: boolean;
  consecutive_interrupted?: number;
  status?: string;
  started?: boolean;
}

export interface SessionMessageLite {
  role?: string;
  content?: string;
  timestamp?: string;
}

export const sessionApi = {
  /** 会话列表（按 updated_at 降序） */
  list: () => request<SessionListResponse>(SESSIONS),

  /** 新建会话（可选标题 / 归属项目 / 绑定分身；projectId、agent 为空时按后端默认） */
  create: (title = '', projectId?: string | null, agent?: string | null) =>
    request<SessionMeta>(SESSIONS, {
      method: 'POST',
      body: {
        title,
        ...(projectId ? { project_id: projectId } : {}),
        ...(agent ? { agent } : {}),
      },
    }),

  /** 设置会话归属项目（projectId 传 null 解除归属 → 未归属项目） */
  setProject: (id: string, projectId: string | null) =>
    request<{ ok: boolean; project_id: string | null }>(
      sessionProject(id),
      { method: 'PUT', body: { project_id: projectId } },
    ),

  /** 设置会话使用的分身（agent 传 null 回到母体） */
  setAgent: (id: string, agent: string | null) =>
    request<{ ok: boolean; agent: string | null }>(
      sessionAgent(id),
      { method: 'PUT', body: { agent } },
    ),

  /** 设置会话主线（null = 跟随全局）；后端只允许空会话改（已开始 ⇒ 409） */
  setLine: (id: string, line: string | null) =>
    request<{ ok: boolean; line: string | null }>(
      sessionLine(id),
      { method: 'PUT', body: { line } },
    ),

  /** 本会话模型实例 / 推理等级（只读；含可用实例列表与生效值） */
  getLlm: (id: string) => request<SessionLlmState>(sessionLlm(id)),

  /** 设置本会话模型实例 / 推理等级（部分更新；null = 跟随默认） */
  setLlm: (id: string, patch: { instance_id?: string | null; reasoning_effort?: string | null }) =>
    request<SessionLlmState>(sessionLlm(id), { method: 'PUT', body: patch }),

  /** 删除会话（后端同时删除会话目录与工作空间） */
  remove: (id: string) =>
    request<{ ok: boolean }>(sessionById(id), { method: 'DELETE' }),

  /** 重命名会话 */
  rename: (id: string, title: string) =>
    request<{ ok: boolean }>(
      sessionRename(id),
      { method: 'PUT', body: { title } },
    ),

  /** 切换后端"当前会话"（影响默认会话归属与历史缓存） */
  setCurrent: (id: string) =>
    request<{ ok: boolean }>(SESSIONS_CURRENT, { method: 'POST', body: { session_id: id } }),

  /** 清空单个会话的消息（保留会话与工作空间） */
  clearMessages: (id: string) =>
    request<{ ok: boolean }>(
      sessionMessages(id),
      { method: 'DELETE' },
    ),

  /** 会话最近消息（只读；恢复轮询用，与服务端默认窗口一致） */
  messages: (id: string, limit = 50) =>
    request<SessionMessageLite[]>(`${sessionMessages(id)}?limit=${limit}`),

  /** P3 P1：中断会话回合候选（只读；默认关时后端回 404 code=disabled） */
  interrupted: () => request<InterruptedTurnsResponse>(SESSIONS_INTERRUPTED),

  /** P3 P1：显式恢复一个中断回合（默认关；后台执行，返回 202 + new_turn_id） */
  resumeInterrupted: (id: string, turnId: string, confirmCrashLoop = false) =>
    request<InterruptedTurnActionResult>(sessionResumeInterrupted(id), {
      method: 'POST',
      body: { turn_id: turnId, ...(confirmCrashLoop ? { confirm_crash_loop: true } : {}) },
    }),

  /** P3 P1：丢弃一个中断回合候选（幂等） */
  dismissInterrupted: (id: string, turnId: string) =>
    request<InterruptedTurnActionResult>(sessionDismissInterrupted(id), {
      method: 'POST',
      body: { turn_id: turnId },
    }),

  /** 会话工作空间文件树 */
  workspace: (id: string) =>
    request<SessionWorkspace>(sessionWorkspace(id)),

  /** 在系统文件管理器中打开该会话的工作空间目录 */
  revealWorkspace: (id: string) =>
    request<{ ok: boolean; root?: string; error?: string }>(
      sessionWorkspaceReveal(id),
      { method: 'POST' },
    ),

  /** 绑定/切换会话工作空间到本地绝对路径（仿 DSH 添加工作区） */
  bindWorkspaceRoot: (id: string, path: string, create = false) =>
    request<WorkspaceBindingResult>(
      sessionWorkspaceRoot(id),
      { method: 'PUT', body: { path, create } },
    ),

  /** 恢复会话默认工作空间（移除自定义绑定） */
  unbindWorkspaceRoot: (id: string) =>
    request<WorkspaceBindingResult>(
      sessionWorkspaceRoot(id),
      { method: 'DELETE' },
    ),

  // ──「已添加的工作区」记忆（跨会话复用）────────────────────────

  /** 已添加的工作区列表 */
  listWorkspaces: () => request<{ workspaces: KnownWorkspace[] }>(WORKSPACES),

  /** 登记一个工作区目录（path 绝对路径；create=不存在则创建） */
  addWorkspace: (path: string, create = false) =>
    request<KnownWorkspace>(WORKSPACES, { method: 'POST', body: { path, create } }),

  /** 从记忆列表移除一个工作区（不影响目录） */
  removeWorkspace: (path: string) =>
    request<{ ok: boolean }>(WORKSPACES, { method: 'DELETE', body: { path } }),

  // ── 会话分组（按项目/用途归类） ─────────────────────────────

  /**
   * 分组 + 会话归属表。
   * @param projectId 传入时只取该项目的分组（后端 ?project_id=）；
   *                  不传则取全部分组（「未归属项目」视图由调用方筛掉带 project_id 的）
   */
  groups: (projectId?: string | null) =>
    request<SessionGroupsResponse>(
      projectId ? `${SESSION_GROUPS}?project_id=${encodeURIComponent(projectId)}` : SESSION_GROUPS,
    ),

  /** 新建分组（可归属到项目） */
  createGroup: (name = '', projectId?: string | null) =>
    request<SessionGroup>(SESSION_GROUPS, {
      method: 'POST',
      body: { name, ...(projectId ? { project_id: projectId } : {}) },
    }),

  /** 重命名分组 */
  renameGroup: (id: string, name: string) =>
    request<{ ok: boolean }>(
      sessionGroupById(id),
      { method: 'PUT', body: { name } },
    ),

  /** 删除分组（组内会话自动变为未分组） */
  deleteGroup: (id: string) =>
    request<{ ok: boolean }>(sessionGroupById(id), { method: 'DELETE' }),

  /** 把会话移入分组；groupId 传 null 移出到「未分组」 */
  assignSessionGroup: (sessionId: string, groupId: string | null) =>
    request<{ ok: boolean }>(
      sessionGroupSet(sessionId),
      { method: 'PUT', body: { group_id: groupId } },
    ),
};

// ═══════════════════════════════════════════════════════════════
//  项目（会话/分组的工作空间归属容器；/api/projects）
// ═══════════════════════════════════════════════════════════════

export const projectApi = {
  /** 项目列表 */
  list: () => request<ProjectListResponse>(PROJECTS),

  /** 新建项目（path 为本地绝对路径；create=路径不存在则自动创建） */
  create: (name: string, path: string, create = false) =>
    request<Project>(PROJECTS, { method: 'POST', body: { name, path, create } }),

  /** 更新项目（改名 / 改工作空间路径 / 是否自动创建） */
  update: (id: string, patch: ProjectInput) =>
    request<Project>(projectById(id), { method: 'PUT', body: patch }),

  /** 删除项目（后端把其下会话解除归属、分组一并清理） */
  remove: (id: string) =>
    request<ProjectRemoveResult>(projectById(id), { method: 'DELETE' }),
};

/** 会话列表刷新后，"当前应激活的会话"选择策略：后端 current_id → 最近一次 → 列表首个 */
export function pickSessionId(
  currentId: string | null | undefined,
  sessions: SessionMeta[],
  lastUsedId?: string | null,
): string | null {
  if (currentId && sessions.some((s) => s.id === currentId)) return currentId;
  if (lastUsedId && sessions.some((s) => s.id === lastUsedId)) return lastUsedId;
  return sessions[0]?.id ?? null;
}
