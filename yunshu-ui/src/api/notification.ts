/**
 * 系统通知与消息中心接口
 * 契约：
 *   GET  /api/notification/list        分页查询通知（支持类型 / 未读筛选）
 *   GET  /api/notification/unread-count 未读数量
 *   POST /api/notification/:id/read    单条标记已读
 *   POST /api/notification/read-all    全部标记已读
 * 说明：真实后端接口未实现，由 devMock 先行提供完整实现，后端补齐后无缝切换。
 */
import request from '@/utils/request'

/** 通知类型
 *
 * 【2026-12-02 消息中心 A 档】报警器台账里除了安全/健康/单位/审计类（仍归 alert），
 * 又多出四类"平台自己跑的事"：notify（自主运行通知）/ background（后台任务失败）/
 * zero_token（零 token 维护作业）/ p5（P5 每日报告）。类型清单由后端给出
 * （GET /api/notification/types），前端不再硬编码只有 alert。 */
export type NotificationType =
  | 'system' | 'audit' | 'approval' | 'alert'
  | 'notify' | 'background' | 'zero_token' | 'p5'
  /** 【2026-12-03】B 档四类：审批待办（只提醒）/ 反馈待处理 / 子代理失败 / 压缩失败 */
  | 'feedback' | 'subagent' | 'compression'

/** 通知项 */
export interface NotificationItem {
  id: number
  /** 消息类型：system 系统公告 / audit 操作审计 / approval 审批任务 / alert 安全告警 */
  type: NotificationType
  title: string
  content: string
  /** 是否已读 */
  read: boolean
  createdAt: string
  /** 【2026-11-11】消息中心已改为**报警器台账的投影**：多出严重度与当前态，旧消费方可忽略 */
  severity?: 'info' | 'warning' | 'critical'
  /** firing = 仍在发生；resolved = **已自动恢复**（最近一轮没再报出来，不代表人已处理） */
  state?: 'firing' | 'resolved'
  silenced_until?: string
  /** 【2026-11-13】"人已确认"（与自动恢复是两件事）：谁、何时确认过 */
  acked?: boolean
  acked_by?: string
  acked_at?: string
}

/** 通知查询入参 */
export interface NotificationParams {
  page: number
  pageSize: number
  /** 消息类型（缺省表示全部） */
  type?: NotificationType
  /** 仅看未读（缺省表示全部） */
  unreadOnly?: boolean
}

/** 通知分页返回 */
export interface NotificationResult {
  list: NotificationItem[]
  total: number
}

/** 获取通知列表（分页 + 筛选） */
export function getNotifications(params: NotificationParams): Promise<NotificationResult> {
  return request<NotificationResult>({
    url: '/notification/list',
    method: 'GET',
    params,
  })
}

/** 消息类型清单（后端给 label；前端不再维护类型表） */
export function getNotificationTypes(): Promise<{ items: Array<{ value: string; label: string }> }> {
  return request<{ items: Array<{ value: string; label: string }> }>({
    url: '/notification/types',
    method: 'GET',
  })
}

/** 获取未读通知数量
 *
 * 【2026-12-02 实机修】后端回的是 `{count}`（plugins/admin_api.py::admin_notification_unread 的
 * `_ok({"count": ...})`），这里以前声明成 `{unread}` ⇒ 页面读 `countRes.unread` 恒 undefined
 * ⇒ 永远显示「没有未读通知」、」全部已读」按钮恒灰。**类型必须对齐线上载荷**：
 * 单测 mock 也要按 `{count}` 给，否则 mock 会把契约错误藏起来（本轮就是这么漏的）。 */
export function getUnreadCount(): Promise<{ count: number }> {
  return request<{ count: number }>({
    url: '/notification/unread-count',
    method: 'GET',
  })
}

/** 单条通知标记已读 */
export function markNotificationRead(id: number): Promise<null> {
  return request<null>({
    url: `/notification/${id}/read`,
    method: 'POST',
  })
}

/** 全部通知标记已读 */
export function markAllNotificationsRead(): Promise<null> {
  return request<null>({
    url: '/notification/read-all',
    method: 'POST',
  })
}
