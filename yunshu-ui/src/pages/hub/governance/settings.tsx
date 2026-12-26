/**
 * 开关中心（TASK-S7-01）—— 治理面板内的第 8 个栏目
 * ==================================================================
 * 契约来源（FROZEN，后端并行实现）：
 *   - `GET  /api/cp/settings`                    → 登记表全量（≈300 项）+ counts/categories
 *   - `POST /api/cp/settings/<key>`              → 200 已生效 / 202 待第二位人工确认
 *   - `POST /api/cp/settings/<key>/confirm`      → 第二位人工确认后生效
 *   - `POST /api/cp/settings/<key>/reset`        → 回到 default
 *
 * 【本页面的四条纪律】
 *   ① **生效来源必须显式上屏**：每行都给出 `source` + `source_label`；
 *      `shadowed_by` 非空时说明"谁存在但没生效"（契约语义：低优先级来源被更高优先级覆盖）。
 *      【L4，2026-09-23】生效来源是代码默认值时，还要说明**配置层给没给这个键**：
 *      契约新增 `config_state` / `config_state_label` 三态
 *      （provided / absent / no_path）。原因：源只有四个 token，于是
 *      「该键没有 config.yaml 口径」与「有口径但 config.yaml 没写这一行」在界面上
 *      都是"代码默认值"，而运维的动作完全不同（后者写一行就能改）。
 *      文案**逐字用后端给的 `config_state_label`**，前端不另造说法。
 *   ② **锁定就要说清原因**：`locked=true` ⇒ 控件禁用 + `locked_reason` **以文本形式**
 *      直接显示在行内（不是只塞进 tooltip）。
 *   ③ **机密只读**：`secret=true` 的行只渲染后端给的**已脱敏** `display_value` 与
 *      `configured` 徽章；没有密码框、没有"显示明文"入口，前端**不自建掩码串**。
 *   ④ **B 级不得直接提交**：先展开确认块（影响面 / 回滚方式 / 生效方式 + 二次认证），
 *      提交后若拿到 202，如实显示"待第二位人工确认"并用返回的 `pending_id` 走确认接口。
 *
 * 【口径纪律（§0.3）】所有数字要么来自 payload（`counts.*` / `categories[].count`），
 *   要么由 payload 的条目派生；缺位一律渲染 "—"，**绝不渲染 0**。
 *
 * 【外壳与折叠组从哪来】`Collapsible` / `PanelShell` 已由 `./components` 统一导出
 *   （S7-01 复核把它们从 index.tsx 私有实现上移到共享模块：本文件若反向 import
 *   index.tsx 会形成环，自建副本又会留下平行实现，上移后两者皆无）。
 */

import {
  useMemo,
  useState,
  type CSSProperties,
  type ReactNode,
} from 'react'
import {
  Clock, KeyRound, Lock, RotateCcw, Search, Unlock, X,
} from 'lucide-react'
import { debounce } from '@/lib/apiClient'
import {
  changeSetting,
  confirmSetting,
  fetchSettings,
  lockBackSetting,
  resetSetting,
  unlockSetting,
} from '@/lib/cpPanelsApi'
import type {
  Metric,
  SettingsChangeResponse,
  SettingsItem,
  SettingsView,
} from '@/lib/cpPanelsTypes'
import { SwitchField } from '@/plugins/schema/fields/SwitchField'
import {
  AbsentBox,
  Collapsible,
  MetricValue,
  PanelHeader,
  PanelShell,
  StatusBadge,
  VirtualList,
  VIRTUAL_SCROLL_THRESHOLD,
  toneForRisk,
  type StatusTone,
} from './components'
import { Button, Input, Select } from '@/components/ui'
import { usePanel } from './usePanel'

// ═══════════════════════════════════════════════════════════
//  常量与映射（**只做展示映射，不做业务判定**）
// ═══════════════════════════════════════════════════════════

/**
 * 风险 → 状态灯五态
 *
 * A 可直接切 ⇒ 绿（`toneForRisk('low')`）；B 需二次确认 ⇒ 黄（`toneForRisk('high')`);
 * C 只读脱敏 ⇒ 灰（只读，不该有"可操作"的暗示）。词表外的值仍交回既有 `toneForRisk`。
 */
export function toneForRiskLevel(risk: string | null | undefined): StatusTone {
  switch (String(risk || '')) {
    case 'A':
      return toneForRisk('low')
    case 'B':
      return toneForRisk('high')
    case 'C':
      return 'gray'
    default:
      // 词表外的取值（如上游给 low/high 等词）沿用既有映射，不自定义新态
      return toneForRisk(risk)
  }
}

/**
 * `shadowed_by` 里出现的低优先级来源的中文说明。
 *
 * 为什么需要：契约只给了**生效来源**的 `source_label`，没有给被覆盖来源的 label；
 * 而"谁存在但没生效"必须说人话。措辞**对齐后端** `resolver.SOURCE_LABELS`，
 * 避免同一来源出现两套说法（这四个键就是契约里 `source` 的封闭取值域）。
 */
const SOURCE_ZH: Record<string, string> = {
  env: '环境变量（运维注入）',
  ui_override: '开关中心覆盖层',
  config: 'config.yaml / 运行时配置',
  default: '代码默认值',
}

/**
 * 配置层三态提示只在**生效来源是代码默认值**时上屏。
 *
 * 为什么限定这一种来源：source=config 时"配置层提供了"已由来源本身说明；
 * source=env / ui_override 时配置层即便提供了也被覆盖（那由 shadowed_by 说明）。
 * 只有 source=default 时，"配置层没提供"与"没有 config 口径"才是必须分辨的两种处境。
 */
const CONFIG_STATE_HINT_SOURCE = 'default'

/* 【2026-11-17 删除】这里原来有 SWITCH_VARS（--mascot-primary #0e7490 / --mascot-error #f87171 …），
   是给"只存在于未被 import 的 theme.css"的变量兜底。现在这些名字在 index.css :root 统一定义为
   语义 token 的别名 ⇒ 本页不再自带一套深青：开关底色与全站同一个主色（原来这一页是 #0e7490）。 */

/** 虚拟滚动行高（仅在 >500 行的分组里启用） */
const ROW_HEIGHT = 136

/**
 * 风险筛选项
 *
 * 只显示契约的 A/B/C 与 payload 计数（`counts.total` / `counts.by_risk`）；
 * 风险的中文说法一律用后端 `risk_label`（行内徽章），芯片不另造措辞。
 */
/** 灰项分类的中文名（与后端 ResolvedSetting.LOCKED_KIND_LABELS 同源；未知值原样显示） */
const LOCKED_KIND_LABELS: Record<string, string> = {
  risk_c_secret: 'C 级密钥（永久只读）',
  risk_c_path: 'C 级路径/端点（永久只读）',
  env_locked: '被 .env 锁定',
  dynamic_family: '动态族（运行时注册）',
  not_editable: '不可改（其它原因）',
}

