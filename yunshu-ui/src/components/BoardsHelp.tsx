/**
 * 看板联机帮助（治理看板 / 业务看板）—— 它是什么 / 能做什么 / 怎么操作 / 边界
 * ------------------------------------------------------------------
 * 为什么要有它：Owner 2026-12-05 反复问"治理看板和业务看板能合并吗、各自干嘛用"——
 * 说明这两个页签的名字没有把分工讲清楚。正文与 `docs/ui/看板说明_治理与业务.md` 同源，
 * 改行为先改文档、再把用户可见部分摘到这里（封装规范 §3·贰 硬规则 6）。
 *
 * 两页共用同一个组件、按 `board` 出不同内容：避免"两个帮助弹窗各写一套、慢慢漂移"。
 */
import { BarChart3, BookOpen, Layers, Link2, ShieldCheck } from 'lucide-react'
import { Button, ModalBase } from '@/components/ui'

export type BoardKind = 'governance' | 'business'

const DOC = 'docs/ui/看板说明_治理与业务.md'

const GOVERNANCE_TABS: ReadonlyArray<[string, string]> = [
  ['消化流水线', '摄入 → 蒸馏 → 能力：各阶段卡在哪（积压/失败），谁在等谁'],
  ['能力地图', '能力分布，按阶段 / 风险 / 来源切片，看高危与未进化项'],
  ['成本 ROI', 'LLM 成本与产出的 30 日对比：钱花在哪、有没有产出'],
  ['自愈事故', '自愈事件与六要素完整性：系统自己修过什么、信息全不全'],
  ['路由覆盖', '构建期审计：后端端点 ↔ 前端引用/UI 覆盖，谁引用了谁'],
]

const BUSINESS_TABS: ReadonlyArray<[string, string]> = [
  ['业务指标', '产品面：交互/任务/知识/扩展的计数与业务价值；指标定义表 + 单指标查询 + Prometheus'],
  ['系统仪表盘', '运行面：服务健康、评审分数分布、记忆命中率、追踪（最近 20 条）'],
]

