/**
 * 工作模式（自动）API（2026-12-27 Owner QuickNote #149）
 * 与后端 agent/server_routes/routes_work_mode.py 两条端点一一对应。
 */
import { request } from './apiClient'
import { WORK_MODE_SET, WORK_MODE_STATE } from '@/api/endpoints'
import type { WorkMode, WorkModeState } from './sse'

/** 读工作模式状态（只读；从未切换过返回 manual 默认态） */
export async function getWorkMode(sessionId: string, signal?: AbortSignal): Promise<WorkModeState> {
  return request<WorkModeState>(
    `${WORK_MODE_STATE}?session_id=${encodeURIComponent(sessionId)}`,
    { signal },
  )
}

/** 切换工作模式 manual / auto（计划模式开启时后端返回 409 plan_mode_active） */
export async function setWorkMode(sessionId: string, mode: WorkMode): Promise<WorkModeState> {
  return request<WorkModeState>(WORK_MODE_SET, {
    method: 'POST',
    body: { session_id: sessionId, mode },
  })
}