const RISK_FILTERS: Array<{ id: 'all' | 'A' | 'B' | 'C'; label: string }> = [
  { id: 'all', label: '全部' },
  { id: 'A', label: 'A' },
  { id: 'B', label: 'B' },
  { id: 'C', label: 'C' },
]

// ═══════════════════════════════════════════════════════════
//  工具函数
// ═══════════════════════════════════════════════════════════

/**
 * 把后端的拒绝理由**原样**取出来（绝不改写成自己的措辞）
 *
 * 契约：401/403/400 体为 `{ ok:false, code, message, decision? }`；
 * `lib/apiClient.request()` 把整包塞在 `ApiError.details`，故优先取 `details.message`。
 */
export function settingsDenialMessage(e: unknown): string {
  const err = e as {
    message?: string
    details?: { message?: string; code?: string; decision?: { reason?: string } }
  }
  const body = err?.details
  return body?.message || body?.decision?.reason || err?.message || String(e)
}

/** 拒绝码（契约 `code`，仅用于展示；缺位则空串，不猜） */
export function settingsDenialCode(e: unknown): string {
  const err = e as { details?: { code?: string; decision?: { reason?: string } } }
  return err?.details?.code || ''
}

/** payload 计数 → 可追溯 Metric（缺位返回 null ⇒ MetricValue 渲染 "—"，不渲染 0） */
export function countMetric(
  value: number | null | undefined,
  field: string,
): Metric | null {
  if (value === null || value === undefined) return null
  return {
    value,
    available: true,
    source: `GET /api/cp/settings → counts.${field}`,
    formula: '',
    unit: 'count',
    dataset: '',
    note: '',
    traceable: true,
  }
}

/**
 * 客户端值转换（提交前的输入解析；**服务端校验仍是唯一裁决**）
 *
 * bool ⇒ 布尔；int/float ⇒ 数字；list/json ⇒ JSON（解析失败则按逗号切分）；其余按字符串。
 * 返回 `{ value, error }`：`error` 非空即**不发请求**（这是输入提示，不是后端拒绝理由）。
 */
export function coerceSettingValue(
  type: string,
  raw: string,
): { value: unknown; error: string } {
  const t = String(type || '').toLowerCase()
  const text = raw.trim()
  if (t === 'bool' || t === 'boolean') {
    if (['true', '1', 'on', 'yes'].includes(text.toLowerCase())) return { value: true, error: '' }
    if (['false', '0', 'off', 'no'].includes(text.toLowerCase())) return { value: false, error: '' }
    return { value: null, error: '请输入 true / false' }
  }
  if (t === 'int' || t === 'integer') {
    const n = Number(text)
    if (text === '' || !Number.isInteger(n)) return { value: null, error: '请输入整数' }
    return { value: n, error: '' }
  }
  if (t === 'float' || t === 'number' || t === 'double') {
    const n = Number(text)
    if (text === '' || Number.isNaN(n)) return { value: null, error: '请输入数字' }
    return { value: n, error: '' }
  }
  if (t === 'list' || t === 'array' || t === 'csv' || t === 'json') {
    try {
      return { value: JSON.parse(text), error: '' }
    } catch {
      return {
        value: text.split(',').map((s) => s.trim()).filter(Boolean),
        error: '',
      }
    }
  }
  return { value: raw, error: '' }
}

/** 该条目是否**必须先过确认块**（B 级 / 需要二次认证 / 需要双人） */
export function needsConfirmStep(item: SettingsItem): boolean {
  return item.risk === 'B' || item.requires_second_factor || item.requires_dual_approval
}

/** 需要确认的**理由**（逐条取自 payload 字段，不臆断） */
export function confirmReasons(item: SettingsItem): string[] {
  const reasons: string[] = []
  if (item.risk === 'B') reasons.push('风险 B 级')
  if (item.requires_second_factor) reasons.push('需二次认证')
  if (item.requires_dual_approval) reasons.push('需双人确认')
  return reasons.length > 0 ? reasons : ['需先确认']
}

/** 该条目是否存在可撤销的 `ui_override`（决定"重置"按钮是否出现/筛选口径） */
function hasOverride(item: SettingsItem): boolean {
  return item.source === 'ui_override' || (item.shadowed_by || []).includes('ui_override')
}

/**
 * 是否为"重置成功"回执
 *
 * 两侧形状都认：契约文档给顶层 `reset:true`；实现（service.ChangeOutcome）给
 * `receipt.reset === true`。
 */
export function isResetOutcome(resp: SettingsChangeResponse): boolean {
  return resp.reset === true || resp.receipt?.reset === true
}

/** 变更后的展示值：优先 `item.display_value`（实现形状），再退到顶层字段 */
export function outcomeDisplayValue(
  resp: SettingsChangeResponse,
  fallback?: SettingsItem,
): string {
  const fromItem = resp.item?.display_value
  if (fromItem !== undefined && fromItem !== '') return fromItem
  if (resp.display_value !== undefined && resp.display_value !== '') return resp.display_value
  if (resp.new !== undefined && resp.new !== null) return String(resp.new)
  return fallback?.display_value || '—'
}

// ═══════════════════════════════════════════════════════════
//  小件
// ═══════════════════════════════════════════════════════════

/**
 * 面板壳（**复用既有 `PanelShell`**，不自建副本）
 *
 * S7-01 复核发现：本文件早期版本把 `index.tsx` 的 `PanelShell` **整段复制**了一份
 * （平行实现，违反"不重造"），现改为导出复用——加载中 / 错误条 / 刷新按钮三处
 * 只剩一份实现。
 */
function SettingsShell({
  loading,
  error,
  reload,
  children,
}: {
  loading: boolean
  error: string
  reload: () => void
  children: ReactNode
}) {
  return (
    <PanelShell loading={loading} error={error} reload={reload}>
      {children}
    </PanelShell>
  )
}

/** 分类折叠组（带"筛选后 / 登记表"两个计数） */
/**
 * 分类折叠组（**复用既有 `Collapsible`**，只补开关中心特有的头部计数）
 *
 * 说明：本组件早期版本把 `Collapsible` 的折叠机制又实现了一遍（平行实现），
 * 现改为薄封装——折叠/箭头/`aria-expanded` 只有一份实现；开关中心的差异只有
 * 「筛选后 N 项 / 登记表 M 项」这个计数文案与"筛选时强制展开"。
 */
