/**
 * ApprovalBell × ApprovalZone（U2）：审批按钮区必须挂在 Shadow DOM 自治单元里。
 * 不 mock 治理组件/usePanel，走真实 ApprovalZone + useSecurityState（cpPanelsApi 提供常量）。
 */
import { afterEach, describe, expect, it, vi } from "vitest"
import { cleanup, fireEvent, render, screen } from "@testing-library/react"

const SECURITY_STATE = {
  ok: true,
  generated_at: "2026-12-27T00:00:00",
  safe_render: {
    allowed_tags: ["p", "span"],
    csp: { "script-src": "'none'" },
    iframe_sandbox: "allow-same-origin",
    image_proxy_prefix: "/api/cp/image-proxy?url=",
    system_slots: ["system.status"],
    taint_badge: { class: "cp-taint-badge", base_class: "cp-taint-badge--has-bg", attr: "data-cp-taint-source", always_has_background: true },
    approval_zone: {
      class: "cp-approval-zone",
      style: { position: "fixed", "z-index": "2147483000", isolation: "isolate", "pointer-events": "auto" },
      shadow_root: true,
    },
  },
  boundary_words: { enabled: true, never_automated: [], labels: {}, ttl_seconds: 60, max_ttl_seconds: 60, single_action_bound: true, accepts_text_approval: false, store: {} },
  injection_defense: {},
  frontend_contract: { must_not_customize: [], rule: "" },
}

const api = vi.hoisted(() => ({
  fetchApprovalInbox: vi.fn(),
  batchLink: vi.fn(),
  batchDecide: vi.fn(),
  fetchSecurityRenderState: vi.fn(),
}))
vi.mock("@/lib/cpPanelsApi", () => api)

import ApprovalBell from "./ApprovalBell"

afterEach(() => { cleanup(); vi.clearAllMocks() })

it("审批按钮渲染在 Shadow DOM 审批区里（U2）", async () => {
  api.fetchSecurityRenderState.mockResolvedValue(SECURITY_STATE)
  api.fetchApprovalInbox.mockResolvedValue({
    ok: true, count: 1, pending_total: { value: 1 }, inline_hidden: 0,
    items: [{
      record_id: "r1", object_type: "tool", object_id: "obj-1", level: "L2", action: "write",
      description: "待审批", actor: "u", actor_type: "user", manual_required: true,
      created_at: "2026-12-27T10:00:00", risk: "high", batch_key: "k",
      governance: {}, taint: {}, bubble: { visible: true, rule: "r", undo_hint: "u", compensating_action: "" },
    }], batch_groups: [], decision_contract: {},
  })
  const { container } = render(<ApprovalBell />)
  fireEvent.click(await screen.findByTestId("approval-bell"))
  const host = await vi.waitFor(() => {
    const el = container.querySelector('[data-cp-approval-zone="true"]')
    expect(el).toBeTruthy()
    return el as HTMLElement
  })
  expect(host.shadowRoot).toBeTruthy()
  expect(host.getAttribute("data-cp-z-index")).toBe("2147483000")
})
