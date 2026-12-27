/**
 * ApprovalBell —— 顶栏「审批」入口（2026-12-27 Owner QuickNote #152）
 * ================================================================
 * 【是什么】审批收件箱的顶栏弹出窗口（与「报警」同一形态）：待审数量徽标 + 最近几条 +
 *   单条批准/驳回 + 「查看全部」跳到审批收件箱页。
 * 【边界】审批动作沿用既有审批链（withApprovalSession 会话 + CSRF + batchLink 单次链接 +
 *   batchDecide），审批按钮挂在 ApprovalZone（U2 Shadow DOM 自治单元）；默认只列需人工裁决项
 *   （与收件箱一致 include_inline=false），可勾「含对话内审批」查看全量。
 * 【降级】读数失败不显示假数字，面板里写明「审批收件箱不可用：<原因>」。
 */
import { useCallback, useEffect, useRef, useState } from "react"
import { ExternalLink, Inbox, RefreshCw } from "lucide-react"
import { Badge, Button, Checkbox } from "@/components/ui"
import { batchDecide, batchLink, fetchApprovalInbox } from "@/lib/cpPanelsApi"
import type { ApprovalItem } from "@/lib/cpPanelsTypes"
import { ApprovalZone } from "@/pages/hub/governance/components"
import { useSecurityState } from "@/pages/hub/governance/usePanel"

/** 轮询间隔（毫秒）：与报警器同频 */
export const APPROVAL_POLL_INTERVAL_MS = 60_000
/** 面板里最多展示几条（更多去审批收件箱页） */
export const APPROVAL_PANEL_LIMIT = 5

function errText(reason: unknown): string {
  const err = reason as { code?: string; status?: number; message?: string }
  const head = [
    err?.status ? "HTTP " + err.status : "",
    err?.code && err.code !== "API_HTTP_ERROR" ? err.code : "",
  ].filter(Boolean).join(" · ")
  const detail = err?.message || String(reason)
  return head ? head + "：" + detail : detail
}

function decisionFailText(row: Record<string, unknown> | undefined): string {
  if (!row) return "后端未返回该记录的裁决结果"
  const reason = row.error ?? row.reason ?? row.message ?? row.code
  return reason ? String(reason) : JSON.stringify(row)
}

export interface ApprovalBellProps {
  /** 「查看全部」：由工作台注入（切到审批收件箱导航项），组件本身不认识路由 */
  onOpenAll?: () => void
}

