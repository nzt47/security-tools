/**
 * NotificationCenter —— 系统管理 / 消息中心
 * 功能：通知列表（系统公告 / 审计提醒 / 审批任务 / 安全告警）+ 未读筛选 + 已读管理（单条/全部）+ 未读计数 + 分页
 * 数据源：@/api/notification（request.ts 已解包，直接返回业务数据）
 * 结构：useTablePage（列表/筛选/分页）+ 页面内 unread 计数 + 自定义列表渲染
 */
import { useEffect, useState } from 'react'
import { Bell, BellRing, CheckCheck } from 'lucide-react'
import {
  getNotifications,
  getNotificationTypes,
  getUnreadCount,
  markAllNotificationsRead,
  markNotificationRead,
  type NotificationItem,
  type NotificationType,
} from '@/api/notification'
import { Badge, Button, Card, Checkbox, Empty, Loading, PageContainer, Pagination, Select } from '@/components/ui'
import { ackAlarm } from '@/api/alarms'
import { useTablePage } from '@/hooks/useTablePage'

const PAGE_SIZE = 10

interface NotificationQuery {
  page: number
  pageSize: number
  type: NotificationType | ''
  unreadOnly: boolean
}

// 【2026-12-02】类型清单**从后端取**（GET /api/notification/types）：报警器台账里
// health/unit/audit 等仍归「安全告警」，另有平台来源（A 档 notify/background/zero_token/p5
// + B 档 approval/feedback/subagent/compression）。取不到就退回「安全告警」一项 ——
// 宁可少一个筛选项，也不编不存在的类型。
const FALLBACK_TYPE_OPTIONS = [{ value: 'alert', label: '安全告警' }]

/** 严重度徽章（报警器台账字段；缺省不渲染，旧数据不会因此变形） */
const SEVERITY_LABEL: Record<string, string> = { critical: '严重', warning: '警告', info: '提示' }
const SEVERITY_BADGE: Record<string, string> = {
  critical: 'bg-danger/10 text-danger',
  warning: 'bg-warning/10 text-warning',
  info: 'bg-muted text-muted-foreground',
}

const TYPE_LABEL: Record<NotificationType, string> = {
  system: '系统公告',
  audit: '审计提醒',
  approval: '审批任务',
  alert: '安全告警',
  notify: '自主运行通知',
  background: '后台任务失败',
  zero_token: '零 token 维护作业',
  p5: 'P5 每日报告',
  feedback: '反馈待处理',
  subagent: '子代理运行失败',
  compression: '上下文压缩失败',
}

/** 类型徽章样式（语义 Token：安全告警走 danger，系统公告走 primary，其余走 muted） */
const TYPE_BADGE: Record<NotificationType, string> = {
  system: 'bg-primary/10 text-primary',
  audit: 'bg-muted text-muted-foreground',
  approval: 'bg-muted text-foreground',
  alert: 'bg-danger/10 text-danger',
  notify: 'bg-primary/10 text-primary',
  background: 'bg-warning/10 text-warning',
  zero_token: 'bg-muted text-foreground',
  p5: 'bg-danger/10 text-danger',
  feedback: 'bg-muted text-foreground',
  subagent: 'bg-warning/10 text-warning',
  compression: 'bg-warning/10 text-warning',
}