function CategoryGroup({
  id,
  label,
  shown,
  declared,
  resetToken,
  children,
}: {
  id: string
  label: string
  shown: number
  declared?: number
  /** 筛选条件指纹：**变化时重挂**该分组（回到默认展开），但展开/收起仍归用户 */
  resetToken: string
  children: ReactNode
}) {
  const subtitle = declared !== undefined && declared !== shown
    ? `${shown} 项（登记表 ${declared} 项）`
    : `${shown} 项`
  return (
    <div className="mb-2" data-cp-settings-category={id}>
      {/* 【2026-11-22 修】原来传 forceOpen={filtering} ⇒ expanded = forceOpen || open，
          选了 A/B/C（或输入搜索词、勾「只看已覆盖」）之后点标题只翻内部 state、界面不动
          （Owner 实报：「全部」能收起，A/B/C 不能）。现在改成 **key 重挂**：筛选条件一变就
          回到默认展开（保留"筛选后结果不藏着"的原意），之后用户点标题照常收起/展开。 */}
      <Collapsible
        key={resetToken}
        title={label}
        subtitle={subtitle}
        defaultOpen
      >
        <div className="p-2" data-cp-category-count={id}>
          {children}
        </div>
      </Collapsible>
    </div>
  )
}

/** 机密项：只渲染后端给的脱敏串 + 是否已配置（**没有输入框、没有 reveal**） */
function SecretValue({ item }: { item: SettingsItem }) {
  return (
    <div className="flex items-center gap-2" data-cp-secret-value={item.key}>
      <StatusBadge tone={item.configured ? 'green' : 'gray'}>
        {item.configured ? '已配置' : '未配置'}
      </StatusBadge>
      <span className="max-w-[220px] truncate font-mono text-caption text-slate-400">
        {item.display_value}
      </span>
    </div>
  )
}

/** 生效来源行（含 shadowed_by 说明） */
function SourceLine({ item }: { item: SettingsItem }) {
  const shadowed = item.shadowed_by || []
  return (
    <span className="flex flex-wrap items-center gap-1.5">
      <span
        className="rounded-sm border border-slate-700 bg-slate-950/60 px-1.5 py-0.5 text-micro text-slate-300"
        data-cp-setting-source={item.source}
        title={`生效来源 ${item.source}`}
      >
        来源：{item.source_label || item.source}
      </span>
      {/* 契约的四个来源 token 也直接可见，避免只有中文别名时无法对账 */}
      <span className="font-mono text-micro text-slate-500">{item.source}</span>
      {/* L4：生效来源是代码默认值时，如实说明配置层给没给这个键（文案来自后端） */}
      {item.source === CONFIG_STATE_HINT_SOURCE && item.config_state_label && (
        <span
          className="rounded-sm border border-slate-800 bg-slate-900/60 px-1.5 py-0.5 text-micro text-slate-400"
          data-cp-setting-config-state={item.config_state || 'unknown'}
        >
          {item.config_state_label}
        </span>
      )}
      {shadowed.length > 0 && (
        <span
          className="rounded-sm border border-amber-900 bg-amber-500/10 px-1.5 py-0.5 text-micro text-amber-300"
          data-cp-shadowed-note={item.key}
        >
          当前被 {item.source_label || item.source}（{item.source}）覆盖：
          {shadowed.map((s) => `${SOURCE_ZH[s] || s}(${s})`).join('、')} 存在但未生效
        </span>
      )}
    </span>
  )
}

/** 单行渲染所需的全部状态与回调（**一个 prop 打包，避免十几次透传**） */
interface RowCtx {
  busyKey: string
  resetBusyKey: string
  /** 正在解锁的键（解锁要写 .env，按钮期间禁用整行） */
  unlockBusyKey: string
  /** 正在重新锁定的键 */
  lockBackBusyKey: string
  editingKey: string
  drafts: Record<string, string>
  boolDrafts: Record<string, boolean>
  secondFactor: string
  reason: string
  feedback: Record<string, SettingsChangeResponse>
  errors: Record<string, string>
  onToggle: (item: SettingsItem, next: boolean) => void
  /** 枚举项（choices 非空）＝排它单选：选中即提交（B 级仍走确认块） */
  onSelect: (item: SettingsItem, next: string) => void
  /** 文本型（int/float/str/json/list/regex）**A 级**的显式提交：回车或点「保存」 */
  onSubmitText: (item: SettingsItem) => void
  onOpenConfirm: (item: SettingsItem) => void
  onCloseConfirm: () => void
  onSubmitConfirm: (item: SettingsItem) => void
  onConfirmPending: (item: SettingsItem, pendingId: string) => void
  onReset: (item: SettingsItem) => void
  /** 解锁 A/B 级灰项（值先写覆盖层、再注释 .env 行，后端复核值不变） */
  onUnlock: (item: SettingsItem) => void
  /** 重新锁定：恢复 .env 行 + 删覆盖层（解锁的反向操作） */
  onLockBack: (item: SettingsItem) => void
  onDraft: (key: string, value: string) => void
  onBoolDraft: (key: string, value: boolean) => void
  onSecondFactor: (value: string) => void
  onReason: (value: string) => void
}