export default function ApprovalBell({ onOpenAll }: ApprovalBellProps) {
  const [pending, setPending] = useState(0)
  const [inlineHidden, setInlineHidden] = useState(0)
  const [items, setItems] = useState<ApprovalItem[]>([])
  const [open, setOpen] = useState(false)
  const [includeInline, setIncludeInline] = useState(false)
  const [error, setError] = useState("")
  const [msg, setMsg] = useState("")
  const [busy, setBusy] = useState("")
  const mounted = useRef(true)
  const { state: sec } = useSecurityState()

  const load = useCallback(async () => {
    try {
      const data = await fetchApprovalInbox({
        limit: APPROVAL_PANEL_LIMIT,
        include_inline: includeInline,
        state: "pending_review",
      })
      if (!mounted.current) return
      const pv = data?.pending_total?.value
      const count = typeof pv === "number" && Number.isFinite(pv) ? pv : (data?.items?.length ?? 0)
      setPending(Math.max(0, count))
      setInlineHidden(Math.max(0, Number(data?.inline_hidden ?? 0)))
      setItems(Array.isArray(data?.items) ? data.items : [])
      setError("")
    } catch (reason: unknown) {
      if (!mounted.current) return
      setPending(0)
      setInlineHidden(0)
      setItems([])
      setError(errText(reason))
    }
  }, [includeInline])

  useEffect(() => {
    mounted.current = true
    void load()
    const timer = setInterval(() => { void load() }, APPROVAL_POLL_INTERVAL_MS)
    return () => {
      mounted.current = false
      clearInterval(timer)
    }
  }, [load])

  const toggle = () => {
    const next = !open
    setOpen(next)
    if (next) void load()
  }

  const decide = async (item: ApprovalItem, decision: "approve" | "reject") => {
    if (!sec) { setError("安全常量未就绪（U1：未拿到常量不得执行审批）"); return }
    let reason = "单条确认"
    if (decision === "reject") {
      const input = window.prompt("驳回理由（必填）")
      if (input === null) { setMsg("已取消：驳回未提交"); return }
      if (!input.trim()) { setError("驳回必须填写理由（后端要求，否则 400）"); return }
      reason = input.trim()
    }
    setBusy(item.record_id + ":" + decision)
    setMsg("")
    setError("")
    try {
      const link = await batchLink([item.record_id])
      const out = await batchDecide({ batch_id: link.batch_id, decision, reason })
      const row = out?.results?.[0]
      if (row && row.ok) {
        setMsg((decision === "approve" ? "已批准 " : "已驳回 ") + item.record_id)
        await load()
      } else {
        setError("被拒：" + decisionFailText(row))
      }
    } catch (e) {
      setError("裁决被拒：" + errText(e))
    } finally {
      setBusy("")
    }
  }

  return (
    <div className="relative">
      <Button type="button" onClick={toggle} data-testid="approval-bell" aria-label={pending > 0 ? "审批收件箱（" + pending + " 条待审）" : "审批收件箱"} title={error ? "审批收件箱不可用：" + error : pending > 0 ? pending + " 条待审" : "审批收件箱：暂无待审"} variant="default" size="toolbar">
        <Inbox size={11} />
        <span className="hidden sm:inline">审批</span>
        {pending > 0 && (
          <Badge tone="warning" size="sm" className="ml-0.5 min-w-[16px] text-center leading-4" data-testid="approval-badge">
            {pending > 99 ? "99+" : pending}
          </Badge>
        )}
      </Button>

      {open && (
        <div data-testid="approval-panel" className="absolute right-0 z-50 mt-2 w-96 rounded-xl border border-slate-700 bg-slate-900/95 p-3 shadow-xl backdrop-blur">
          <div className="mb-2 flex items-center justify-between">
            <span className="text-xs font-medium text-slate-200">审批收件箱</span>
            <span className="flex items-center gap-1">
              <span className="text-micro text-slate-500" data-testid="approval-pending-count">待审 {pending}</span>
              <Button type="button" data-testid="approval-refresh" onClick={() => void load()} variant="default" size="xs" hint="立即刷新待审列表">
                <RefreshCw size={10} /> 刷新
              </Button>
            </span>
          </div>

          <label className="mb-2 flex items-center gap-1.5 text-caption text-slate-500">
            <Checkbox
              data-testid="approval-include-inline"
              checked={includeInline}
              onChange={(e) => setIncludeInline(e.target.checked)}
            />
            含「对话内弹窗」审批（另有 {inlineHidden} 条）
          </label>

          {error && (
            <p data-testid="approval-error" className="mb-2 rounded-md border border-rose-900/60 bg-rose-950/30 px-2 py-1 text-micro text-rose-300">
              审批收件箱不可用：{error}
            </p>
          )}
          {msg && <p data-testid="approval-msg" className="mb-2 text-micro text-cyan-300">{msg}</p>}

          {!error && items.length === 0 && (
            <p data-testid="approval-empty" className="py-4 text-center text-caption text-slate-500">
              {inlineHidden > 0 && !includeInline
                ? "暂无待审单据 —— 另有 " + inlineHidden + " 条在对话内弹窗（可勾选上方查看）"
                : "暂无待审单据"}
            </p>
          )}

          <ul className="max-h-80 space-y-1 overflow-y-auto">
            {items.map((item) => (
              <li key={item.record_id} data-testid={"approval-item-" + item.record_id} className="rounded-md border border-slate-800 bg-slate-900/60 px-2 py-1.5">
                <div className="flex flex-wrap items-center gap-1.5 text-micro">
                  <span className="font-mono text-amber-300/90" title="record_id">{item.record_id}</span>
                  <span className="font-mono text-cyan-300">{item.object_type}</span>
                  <span className="truncate text-slate-300" title={item.object_id}>{item.object_id}</span>
                  <span className="text-slate-500">风险 {item.risk || "未标注"}</span>
                </div>
                <div className="mt-0.5 line-clamp-2 text-caption text-slate-400">{item.description || "(无说明)"}</div>
                <div className="mt-1 flex items-center gap-2">
                  <span className="text-micro text-slate-600">
                    {item.actor || "—"} ·{item.created_at ? " " + item.created_at : ""}
                  </span>
                  <ApprovalZone inline>
                    <div className="flex items-center gap-1">
                      <Button type="button" variant="primary" size="xs" disabled={busy !== "" || !sec} data-primary="true" onClick={() => void decide(item, "approve")}>
                        批准
                      </Button>
                      <Button type="button" variant="default" size="xs" disabled={busy !== "" || !sec} onClick={() => void decide(item, "reject")}>
                        驳回
                      </Button>
                    </div>
                  </ApprovalZone>
                </div>
              </li>
            ))}
          </ul>

          <div className="mt-2 flex items-center justify-between border-t border-slate-800 pt-2">
            <span className="text-micro text-slate-500">审批沿用审批链（会话+CSRF+单次链接）</span>
            <Button type="button" data-testid="approval-open-all" onClick={() => { setOpen(false); onOpenAll?.() }} variant="accent" size="xs">
              查看全部 <ExternalLink size={10} />
            </Button>
          </div>
        </div>
      )}
    </div>
  )
}
