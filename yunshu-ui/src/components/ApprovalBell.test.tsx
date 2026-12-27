/**
 * ApprovalBell（顶栏审批收件箱弹出窗口，2026-12-27 Owner QuickNote #152）
 * ------------------------------------------------------------------
 * 钉住：徽标=待审数量；打开面板按 pending_review 拉取（默认不含对话内弹窗）；
 * 可勾选含对话内审批；批准/驳回沿用审批链（batchLink → batchDecide）；
 * 驳回必须填理由；失败如实显示「审批收件箱不可用」；查看全部只调注入回调。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"

const api = vi.hoisted(() => ({
  fetchApprovalInbox: vi.fn(),
  batchLink: vi.fn(),
  batchDecide: vi.fn(),
  fetchSecurityRenderState: vi.fn(),
}))
vi.mock("@/lib/cpPanelsApi", () => api)
vi.mock("@/pages/hub/governance/components", () => ({
  ApprovalZone: (props: { children?: unknown }) => props.children ?? null,
}))
vi.mock("@/pages/hub/governance/usePanel", () => ({
  useSecurityState: () => ({ state: { ok: true }, loading: false, error: "" }),
}))

import ApprovalBell from "./ApprovalBell"

function item(id: string) {
  return {
    record_id: id, object_type: "tool", object_id: "obj-" + id, level: "L2", action: "write",
    description: "说明 " + id, actor: "u", actor_type: "user", manual_required: true,
    created_at: "2026-12-27T10:00:00", risk: "high", batch_key: "k",
    governance: {}, taint: {}, bubble: { visible: true, rule: "r", undo_hint: "u", compensating_action: "" },
  }
}

function inbox(over: Record<string, unknown> = {}) {
  return {
    ok: true, count: 2, pending_total: { value: 2 }, inline_hidden: 0,
    items: [item("r1"), item("r2")], batch_groups: [], decision_contract: {},
    ...over,
  }
}

beforeEach(() => {
  api.fetchApprovalInbox.mockResolvedValue(inbox())
  api.batchLink.mockResolvedValue({ ok: true, batch_id: "b1", record_ids: ["r1"] })
  api.batchDecide.mockResolvedValue({ ok: true, results: [{ record_id: "r1", ok: true }] })
})

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
  vi.restoreAllMocks()
})

describe("ApprovalBell", () => {
  it("徽标显示待审数量，打开面板按 pending_review 拉取并列出条目", async () => {
    render(<ApprovalBell />)
    const btn = await screen.findByTestId("approval-bell")
    expect(await screen.findByTestId("approval-badge")).toHaveTextContent("2")
    fireEvent.click(btn)
    const panel = await screen.findByTestId("approval-panel")
    expect(panel).toBeTruthy()
    expect(await screen.findByTestId("approval-item-r1")).toBeTruthy()
    expect(api.fetchApprovalInbox).toHaveBeenCalledWith({
      limit: 5, include_inline: false, state: "pending_review",
    })
  })

  it("默认只列人工裁决项；勾选含对话内审批后重新拉取并展示", async () => {
    api.fetchApprovalInbox.mockImplementation((p: { include_inline?: boolean }) =>
      Promise.resolve(p.include_inline
        ? inbox({ items: [item("inline-1")], inline_hidden: 1 })
        : inbox({ items: [], inline_hidden: 1 })))
    render(<ApprovalBell />)
    fireEvent.click(await screen.findByTestId("approval-bell"))
    const empty = await screen.findByTestId("approval-empty")
    expect(empty.textContent).toContain("另有 1 条在对话内弹窗")
    fireEvent.click(screen.getByTestId("approval-include-inline"))
    expect(await screen.findByTestId("approval-item-inline-1")).toBeTruthy()
    expect(api.fetchApprovalInbox.mock.calls.some(([p]) => p.include_inline === true)).toBe(true)
  })

  it("批准：走审批链两段式（batchLink → batchDecide）并刷新", async () => {
    render(<ApprovalBell />)
    fireEvent.click(await screen.findByTestId("approval-bell"))
    fireEvent.click((await screen.findAllByRole("button", { name: "批准" }))[0])
    await waitFor(() => expect(api.batchLink).toHaveBeenCalledWith(["r1"]))
    await waitFor(() => expect(api.batchDecide).toHaveBeenCalledWith({
      batch_id: "b1", decision: "approve", reason: "单条确认",
    }))
    expect(await screen.findByTestId("approval-msg")).toHaveTextContent("已批准 r1")
  })

  it("驳回：必须填理由；取消或空理由不发请求，填了就带理由提交", async () => {
    const promptSpy = vi.spyOn(window, "prompt").mockReturnValue("")
    render(<ApprovalBell />)
    fireEvent.click(await screen.findByTestId("approval-bell"))
    fireEvent.click((await screen.findAllByRole("button", { name: "驳回" }))[0])
    expect(await screen.findByTestId("approval-error")).toHaveTextContent("驳回必须填写理由")
    expect(api.batchLink).not.toHaveBeenCalled()
    promptSpy.mockReturnValue("不符合规范")
    api.batchDecide.mockResolvedValue({ ok: true, results: [{ record_id: "r1", ok: true }] })
    fireEvent.click(screen.getAllByRole("button", { name: "驳回" })[0])
    await waitFor(() => expect(api.batchDecide).toHaveBeenCalledWith({
      batch_id: "b1", decision: "reject", reason: "不符合规范",
    }))
  })

  it("读数失败时不显示假数字，面板写明审批收件箱不可用", async () => {
    api.fetchApprovalInbox.mockRejectedValue(new Error("HTTP 403 panel_denied"))
    render(<ApprovalBell />)
    const btn = await screen.findByTestId("approval-bell")
    expect(screen.queryByTestId("approval-badge")).toBeNull()
    fireEvent.click(btn)
    expect(await screen.findByTestId("approval-error")).toHaveTextContent("审批收件箱不可用")
  })

  it("查看全部只调注入回调（组件不认识路由）", async () => {
    const onOpenAll = vi.fn()
    render(<ApprovalBell onOpenAll={onOpenAll} />)
    fireEvent.click(await screen.findByTestId("approval-bell"))
    fireEvent.click(await screen.findByTestId("approval-open-all"))
    expect(onOpenAll).toHaveBeenCalledTimes(1)
  })

  it("后端逐条裁决失败如实上屏", async () => {
    api.batchDecide.mockResolvedValue({ ok: false, results: [{ record_id: "r1", ok: false, error: "权限不足" }] })
    render(<ApprovalBell />)
    fireEvent.click(await screen.findByTestId("approval-bell"))
    fireEvent.click((await screen.findAllByRole("button", { name: "批准" }))[0])
    expect(await screen.findByTestId("approval-error")).toHaveTextContent("被拒：权限不足")
  })
})