/** 单个开关行 */
function SettingRow({ item, ctx }: { item: SettingsItem; ctx: RowCtx }) {
  const busy =
    ctx.busyKey === item.key || ctx.resetBusyKey === item.key
    || ctx.unlockBusyKey === item.key || ctx.lockBackBusyKey === item.key
  const locked = item.locked || !item.editable
  const confirmFirst = needsConfirmStep(item)
  const feedback = ctx.feedback[item.key]
  const error = ctx.errors[item.key]
  const editing = ctx.editingKey === item.key
  // 枚举项（后端 validator.kind === 'enum'）：**排它单选** —— 同一时刻只能有一个值生效
  const validatorChoices = (item.validator as unknown as { choices?: unknown } | undefined)?.choices
  const choices =
    item.validator && item.validator.kind === 'enum' && Array.isArray(validatorChoices)
      ? (validatorChoices as string[])
      : []
  // 每个选项的一句说明（后端给；键 = 选项值）——「开关都给注上相应说明」在 enum 上的落点
  const choiceNotes =
    (item.validator as unknown as { choice_notes?: Record<string, string> } | undefined)?.choice_notes || {}
  const selectValue = ctx.drafts[item.key] ?? String(item.display_value ?? '')

  // ── 控件 ──────────────────────────────────────────────
  let control: ReactNode
  if (item.secret) {
    control = <SecretValue item={item} />
  } else if (item.type === 'bool') {
    control = (
      <div className="flex flex-col items-end gap-1">
        <SwitchField
          value={item.value === true}
          disabled={locked || busy || confirmFirst}
          onChange={(next) => ctx.onToggle(item, next)}
          label="当前值"
        />
        {item.display_value !== '' && (
          <span className="font-mono text-micro text-slate-500" data-cp-setting-value={item.key}>
            {item.display_value}
          </span>
        )}
      </div>
    )
  } else if (locked) {
    control = (
      <span className="font-mono text-caption text-slate-500" data-cp-setting-value={item.key}>
        {item.display_value}
      </span>
    )
  } else if (choices.length > 0) {
    control = (
      <div className="flex flex-col items-end gap-0.5">
        <div className="flex items-center gap-1.5">
        <div className="w-44">
          <Select
            aria-label={`${item.key} 的值`}
            data-cp-setting-select={item.key}
            size="xs"
            value={selectValue}
            defaultValue={undefined}
            onChange={(next) => {
              if (confirmFirst) {
                ctx.onOpenConfirm(item)
                ctx.onDraft(item.key, next)
              } else {
                // 先落草稿（让单选与说明立刻跟着走），再提交；回读成功后以服务端值为准
                ctx.onDraft(item.key, next)
                ctx.onSelect(item, next)
              }
            }}
            disabled={busy || editing}
            hidePlaceholder
            options={(() => {
              const cur = String(ctx.drafts[item.key] ?? item.display_value ?? '')
              const list = choices.includes(cur) ? choices : [cur, ...choices]
              return list.map((c) => ({ value: c, label: c === '' ? '（未设置）' : c }))
            })()}
          />
        </div>
        <span className="text-micro text-slate-600">排它单选</span>
        </div>
        {choiceNotes[selectValue] ? (
          <span
            className="max-w-[26rem] text-right text-micro leading-relaxed text-slate-500"
            data-cp-setting-choice-note={item.key}
          >
            {choiceNotes[selectValue]}
          </span>
        ) : null}
      </div>
    )
  } else {
    // 【2026-12-09 实伤】此前文本型 A 级设置**只有输入框、没有任何提交动作**：
    // 改完既没有「保存」按钮、回车也不提交（B 级有二次确认弹窗兜住，A 级 269 个全存不了，
    // 包括 CP_TAKEAWAY_BACKUP_AT / CP_TAKEAWAY_BACKUP_DIR）。这里补：回车提交 + 改动后出现「保存」。
    const draft = ctx.drafts[item.key]
    const dirty = draft !== undefined && draft !== String(item.display_value ?? '')
    control = (
      <div className="flex items-center gap-1.5">
        <Input
          type="text"
          aria-label={`${item.key} 的值`}
          data-cp-setting-input={item.key}
          value={draft ?? String(item.display_value ?? '')}
          onChange={(e) => ctx.onDraft(item.key, e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); ctx.onSubmitText(item) } }}
          disabled={busy || confirmFirst}
          size="xs"
          className="w-40"
          inputClassName="font-mono"
        />
        {dirty && (
          <Button
            type="button"
            variant="accent"
            size="xs"
            data-cp-setting-save={item.key}
            disabled={busy}
            onClick={() => ctx.onSubmitText(item)}
            hint="保存这一项（等同按回车）；A 级设置直接生效"
            aria-label={`${item.key} 保存`}
          >
            保存
          </Button>
        )}
      </div>
    )
  }

  return (
    <div
      className={`mb-1.5 rounded-lg border px-3 py-2 ${
        locked
          ? 'border-slate-800/80 bg-slate-950/40 opacity-60'
          : 'border-slate-800 bg-slate-900/50'
      }`}
      data-cp-setting-key={item.key}
      data-cp-setting-locked={String(item.locked)}
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          {/* 标识行：key + 风险 + 生效来源 + 重启/仅 env 标记 */}
          <div className="flex flex-wrap items-center gap-1.5">
            <code className="font-mono text-xs text-cyan-300">{item.key}</code>
            <StatusBadge tone={toneForRiskLevel(item.risk)}>
              {item.risk_label || item.risk}
            </StatusBadge>
            <SourceLine item={item} />
            {item.needs_restart && (
              <span
                className="rounded-sm border border-amber-800 bg-amber-500/10 px-1.5 py-0.5 text-micro text-amber-300"
                data-cp-needs-restart={item.key}
              >
                需重启
              </span>
            )}
            {item.env_only && (
              <span
                className="rounded-sm border border-slate-700 px-1.5 py-0.5 text-micro text-slate-400"
                data-cp-env-only={item.key}
              >
                仅支持环境变量
              </span>
            )}
            {item.locked && (
              <span
                className="inline-flex items-center gap-1 rounded-sm border border-slate-700 px-1.5 py-0.5 text-micro text-slate-400"
                data-cp-locked={item.key}
              >
                <Lock size={9} /> 已锁定
              </span>
            )}
            {item.secret && (
              <span
                className="inline-flex items-center gap-1 rounded-sm border border-slate-700 px-1.5 py-0.5 text-micro text-slate-400"
                data-cp-secret={item.key}
              >
                <KeyRound size={9} /> 只读脱敏
              </span>
            )}
          </div>

          {item.description && (
            <p className="mt-0.5 text-xs text-slate-400">{item.description}</p>
          )}

          <div className="mt-0.5 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-micro text-slate-500">
            <span data-cp-default={item.key}>
              默认值：{item.default === null || item.default === undefined ? '—' : String(item.default)}
            </span>
            <span>生效方式：{item.effect_label || item.effect}</span>
            {item.config_path && <span className="font-mono">config: {item.config_path}</span>}
            {item.env_name && <span className="font-mono">env: {item.env_name}{item.env_present ? '（已设置）' : ''}</span>}
            {item.owner_module && <span className="font-mono">归属: {item.owner_module}</span>}
            <span className="font-mono">type: {item.type}</span>
          </div>

          {/* ① 锁定 ⇒ 原因必须**以文本**出现在行内 */}
          {item.locked && item.locked_reason && (
            <div
              className="mt-1 flex items-start gap-1 text-caption text-slate-400"
              data-cp-locked-reason={item.key}
            >
              <Lock size={10} className="mt-0.5 shrink-0" />
              <span>锁定原因：{item.locked_reason}</span>
            </div>
          )}

          {/* ①b 【2026-12-02】灰项分类 + 解锁提示（口径 §11.45.4 第 4 条） */}
          {item.locked && (
            <div
              className="mt-1 flex flex-wrap items-center gap-2 text-caption text-slate-400"
              data-cp-locked-kind={item.key}
            >
              {item.locked_kind && (
                <span className="rounded-sm border border-slate-700 px-1.5 py-0.5 text-micro text-slate-300">
                  {LOCKED_KIND_LABELS[item.locked_kind] || item.locked_kind}
                </span>
              )}
              {item.unlock_hint && <span className="min-w-0 flex-1">{item.unlock_hint}</span>}
              {item.unlockable && (
                <Button
                  type="button"
                  variant="default"
                  size="xs"
                  disabled={busy}
                  data-cp-unlock={item.key}
                  title="解锁会先把这个值写进覆盖层，再注释 .env 里那一行（原值保留在注释里），并复核生效值不变"
                  onClick={() => ctx.onUnlock(item)}
                >
                  <KeyRound size={9} />
                  {ctx.unlockBusyKey === item.key ? '解锁中…' : '解锁'}
                </Button>
              )}
            </div>
          )}

          {/* ①c 「解锁」的反向操作：.env 行被注释过的项给「重新锁定」 */}
          {item.env_unlocked && (
            <div className="mt-1 flex flex-wrap items-center gap-2 text-caption text-slate-400"
                 data-cp-env-unlocked={item.key}>
              <span>该项已从 .env 解锁（那行被注释，值在覆盖层）</span>
              <Button
                type="button"
                variant="default"
                size="xs"
                disabled={busy}
                data-cp-lockback={item.key}
                title="恢复 .env 那一行并删除覆盖层，回到解锁前（.env 重新成为权威来源）"
                onClick={() => ctx.onLockBack(item)}
              >
                <Lock size={9} />
                {ctx.lockBackBusyKey === item.key ? '重新锁定中…' : '重新锁定'}
              </Button>
            </div>
          )}

          {/* ② 机密只读说明（来源：后端 read_only_notice） */}
          {item.secret && item.masked && (
            <div className="mt-1 text-micro text-slate-500" data-cp-masked-note={item.key}>
              机密项：仅显示后端脱敏串（明文不返回，前端无重现入口）
            </div>
          )}

          {/* ③ 需要先确认再提交（B 级 / 需二次认证 / 需双人）：理由取自 payload 字段 */}
          {!item.secret && confirmFirst && !locked && (
            <div className="mt-1 flex items-center gap-2">
              <span className="text-micro text-amber-400/80">
                {confirmReasons(item).join(' + ')}：不能直接提交，请展开确认块
              </span>
              <Button type="button" onClick={() => (editing ? ctx.onCloseConfirm() : ctx.onOpenConfirm(item))} disabled={busy} data-cp-open-confirm={item.key} variant="default" size="xs">
                {editing ? '收起确认' : '修改（需确认）'}
              </Button>
            </div>
          )}

          {/* ④ 重置（仅有 ui_override 可撤时出现；就地调用 reset 端点） */}
          {!item.secret && hasOverride(item) && (
            <Button type="button" onClick={() => ctx.onReset(item)} disabled={busy || !item.editable} data-cp-reset={item.key} variant="accent" size="xs">
              <RotateCcw size={9} />
              {ctx.resetBusyKey === item.key ? '重置中…' : '重置为默认'}
            </Button>
          )}

          {error && (
            <div
              className="mt-1 rounded-sm border border-red-900/60 bg-red-950/40 px-2 py-1 text-caption text-red-300"
              data-cp-error={item.key}
            >
              {error}
            </div>
          )}

          {feedback && feedback.pending && (
            <div
              className="mt-1 rounded-sm border border-amber-800 bg-amber-500/10 px-2 py-1.5 text-caption text-amber-200"
              data-cp-pending={item.key}
            >
              <div className="flex items-center gap-1 font-medium">
                <Clock size={11} /> 待第二位人工确认（applied=false, pending=true）
              </div>
              {/* 后端原文，前端不改写 */}
              <div className="mt-0.5">{feedback.message}</div>
              <div className="mt-0.5 font-mono text-micro">
                pending_id：{feedback.pending_id || '—'}
              </div>
              <div className="mt-1 flex flex-wrap items-center gap-1.5">
                <Input type="text" aria-label={`${item.key} 确认二次认证码`} data-cp-confirm-second-factor={item.key} value={ctx.secondFactor} onChange={(e) => ctx.onSecondFactor(e.target.value)} placeholder="另一位人工的二次认证码" size="xs" className="w-40" />
                <Input type="text" aria-label={`${item.key} 确认理由`} data-cp-confirm-reason={item.key} value={ctx.reason} onChange={(e) => ctx.onReason(e.target.value)} placeholder="确认理由" size="xs" className="w-40" />
                <Button type="button" onClick={() => ctx.onConfirmPending(item, feedback.pending_id || '')} disabled={busy || !feedback.pending_id} data-cp-confirm-submit={item.key} variant="default" size="xs">
                  <Unlock size={10} /> 由另一位人工确认并生效
                </Button>
              </div>
            </div>
          )}

          {feedback && feedback.applied && (
            <div
              className="mt-1 rounded-sm border border-emerald-900 bg-emerald-500/10 px-2 py-1 text-caption text-emerald-300"
              data-cp-applied={item.key}
            >
              已生效：{item.key} → {outcomeDisplayValue(feedback, item)}
              （生效来源 {feedback.source || '—'}；
              {feedback.effect_label ? `生效方式 ${feedback.effect_label}` : ''}
              {feedback.audit?.seq !== undefined ? `；审计 #${feedback.audit.seq}` : ''}）
            </div>
          )}

          {feedback && isResetOutcome(feedback) && (
            <div
              className="mt-1 rounded-sm border border-sky-900 bg-sky-500/10 px-2 py-1 text-caption text-sky-300"
              data-cp-reset-done={item.key}
            >
              已重置为默认：{item.key} → {outcomeDisplayValue(feedback, item)}
              （生效来源 {feedback.source || 'default'}）
            </div>
          )}

          {/* 未生效但成功的回执（如"该开关没有覆盖层记录，无需重置"）——后端原文 */}
          {feedback && !feedback.pending && !feedback.applied && !isResetOutcome(feedback) && (
            <div
              className="mt-1 rounded-sm border border-slate-700 bg-slate-950/60 px-2 py-1 text-caption text-slate-300"
              data-cp-noop={item.key}
            >
              {feedback.message || '后端未返回可读回执'}
            </div>
          )}

          {/* ⑤ 提交前确认块（影响面 / 回滚方式 / 生效方式 + 二次认证） */}
          {editing && (
            <div
              className="mt-2 space-y-1 rounded-sm border border-amber-900/70 bg-slate-950/70 px-2 py-2"
              data-cp-confirm-panel={item.key}
            >
              <div className="text-caption font-medium text-amber-200">
                提交前确认（{item.risk_label || item.risk}）
              </div>
              {item.impact ? (
                <div className="text-caption text-slate-300" data-cp-impact={item.key}>
                  影响面：{item.impact}
                </div>
              ) : (
                <AbsentBox label="影响面" reason="后端未提供 impact" />
              )}
              {item.rollback ? (
                <div className="text-caption text-slate-300" data-cp-rollback={item.key}>
                  回滚方式：{item.rollback}
                </div>
              ) : (
                <AbsentBox label="回滚方式" reason="后端未提供 rollback" />
              )}
              <div className="text-caption text-slate-300" data-cp-effect={item.key}>
                生效方式：{item.effect_label || item.effect}
              </div>

              <div className="flex flex-wrap items-center gap-2 pt-1">
                {item.type === 'bool' ? (
                  <div className="w-32">
                    <SwitchField
                      value={ctx.boolDrafts[item.key] ?? item.value === true}
                      onChange={(next) => ctx.onBoolDraft(item.key, next)}
                      label="提交值"
                    />
                  </div>
                ) : (
                  <Input type="text" aria-label={`${item.key} 提交值`} data-cp-confirm-value={item.key} value={ctx.drafts[item.key] ?? String(item.display_value ?? '')} onChange={(e) => ctx.onDraft(item.key, e.target.value)} size="xs" className="w-40" inputClassName="font-mono" />
                )}
                <Input type="text" aria-label={`${item.key} 二次认证码`} data-cp-second-factor={item.key} value={ctx.secondFactor} onChange={(e) => ctx.onSecondFactor(e.target.value)} placeholder="二次认证码" size="xs" className="w-36" />
                <Input type="text" aria-label={`${item.key} 变更理由`} data-cp-reason={item.key} value={ctx.reason} onChange={(e) => ctx.onReason(e.target.value)} placeholder="变更理由（审计留痕）" size="xs" className="w-44" />
                <Button type="button" onClick={() => ctx.onSubmitConfirm(item)} disabled={busy} data-cp-submit={item.key} variant="accent" size="xs">
                  提交变更
                </Button>
                <Button type="button" onClick={ctx.onCloseConfirm} disabled={busy} data-cp-cancel={item.key} variant="default" size="xs">
                  取消
                </Button>
              </div>
            </div>
          )}
        </div>

        <div className="shrink-0">{control}</div>
      </div>
    </div>
  )
}