export default function NotificationCenter({ level = 'page' }: { level?: 'page' | 'section' }) {
  const [typeInput, setTypeInput] = useState<NotificationType | ''>('')
  const [typeOptions, setTypeOptions] = useState<Array<{ value: string; label: string }>>(FALLBACK_TYPE_OPTIONS)
  useEffect(() => {
    let alive = true
    getNotificationTypes()
      .then((d) => {
        const items = Array.isArray(d?.items) ? d.items.filter((i) => i && i.value) : []
        if (alive && items.length > 0) setTypeOptions(items)
      })
      .catch(() => { /* 取不到就保留兜底项：筛选少一项，不影响列表 */ })
    return () => { alive = false }
  }, [])
  const [unreadOnlyInput, setUnreadOnlyInput] = useState(false)
  const [unread, setUnread] = useState(0)

  const { query, setQuery, setList, list, total, loading, handleSearch, handleReset } = useTablePage<
    NotificationItem,
    NotificationQuery
  >({
    // 【Why】列表与未读计数并行拉取；unread 为页面内状态，由 fetcher 闭包同步
    fetcher: async (q) => {
      const [res, countRes] = await Promise.all([
        getNotifications({
          page: q.page,
          pageSize: q.pageSize,
          type: q.type || undefined,
          unreadOnly: q.unreadOnly || undefined,
        }),
        getUnreadCount(),
      ])
      // 【2026-12-02 修】后端回 {count}（不是 {unread}）；读错字段会让「没有未读通知」恒成立
      setUnread(Math.max(0, Number(countRes?.count ?? 0)))
      return res
    },
    defaultQuery: { page: 1, pageSize: PAGE_SIZE, type: '', unreadOnly: false },
  })

  /** 立即生效的筛选：下拉/勾选变化就重拉（2026-12-02 实机反馈：只改控件不点「查询」看着像没效果） */
  const applyFilters = (next: { type?: NotificationType | ''; unreadOnly?: boolean } = {}) => {
    handleSearch({
      type: next.type !== undefined ? next.type : typeInput,
      unreadOnly: next.unreadOnly !== undefined ? next.unreadOnly : unreadOnlyInput,
    })
  }

  /** 确认（人已知悉）：与「已读」「已自动恢复」是三件事，用报警器同一套 ack 台账 */
  const handleAck = async (item: NotificationItem) => {
    if (item.acked) return
    try {
      await ackAlarm(item.id)
      // 后端 ack 同时把 read 置 true（store.ack）⇒ 本地也要一起翻，否则「标记已读」和未读数会残留
      setList((rows) => rows.map((r) => (r.id === item.id ? { ...r, acked: true, read: true } : r)))
      if (!item.read) setUnread((n) => Math.max(0, n - 1))
    } catch {
      // 错误提示已由 request.ts 统一处理
    }
  }

  /** 单条标记已读：成功后本地更新该条状态与未读数（无需重拉） */
  const handleMarkRead = async (item: NotificationItem) => {
    if (item.read) return
    try {
      await markNotificationRead(item.id)
      setList((rows) => rows.map((r) => (r.id === item.id ? { ...r, read: true } : r)))
      setUnread((n) => Math.max(0, n - 1))
    } catch {
      // 错误提示已由 request.ts 统一处理
    }
  }

  /** 全部标记已读：成功后本地清空未读态，**并同步当前列表的行状态** */
  const handleMarkAllRead = async () => {
    try {
      await markAllNotificationsRead()
      setUnread(0)
      // 【2026-11-13】此前只把计数清零，列表里的红点与「标记已读」按钮还在原处 ——
      // 用户看到的是"点了全部已读，但每行还标着未读"，只能刷新才恢复。
      setList((rows) => rows.map((r) => ({ ...r, read: true })))
    } catch {
      // 错误提示已由 request.ts 统一处理
    }
  }

  return (
    <PageContainer
      level={level}
      title="消息中心"
      description="系统运行期报警与恢复记录（与顶栏报警器同一张台账；审批单据请去「审批收件箱」）"
      actions={
        <Button variant="default" onClick={() => void handleMarkAllRead()} disabled={unread === 0 || loading}>
          <CheckCheck className="h-4 w-4" />
          全部已读
        </Button>
      }
    >
      {/* 顶部未读统计 */}
      <div className="flex items-center gap-3 rounded-lg border border-border bg-card px-4 py-3 shadow-card">
        {unread > 0 ? <BellRing className="h-5 w-5 text-danger" /> : <Bell className="h-5 w-5 text-muted-foreground" />}
        <p className="text-sm text-foreground">
          {unread > 0 ? (
            <>
              您有 <span className="font-semibold text-danger">{unread}</span> 条未读通知
            </>
          ) : (
            '没有未读通知'
          )}
        </p>
      </div>

      {/* 筛选区 */}
      <div className="flex flex-wrap items-center gap-3">
        <Select
          options={typeOptions}
          value={typeInput}
          onChange={(v) => {
            const next = v as NotificationType | ''
            setTypeInput(next)
            applyFilters({ type: next })
          }}
          placeholder="全部类型"
          placeholderOptionDisabled={false}
          aria-label="消息类型"
          className="w-32"
        />
        <Checkbox
          checked={unreadOnlyInput}
          onChange={(e) => {
            const next = e.target.checked
            setUnreadOnlyInput(next)
            applyFilters({ unreadOnly: next })
          }}
          label="仅看未读"
        />
        <Button variant="primary" onClick={() => applyFilters()}>
          查询
        </Button>
        <Button
          variant="default"
          onClick={() => {
            setTypeInput('')
            setUnreadOnlyInput(false)
            handleReset()
          }}
        >
          重置
        </Button>
        <span className="text-xs text-muted-foreground">
          新消息置顶；类型清单由后端给出（安全告警 + 四类平台来源；审批单据在「审批收件箱」）
        </span>
      </div>

      {/* 通知列表 */}
      <Card>
        {loading ? (
          <Loading />
        ) : list.length === 0 ? (
          <Empty
            description={
              (query.type || query.unreadOnly)
                ? '没有匹配的消息（当前带筛选：' +
                  (query.type ? '类型「' + (typeOptions.find((o) => o.value === query.type)?.label ?? query.type) + '」' : '') +
                  (query.unreadOnly ? '仅看未读' : '') +
                  ' —— 换个条件或点「重置」）'
                : undefined
            }
          />
        ) : (
          <ul className="divide-y divide-border">
            {list.map((item) => (
              <li key={item.id} className="flex items-start gap-3 px-4 py-4 transition hover:bg-muted/30">
                {/* 未读红点 */}
                <span
                  className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${item.read ? 'bg-transparent' : 'bg-danger'}`}
                  aria-label={item.read ? '已读' : '未读'}
                />
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className={`rounded-full px-2.5 py-0.5 text-xs font-medium ${TYPE_BADGE[item.type]}`}>
                      {TYPE_LABEL[item.type] ?? item.type}
                    </span>
                    {item.severity && (
                      <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${SEVERITY_BADGE[item.severity] ?? 'bg-muted text-muted-foreground'}`}>
                        {SEVERITY_LABEL[item.severity] ?? item.severity}
                      </span>
                    )}
                    {item.state === 'resolved' && (
                      <Badge tone="success" size="md" title="已自动恢复 = 最近一轮采集没再报出来，不代表根因消失或人已处理">
                        已自动恢复
                      </Badge>
                    )}
                    {item.acked && (
                      <Badge tone="primary" size="md" title={item.acked_at ? '确认时间：' + item.acked_at : '已确认'}>
                        已确认
                      </Badge>
                    )}
                    {item.silenced_until && item.state === 'firing' && (
                      <Badge tone="neutral" size="md">静默中</Badge>
                    )}
                    <h3 className="text-body font-medium text-foreground">{item.title}</h3>
                    <span className="ml-auto whitespace-nowrap text-xs text-muted-foreground">{item.createdAt}</span>
                  </div>
                  <p className="mt-1 text-sm text-muted-foreground">{item.content}</p>
                </div>
                <div className="flex shrink-0 flex-col items-end gap-1.5">
                  {!item.acked && (
                    <Button
                      variant="default"
                      size="sm"
                      onClick={() => void handleAck(item)}
                      title="确认 = 人已知悉这一条；不改执行结果，也不等于已修复"
                    >
                      确认
                    </Button>
                  )}
                  {!item.read && (
                    <Button
                      variant="default"
                      size="sm"
                      onClick={() => void handleMarkRead(item)}
                    >
                      标记已读
                    </Button>
                  )}
                </div>
              </li>
            ))}
          </ul>
        )}
      </Card>

      {/* 分页 */}
      <Pagination
        page={query.page}
        pageSize={query.pageSize}
        total={total}
        onChange={(p) => setQuery((q) => ({ ...q, page: p }))}
      />
    </PageContainer>
  )
}