export default function BoardsHelp({ open, onClose, board }:
  { open: boolean; onClose: () => void; board: BoardKind }) {
  if (!open) return null
  const isGov = board === 'governance'
  const tabs = isGov ? GOVERNANCE_TABS : BUSINESS_TABS
  return (
    <ModalBase
      open
      onClose={onClose}
      title={isGov ? '治理看板使用手册' : '业务看板使用手册'}
      header={(
        <span className="flex items-center gap-2">
          <BookOpen size={14} className="text-primary" />
          {isGov ? '治理看板 · 使用手册' : '业务看板 · 使用手册'}
          <span className="text-caption font-normal text-muted-foreground">
            {isGov ? '它是什么、五个只读视图各答什么问题' : '两个页签分别看什么、和另外两个仪表盘的区别'}
          </span>
        </span>
      )}
      width="max-w-3xl"
      scrollable
      closeButton
      testId={isGov ? 'governance-board-help' : 'business-board-help'}
      footer={<Button type="button" variant="accent" size="xs" onClick={onClose}>知道了</Button>}
    >
      <div className="text-caption leading-relaxed text-slate-300">
        <p className="rounded-md border border-cyan-900/50 bg-cyan-950/20 px-2.5 py-2">
          <strong className="text-cyan-200">一句话：</strong>
          {isGov ? (
            <>治理看板是系统的<strong className="text-slate-100">管理视角</strong>（只读）：流程卡在哪、能力长什么样、
              钱花在哪、出过什么事、接口有没有被 UI 覆盖。</>
          ) : (
            <>业务看板是系统的<strong className="text-slate-100">运营视角</strong>（只读）：产品面在发生多少事、
              运行面健不健康、质量和记忆有没有退化。</>
          )}
        </p>

        <div className="mt-3 flex items-center gap-1.5 text-body font-medium text-slate-100">
          <Layers size={13} /> {isGov ? '五个页签各回答什么' : '两个页签分别看什么'}
        </div>
        <div className="mt-1 space-y-1.5">
          {tabs.map(([name, desc]) => (
            <div key={name} className="rounded-md border border-slate-800 bg-slate-950/40 px-2.5 py-1.5">
              <div className="font-medium text-slate-100">{name}</div>
              <div className="text-slate-400">{desc}</div>
            </div>
          ))}
        </div>

        <div className="mt-3 flex items-center gap-1.5 text-body font-medium text-slate-100">
          <BarChart3 size={13} /> 怎么操作（照做就行）
        </div>
        {isGov ? (
          <ol className="mt-1 list-decimal space-y-1 pl-4">
            <li><strong>先读页签副标题</strong>：每个 Tab 的 hint 就是这一页的口径，先读它再看数字。</li>
            <li><strong>数字要看来源</strong>：指标旁带来源 / 公式 / 样本量入口，点开再判断；显示「—」是没取到，不是 0。</li>
            <li><strong>异常去哪</strong>：流水线卡住 → 能力获取/摄入；事故 → 本页「自愈事故」；成本异常 → 本页「成本 ROI」。</li>
            <li><strong>要改系统不在这里</strong>：审批 / 开关 / 配置都在「操作（可改）」栏目，本页点不坏任何东西。</li>
          </ol>
        ) : (
          <ol className="mt-1 list-decimal space-y-1 pl-4">
            <li><strong>先看顶部四个数</strong>：异常先「刷新」，分清是没刷新还是真异常。</li>
            <li><strong>指标看不懂</strong>：在定义表里按分类筛，读「说明」列；点指标名会自动填进查询框，再点「查询」。</li>
            <li><strong>接外部监控</strong>：用右上角 Prometheus 链接（抓取格式），不要把页面上的 JSON 当抓取源。</li>
            <li><strong>运行面排障</strong>：服务状态 → 健康；质量下降 → 评审分布；记忆没命中 → 记忆使用；慢 → 追踪里看耗时。</li>
          </ol>
        )}

        <div className="mt-3 flex items-center gap-1.5 text-body font-medium text-slate-100">
          <ShieldCheck size={13} /> 边界与注意
        </div>
        <ul className="mt-1 list-disc space-y-1 pl-4">
          <li>两页都是<strong>只读</strong>：没有任何写按钮；Prometheus 链接也只是 GET 抓取。</li>
          {isGov ? (
            <>
              <li>「路由覆盖」是<strong>构建期</strong>产物（`reports/route_ui_coverage.json`），运行时新增路由不会自动出现。</li>
              <li>样本 &lt; 20 的指标只披露、不考核；别把「仅披露」的数当结论。</li>
              <li><strong>为什么不和业务看板合并</strong>：业务看板自带两个页签，并进来就是「页签里的页签」；
                且治理看板紧邻带写操作的栏目，合并会把"观察"和"改系统"的边界搅在一起。</li>
            </>
          ) : (
            <>
              <li>指标详情按<strong>精确名字</strong>查：拼错会空/报错，从定义表里点名字最稳。</li>
              <li><strong>三个"仪表盘"不是同一份数据</strong>：本页系统仪表盘（/api/dashboard/*）、
                全景看板健康仪表盘（L1~L5 探针）、系统管理仪表盘（用户/角色/审计计数）——互补，别混用。</li>
              <li>两个页签数据来自不同后端，一边报错不影响另一边。</li>
            </>
          )}
        </ul>

        <div className="mt-3 flex items-center gap-1.5 text-body font-medium text-slate-100">
          <Link2 size={13} /> 文档位置
        </div>
        <p className="mt-1 rounded-md border border-slate-800 bg-slate-950/40 px-2.5 py-1.5 font-mono text-micro text-cyan-300">
          {DOC}
          <span className="ml-2 font-sans text-slate-500">
            （同源：设计目的 / 能做什么 / 操作指南 / 合并评估；页面说明见 docs/ui/页面说明/hub-governance.md）
          </span>
        </p>
      </div>
    </ModalBase>
  )
}