// ═══════════════════════════════════════════════════════════
//  面板主体
// ═══════════════════════════════════════════════════════════

export interface SettingsPanelProps {
  /** 搜索防抖窗口（毫秒）；默认 250，测试可调小 */
  searchDebounceMs?: number
}

/**
 * 首屏搜索词：从 hash 的 query 里取 `q`（深链形如
 * `#/workbench?panel=governance/settings&q=CP_TAKEAWAY_BACKUP_`）。
 *
 * 【为什么要这个】带走页「每日备份 · 修改」要落到本页并直接筛出 8 个
 * CP_TAKEAWAY_BACKUP_* 开关；不预填的话用户还得自己再输一遍前缀。
 * 纯函数（不读全局），非法/空 hash 一律返回空串 —— 不新增分类筛选，
 * 只是把地址栏里已有的意图接上。
 */
export function settingsBootQuery(hash: string): string {
  const raw = String(hash || '')
  const i = raw.indexOf('?')
  if (i < 0) return ''
  try {
    return (new URLSearchParams(raw.slice(i + 1)).get('q') || '').trim()
  } catch {
    return ''
  }
}

/**
 * 开关中心
 *
 * 结构与数据流：
 *   一次 `GET /api/cp/settings` ⇒ 客户端筛选（关键词 + 风险 + 只看已覆盖）
 *   ⇒ 按 `categories` 顺序分组折叠 ⇒ 行内编辑（A 直切 / B 先确认）
 *   ⇒ 写动作走 `POST /api/cp/settings/<key>`，第二人走 `/confirm`，撤销走 `/reset`。
 */
