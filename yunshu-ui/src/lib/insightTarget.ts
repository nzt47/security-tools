/**
 * 观测摘要的「归属」：叶子（面板）+ 页签 → 人话 + 深链（2026-12-13）
 * ------------------------------------------------------------------
 * 为什么要有这个文件：摘要原来只说一句"什么变了"，不说"在哪看"。
 * 于是 Owner 看到「日成本上升 35%」得自己猜：治理看板里有 5 个页签，是哪个？
 * 后端现在把 `panel`（叶子）+ `tab`（页签）一起给出来（config/observation_insights.yaml 的 tab），
 * 这里负责把两个 key 翻成人话，并拼出 `#/workbench?panel=...&tab=...`。
 *
 * 【标签为什么抄一遍】页签标签目前定义在各页面自己的 TABS 常量里（未导出）。为了不把
 * 6 个页面都改成"导出 TABS 再聚合成册"，这里维护一张小表；判据是
 * `src/lib/insightTarget.test.ts` 里钉住几个关键标签，写错会当场红。
 * 页面改页签名时**同批改这里**（与封装规范 §3 的术语表同一条纪律）。
 */
import { findNavItem } from '../workbench/hubNav'

/** 面板 key → 页签 key → 页签中文名（与各页面 TABS 的 label 逐字一致） */
export const INSIGHT_TAB_LABELS: Record<string, Record<string, string>> = {
  'governance/board': {
    pipeline: '消化流水线',
    capabilities: '能力地图',
    roi: '成本 ROI',
    incidents: '自愈事故',
    'route-coverage': '路由覆盖',
  },
  'panorama/health': {
    overview: '概览',
    units: '功能单位',
    metrics: '指标',
    stability: '稳定性',
    performance: '性能',
    quality: '质量',
    alerts: '告警',
    history: '历史',
    admin: '管理概览',
  },
  'panorama/runtime': { sensors: '全景感知', topology: '系统拓扑' },
  'observability/logs': {
    live: '实时日志',
    'ops-audit': '操作审计',
    syslog: '系统日志',
    chain: '审计链',
    export: '数据导出',
  },
  'governance/business': { business: '业务指标', dashboard: '系统仪表盘' },
}

/** 叶子（面板）的中文名：以导航树为准（那边才是唯一真源） */
export function insightPanelLabel(panel: string): string {
  const k = String(panel || '')
  if (!k) return ''
  try {
    return findNavItem(k)?.label ?? k
  } catch {
    return k
  }
}

/** 页签中文名；未知页签原样返回 key（不猜、不吞） */
export function insightTabLabel(panel: string, tab: string): string {
  const t = String(tab || '')
  if (!t) return ''
  return INSIGHT_TAB_LABELS[String(panel || '')]?.[t] ?? t
}

/** 「治理看板 › 成本 ROI」；没有页签时只说叶子（该读数确实是叶级的） */
export function insightTargetText(panel: string, tab: string): string {
  const p = insightPanelLabel(panel)
  const t = insightTabLabel(panel, tab)
  if (!p) return t
  return t ? p + ' › ' + t : p
}

/** app 内深链（与后端 `_deep_link` 逐字同形：`encodeURIComponent`） */
export function insightHref(panel: string, tab: string): string {
  const base = '#/workbench?panel=' + encodeURIComponent(String(panel || ''))
  const t = String(tab || '').trim()
  return t ? base + '&tab=' + encodeURIComponent(t) : base
}

/** 这条 link 是不是 app 内深链（历史日志里可能有旧的 GitHub 外链） */
export function isAppLink(link?: string): boolean {
  return Boolean(link && link.startsWith('#/'))
}