export function SettingsPanel({ searchDebounceMs = 250 }: SettingsPanelProps) {
  const { data, loading, error, reload } = usePanel<SettingsView>(
    () => fetchSettings(),
    [],
  )

  // 深链预填：只在**首次挂载**读一次 hash（之后不再用地址栏覆盖用户输入）
  const bootQuery = useState(() => settingsBootQuery(
    typeof window !== 'undefined' ? window.location.hash : '',
  ))[0]
  const [query, setQuery] = useState(bootQuery)
  const [needle, setNeedle] = useState(bootQuery)
  const [risk, setRisk] = useState<'all' | 'A' | 'B' | 'C'>('all')
  const [onlyOverride, setOnlyOverride] = useState(false)
  // 【2026-12-02】只看可改：235 个灰项里，Owner 真正要改的往往只有可改的那 433 项
  const [onlyEditable, setOnlyEditable] = useState(false)
  const [unlockBusyKey, setUnlockBusyKey] = useState('')
  const [lockBackBusyKey, setLockBackBusyKey] = useState('')

  const [busyKey, setBusyKey] = useState('')
  const [resetBusyKey, setResetBusyKey] = useState('')
  const [editingKey, setEditingKey] = useState('')
  const [drafts, setDrafts] = useState<Record<string, string>>({})
  const [boolDrafts, setBoolDrafts] = useState<Record<string, boolean>>({})
  const [secondFactor, setSecondFactor] = useState('')
  const [reason, setReason] = useState('')
  const [feedback, setFeedback] = useState<Record<string, SettingsChangeResponse>>({})
  const [errors, setErrors] = useState<Record<string, string>>({})

  // 防抖：复用 lib/apiClient 的 debounce（不引第三方）
  const commitSearch = useMemo(
    () => debounce((value: string) => setNeedle(value), searchDebounceMs),
    [searchDebounceMs],
  )

  const items = useMemo(() => data?.items || [], [data])
  const categories = useMemo(() => data?.categories || [], [data])

  // ── 客户端筛选 ─────────────────────────────────────────
  const filtered = useMemo(() => {
    const q = needle.trim().toLowerCase()
    return items.filter((it) => {
      if (risk !== 'all' && it.risk !== risk) return false
      // "已覆盖" 与行内"重置为默认"用同一判定：存在 ui_override（生效或存在但被覆盖）
      if (onlyOverride && !hasOverride(it)) return false
      if (onlyEditable && !it.editable) return false
      if (!q) return true
      return [
        it.key,
        it.description,
        it.category,
        it.category_label,
        it.source_label,
        it.owner_module,
      ]
        .join(' ')
        .toLowerCase()
        .includes(q)
    })
  }, [items, needle, risk, onlyOverride, onlyEditable])

  // ── 分组（顺序取 payload 的 categories，未登记的类别追加在后）──
  const groups = useMemo(() => {
    const byCat = new Map<string, SettingsItem[]>()
    filtered.forEach((it) => {
      const id = it.category || 'uncategorized'
      const arr = byCat.get(id)
      if (arr) arr.push(it)
      else byCat.set(id, [it])
    })
    const declaredOrder = categories.map((c) => c.id)
    const ids = [
      ...declaredOrder.filter((id) => byCat.has(id)),
      ...[...byCat.keys()].filter((id) => !declaredOrder.includes(id)),
    ]
    return ids.map((id) => {
      const rows = byCat.get(id) as SettingsItem[]
      const meta = categories.find((c) => c.id === id)
      return {
        id,
        label: meta?.label || rows[0]?.category_label || id,
        declared: meta?.count,
        rows,
      }
    })
  }, [filtered, categories])

  // ── 写动作 ─────────────────────────────────────────────
  const submitValue = async (item: SettingsItem, value: unknown) => {
    setBusyKey(item.key)
    setErrors((prev) => ({ ...prev, [item.key]: '' }))
    try {
      const resp = await changeSetting(item.key, {
        value,
        second_factor: secondFactor || undefined,
        reason: reason || undefined,
      })
      setFeedback((prev) => ({ ...prev, [item.key]: resp }))
      setEditingKey('')
      // 只有"真的生效了"才回读登记表（202 待确认时保持现场，等第二人确认）
      if (resp.applied) {
        // 【2026-12-09】提交成功后清掉草稿：否则输入框仍显示旧草稿，把刚生效的新值盖住
        setDrafts((prev) => {
          if (!(item.key in prev)) return prev
          const next = { ...prev }
          delete next[item.key]
          return next
        })
        reload()
      }
    } catch (e) {
      const code = settingsDenialCode(e)
      setErrors((prev) => ({
        ...prev,
        [item.key]: code ? `[${code}] ${settingsDenialMessage(e)}` : settingsDenialMessage(e),
      }))
    } finally {
      setBusyKey('')
    }
  }

  const onSubmitConfirm = (item: SettingsItem) => {
    if (item.type === 'bool') {
      void submitValue(item, boolDrafts[item.key] ?? item.value === true)
      return
    }
    const coerced = coerceSettingValue(item.type, drafts[item.key] ?? String(item.display_value ?? ''))
    if (coerced.error) {
      const message = coerced.error
      setErrors((prev) => ({ ...prev, [item.key]: message }))
      return
    }
    void submitValue(item, coerced.value)
  }

  const onConfirmPending = async (item: SettingsItem, pendingId: string) => {
    setBusyKey(item.key)
    setErrors((prev) => ({ ...prev, [item.key]: '' }))
    try {
      const resp = await confirmSetting(item.key, {
        pending_id: pendingId,
        second_factor: secondFactor || undefined,
        reason: reason || undefined,
      })
      setFeedback((prev) => ({ ...prev, [item.key]: resp }))
      if (resp.applied) reload()
    } catch (e) {
      const code = settingsDenialCode(e)
      setErrors((prev) => ({
        ...prev,
        [item.key]: code ? `[${code}] ${settingsDenialMessage(e)}` : settingsDenialMessage(e),
      }))
    } finally {
      setBusyKey('')
    }
  }

  const onReset = async (item: SettingsItem) => {
    setResetBusyKey(item.key)
    setErrors((prev) => ({ ...prev, [item.key]: '' }))
    try {
      const resp = await resetSetting(item.key)
      setFeedback((prev) => ({ ...prev, [item.key]: resp }))
      reload()
    } catch (e) {
      const code = settingsDenialCode(e)
      setErrors((prev) => ({
        ...prev,
        [item.key]: code ? `[${code}] ${settingsDenialMessage(e)}` : settingsDenialMessage(e),
      }))
    } finally {
      setResetBusyKey('')
    }
  }

  /** 解锁 A/B 级灰项：写文件动作，先确认再发（后端还要 confirm=true） */
  const onUnlock = async (item: SettingsItem) => {
    const ok = window.confirm(
      '解锁 ' + item.key + '：\n' +
      '1) 当前值先写进开关中心覆盖层；\n' +
      '2) 再把 .env 里那一行注释掉（原值保留在注释里，可点「重新锁定」恢复）；\n' +
      '3) 后端复核解锁前后生效值一致，不一致会自动回滚。\n\n继续？',
    )
    if (!ok) return
    setUnlockBusyKey(item.key)
    setErrors((prev) => ({ ...prev, [item.key]: '' }))
    try {
      const resp = await unlockSetting(item.key, { reason: '开关中心手动解锁' })
      if (!resp.ok) {
        setErrors((prev) => ({ ...prev, [item.key]: resp.error || resp.code || '解锁失败' }))
      }
      reload()
    } catch (e) {
      const code = settingsDenialCode(e)
      setErrors((prev) => ({
        ...prev,
        [item.key]: code ? '[' + code + '] ' + settingsDenialMessage(e) : settingsDenialMessage(e),
      }))
    } finally {
      setUnlockBusyKey('')
    }
  }

  /** 重新锁定（解锁的反向）：恢复 .env 行 + 删覆盖层 */
  const onLockBack = async (item: SettingsItem) => {
    const ok = window.confirm(
      '重新锁定 ' + item.key + '：\n' +
      '1) 把 .env 里那行 #[unlocked] 注释恢复成配置行；\n' +
      '2) 删掉覆盖层记录（.env 重新成为权威来源）。\n\n继续？',
    )
    if (!ok) return
    setLockBackBusyKey(item.key)
    setErrors((prev) => ({ ...prev, [item.key]: '' }))
    try {
      const resp = await lockBackSetting(item.key)
      if (!resp.ok) {
        setErrors((prev) => ({ ...prev, [item.key]: '重新锁定失败（详见服务日志）' }))
      }
      reload()
    } catch (e) {
      const code = settingsDenialCode(e)
      setErrors((prev) => ({
        ...prev,
        [item.key]: code ? '[' + code + '] ' + settingsDenialMessage(e) : settingsDenialMessage(e),
      }))
    } finally {
      setLockBackBusyKey('')
    }
  }

  const onOpenConfirm = (item: SettingsItem) => {
    setEditingKey(item.key)
    setDrafts((prev) => ({ ...prev, [item.key]: String(item.display_value ?? '') }))
    setBoolDrafts((prev) => ({ ...prev, [item.key]: item.value === true }))
  }

  const ctx: RowCtx = {
    busyKey,
    resetBusyKey,
    unlockBusyKey,
    lockBackBusyKey,
    editingKey,
    drafts,
    boolDrafts,
    secondFactor,
    reason,
    feedback,
    errors,
    onToggle: (item, next) => void submitValue(item, next),
    onSelect: (item, next) => void submitValue(item, next),
    // 文本型 A 级：回车/保存 → 同一个提交口（内部做 coerce + 校验报错）
    onSubmitText: (item) => onSubmitConfirm(item),
    onOpenConfirm,
    onCloseConfirm: () => setEditingKey(''),
    onSubmitConfirm,
    onConfirmPending: (item, pendingId) => void onConfirmPending(item, pendingId),
    onReset: (item) => void onReset(item),
    onUnlock: (item) => void onUnlock(item),
    onLockBack: (item) => void onLockBack(item),
    onDraft: (key, value) => setDrafts((prev) => ({ ...prev, [key]: value })),
    onBoolDraft: (key, value) => setBoolDrafts((prev) => ({ ...prev, [key]: value })),
    onSecondFactor: setSecondFactor,
    onReason: setReason,
  }

  const counts = data?.counts
  const filtering = needle.trim() !== '' || risk !== 'all' || onlyOverride || onlyEditable
  // 筛选指纹（2026-11-22）：分组以它为 key ⇒ 条件一变就重新展开；
  // **不用** forceOpen，否则筛选态下分组永远收不起来（Owner 实报的那个 bug）。
  const filterToken = `${risk}|${needle.trim()}|${onlyOverride ? '1' : '0'}${onlyEditable ? '|e' : ''}`

  if (data && !data.ok) {
    return (
      <SettingsShell loading={false} error="开关登记表不可用（ok=false）" reload={reload}>
        <span />
      </SettingsShell>
    )
  }

  return (
    <SettingsShell loading={loading} error={error} reload={reload}>
      {data && (
        <div data-cp-settings-root="true">
          <PanelHeader
            title="开关中心"
            description="后端登记的每一个开关：生效来源 / 风险分级 / 生效方式 / 锁定原因；B 级须先确认再提交"
            datasources={[
              'GET /api/cp/settings',
              'POST /api/cp/settings/<key>',
              'POST /api/cp/settings/<key>/confirm',
              'POST /api/cp/settings/<key>/reset',
            ]}
          />

          {/* ── 计数（全部来自 payload.counts；缺位渲染 — 不渲染 0）── */}
          <div
            className="mb-2 flex flex-wrap items-center gap-x-4 gap-y-1 rounded-lg border border-slate-800 bg-slate-900/40 px-3 py-2 text-xs"
            data-cp-settings-counts="true"
          >
            <MetricValue metric={countMetric(counts?.total, 'total')} label="登记总数" />
            <MetricValue metric={countMetric(counts?.editable, 'editable')} label="可改" />
            <MetricValue metric={countMetric(counts?.locked, 'locked')} label="锁定" />
            <MetricValue metric={countMetric(counts?.overridden, 'overridden')} label="已覆盖" />
            <span className="text-micro text-slate-600">
              生成时间（后端）：{data.generated_at || '—'}
            </span>
            {/* 优先级顺序取自 payload.source_priority（前端不自造） */}
            {data.source_priority && data.source_priority.length > 0 && (
              <span
                className="font-mono text-micro text-slate-500"
                data-cp-source-priority="true"
              >
                来源优先级（高→低）：{data.source_priority.join(' > ')}
              </span>
            )}
          </div>

          {data.read_only_notice && (
            <div className="mb-2 rounded-lg border border-slate-800 bg-slate-950/50 px-3 py-1.5 text-caption text-slate-400">
              {data.read_only_notice}
            </div>
          )}

          {/* ── 搜索 + 风险筛选 ── */}
          <div className="mb-2 flex flex-wrap items-center gap-2">
            {/* 2026-11-17：图标与清空按钮搬进 ui/Input 的 leading / trailing 槽（不再手写 pl-6 pr-6），
                data-cp-settings-search 测试钩子原样透传。 */}
            <Input
              type="text"
              size="sm"
              className="w-72"
              aria-label="搜索开关"
              data-cp-settings-search="true"
              value={query}
              onChange={(e) => {
                setQuery(e.target.value)
                commitSearch(e.target.value)
              }}
              placeholder="搜索 key / 描述 / 分类 / 归属模块"
              leading={<Search size={12} className="text-slate-500" />}
              trailing={
                query !== '' ? (
                  <Button type="button" variant="ghost" size="icon-xs" aria-label="清空搜索" onClick={() => {
                      setQuery('')
                      commitSearch('')
                    }}
                  >
                    <X size={12} />
                  </Button>
                ) : undefined
              }
            />

            {RISK_FILTERS.map((f) => {
              const active = risk === f.id
              const value =
                f.id === 'all' ? counts?.total : counts?.by_risk?.[f.id]
              return (
                <Button
                  key={f.id}
                  variant={active ? 'accent' : 'default'}
                  size="xs"
                  onClick={() => setRisk(f.id)}
                  hint={'按风险等级筛选设置项（' + f.label + '）；只改当前列表显示'}
                  aria-pressed={active}
                  data-cp-risk-filter={f.id}
                  className="rounded-full"
                >
                  {f.label}
                  {value !== undefined && <span className="ml-1 opacity-70">{value}</span>}
                </Button>
              )
            })}

            <Button
              variant={onlyOverride ? 'accent' : 'default'}
              size="xs"
              onClick={() => setOnlyOverride((v) => !v)}
              aria-pressed={onlyOverride}
              data-cp-override-filter="true"
              className="rounded-full"
              hint="按『存在 ui_override（生效，或存在但被更高优先级来源覆盖）』筛选；数字为 payload.counts.overridden"
            >
              只看已覆盖
              {counts?.overridden !== undefined && (
                <span className="ml-1 opacity-70">{counts.overridden}</span>
              )}
            </Button>

            <Button
              variant={onlyEditable ? 'accent' : 'default'}
              size="xs"
              onClick={() => setOnlyEditable((v) => !v)}
              aria-pressed={onlyEditable}
              data-cp-editable-filter="true"
              className="rounded-full"
              hint="只看当前真的能改的项（灰项 = C 级 / .env 锁定 / 动态族）"
            >
              只看可改
            </Button>

            <span className="text-micro text-slate-500">
              命中 {filtered.length} / 登记 {items.length} 项
              <span className="ml-1 text-slate-600">（登记表条目数，非估计值）</span>
            </span>
          </div>

          {/* ── 分组列表 ── */}
          {filtered.length === 0 ? (
            <div className="flex items-center gap-2 rounded-lg border border-slate-800 bg-slate-900/40 px-3 py-2 text-xs text-slate-500">
              <Search size={13} />
              <span>
                当前筛选下没有开关（登记表共 {items.length} 项；本页不做"补 0"占位）
              </span>
              {filtering && (
                <Button type="button" onClick={() => {
                    setQuery('')
                    commitSearch('')
                    setRisk('all')
                    setOnlyOverride(false)
                  }} data-cp-clear-filters="true" variant="accent" size="xs">
                  清除筛选
                </Button>
              )}
            </div>
          ) : (
            groups.map((g) => {
              // 虚拟滚动仅用于 >500 行的分组，且该组没有展开中的行（避免定高裁切确认块）
              const expandedHere = g.rows.some(
                (it) =>
                  editingKey === it.key ||
                  Boolean(feedback[it.key]) ||
                  Boolean(errors[it.key]),
              )
              const virtual = g.rows.length > VIRTUAL_SCROLL_THRESHOLD && !expandedHere
              return (
                <CategoryGroup
                  key={g.id}
                  id={g.id}
                  label={g.label}
                  shown={g.rows.length}
                  declared={g.declared}
                  resetToken={filterToken}
                >
                  {virtual ? (
                    <VirtualList
                      items={g.rows}
                      itemHeight={ROW_HEIGHT}
                      height={560}
                      keyOf={(it) => it.key}
                      renderItem={(it) => <SettingRow item={it} ctx={ctx} />}
                    />
                  ) : (
                    <div>
                      {g.rows.map((it) => (
                        <SettingRow key={it.key} item={it} ctx={ctx} />
                      ))}
                    </div>
                  )}
                </CategoryGroup>
              )
            })
          )}
        </div>
      )}
    </SettingsShell>
  )
}
