/**
 * 云枢统一工作台 —— 导航配置中心
 * ------------------------------------------------
 * 单一数据源：导航树（阶段 3 收敛、第三轮 IA 并为 6 桶、**第四轮 IA 再并为 4 桶**）与内容组件映射。
 * 第四轮（2026-10-14）：记忆与资产 + 插件与扩展 + 网络配置并入「会话与能力」，
 * 模块列表并入「全景看板」，「系统组件」桶取消。
 * 第五轮（2026-10-14）：模块列表与系统监控同读 /api/modules/topology（双入口）⇒
 * 合并为「系统监控」的页内「模块明细」Tab，独立叶子 components/modules 移除。
 * 【2026-10-27 IA】两批搬迁（叶子 key 一律不变 ⇒ 旧深链照旧）：
 *   ① 网络配置并入「系统管理 · 实例与网络」第三 Tab（独立叶子 network 移除）；
 *   ② 「本地资源」→ 系统管理、「回放中心」→ 全景看板（?panel=local|replay 仍有效）。
 * 【2026-10-28 IA · 方案 A】「插件与扩展」并入「工具与接入」（原「工具调用」）第 2 个 Tab：
 *   侧栏少一个叶子，接入（插件包 / MCP / CLI / Computer Use）与可调用面同页 ⇒ 诊断闭环；
 *   旧深链 ?panel=components/plugins 与 ?panel=extensions 都落到 tools（页内打开 plugins Tab）。
 * ContentPanel 根据当前选中导航项，从此处取组件渲染。
 * 所有既有功能（Hub 8 栏目 + 管理后台）统一挂载到工作台。
 */
import { lazy, type ComponentType } from 'react'
import type { LucideIcon } from 'lucide-react'
import {
  MessageSquare, LayoutDashboard, Brain, Wrench, Database,
  Activity, FileText, Server,
  Users, Hammer,
  Settings, Shield, Bell, FlaskConical,
  Layers, ListChecks, BarChart3, Cpu, ShieldAlert, HardDrive, Film, ShieldCheck,
  PackagePlus, Workflow,
  Handshake,
} from 'lucide-react'

// ═══ Code Splitting：按导航项懒加载（Vite 自动分包）═══
// 会话任务为首屏，静态导入；其余功能页 React.lazy 按需加载，
// 首屏 bundle 只含会话页，点击其他导航时才拉取对应 chunk。
import WorkbenchChatPage from '@/workbench/WorkbenchChatPage'
// 【自动发现】src/features/<key>/index.tsx（带 manifest）在构建期静态发现，见 featureRegistry.ts
import { DISCOVERED_FEATURES } from './featureRegistry'

const PanoramaHealth = lazy(() => import('@/pages/hub/panorama/health'))
// 【2026-11-21 导航重组】全景感知 + 系统监控 → 一个叶子「运行监控」（页内两 Tab）
const RuntimeMonitor = lazy(() => import('@/pages/hub/panorama/runtime'))
// 【2026-11-21 导航重组】日志查看 + 操作审计 + 系统日志 + 审计链 + 数据导出 → 一个叶子「日志与审计」
const LogsAndAudit = lazy(() => import('@/pages/hub/observability/logs'))
// 【2026-11-21 导航重组】治理看板：消化流水线 / 能力地图 / 成本 ROI / 自愈事故 / 路由覆盖 五 Tab
const GovernanceBoard = lazy(() => import('@/pages/hub/governance/board'))
// 【2026-11-21 导航重组】账号与权限：用户 / 角色 / 菜单 三 Tab
const AccountsPage = lazy(() => import('@/pages/hub/admin/accounts'))
// 【2026-11-21 导航重组】消息与通道：通知（只读）/ 通道（可改）两 Tab
const NotificationsPage = lazy(() => import('@/pages/hub/admin/notifications'))
const SkillCenter = lazy(() => import('@/pages/hub/memory/skill-center'))
// 工作流（2026-10-24 IA）：从技能中心拆出的独立叶子 ——
//   工作流技能（本地 DAG、skip LLM）+ 可视化编辑（画布编排，产物即工作流）同域；
//   技能中心回归「单一 LLM 表」。页内 Tab 写进 URL：?panel=workflow&tab=visual。
const WorkflowHub = lazy(() => import('@/pages/hub/memory/workflow-hub'))
// 吞噬：全系统唯一的外来能力获取入口（P5）；技能中心/维护/工具调用不再提供导入控件。
const IngestionPage = lazy(() => import('@/pages/hub/ingestion'))
// 【第二轮 IA】记忆管理 = 主内容区 Tab 容器（手动 / 自动 / 知识库 / 经验库 / 全库检索）；
// 导航树只保留单一叶子项「记忆管理」（见 pages/hub/memory/hub.tsx）。
const MemoryHub = lazy(() => import('@/pages/hub/memory/hub'))
// 工具调用：子项（工具集 / CLI 软件 / MCP 系统 / Computer Use / 主线管理）已在页面内
// 收敛为 Tab（见 @/pages/hub/tools/index.tsx），导航树只保留单一叶子项「工具调用」。
// 其中「主线管理」= 能力平面档案（四平面权重 + 保底 + 效果上限）+ 实时装配预览，
// 数据源 data/agent_lines/*.yaml；后端 agent/server_routes/routes_agent_lines.py
const ToolsPage = lazy(() => import('@/pages/hub/tools'))
// 引擎：心跳监测 / 定时任务 / 执行历史 收敛为一页三 Tab（2026-10-17 IA）。
// 页面内默认落在只读的心跳视图，写操作只在「定时任务」Tab 内。
const EngineHub = lazy(() => import('@/pages/hub/engine/hub'))
// 分身创建与组装：本页含 5 个视图（分身 / 组装台 / 带走·自复制 / 主线档案 / 主线 × 四面）；
// 原独立叶子 workshop/replicate（系统自我复制）已于 2026-10-15 并入本页第 3 视图
const WorkshopAgents = lazy(() => import('@/pages/hub/workshop/agents'))
const AssetsPage = lazy(() => import('@/pages/hub/assets'))
// 【2026-11-21 导航重组】管理后台那 7 个叶子已收口：
//   仪表盘 → 健康仪表盘「管理概览」Tab（同读 /api/dashboard/summary，双入口消除）；
//   用户/角色/菜单 → 账号与权限（新叶子 admin/accounts 三 Tab）；
//   操作审计/系统日志/数据导出 → 日志与审计（新叶子 observability/logs 五 Tab）；
//   消息中心 → 消息与通道（新叶子 admin/notifications 两 Tab）。
// 旧 key 全部进 LEGACY_NAV_KEY_MAP，深链不断。
// 2026-10-18 新增（两批合并）：反馈中心 / 业务看板 / 实例管理；
// 安全与权限 / 本地资源。此前都只有后端、前端零入口。
const FeedbackCenter = lazy(() => import('@/pages/hub/governance/feedback'))
const BusinessBoard = lazy(() => import('@/pages/hub/governance/business'))
// 【2026-11-19】UI 规范守卫：检查/修复前端封装规范（治理与运营）
const UiGuardPage = lazy(() => import('@/pages/hub/governance/ui-guard'))
// 【2027-01-01】会话任务台账：排队/运行/阻塞/失败列表 + 详情 + 取消/恢复/人工裁决（CP_TASK_LEDGER_ENABLED 默认关）
const SessionTasksPage = lazy(() => import('@/pages/hub/governance/session-tasks'))
// 2026-10-18：实例管理 + 搜索性能 合并为一个导航叶子（两 Tab），
// 避免"配完引擎不知道去哪看效果"。
const InstancesPanel = lazy(() => import('@/pages/hub/admin/instances-hub'))
const SecurityPanel = lazy(() => import('@/pages/hub/governance/security'))
// 【2026-10-27 IA · §11.12】本地资源挂到「系统管理」桶（原在「会话与能力」）；组件不动。
const LocalResources = lazy(() => import('@/pages/hub/local'))
// 2026-10-18：回放中心（5 条 /api/replay/*）—— 此前前端只有上传，没有列表/详情/清理。
// 【2026-10-27 IA · §11.12】回放中心挂到「全景看板」桶（原在「会话与能力」）；组件不动。
const ReplayCenter = lazy(() => import('@/pages/hub/replay'))
const PromptLab = lazy(() => import('@/pages/prompt-lab'))
// 2026-12-15：DSH（编码代理）↔ 云枢 共享协作台账 + git/CI 共同认知（页内可给 DSH 留言）
const CollabPage = lazy(() => import('@/pages/hub/collab'))
// 【2026-10-28 IA · 方案 A】「插件与扩展」不再是导航叶子：并入「工具与接入」页第 2 个 Tab
// （pages/hub/tools/index.tsx 的 ToolsPlugins）。页面组件不动（pages/hub/plugins），
// 旧深链 ?panel=components/plugins 经 LEGACY_NAV_KEY_MAP 落到 tools，并由工具页按
// panel=components/plugins 打开「插件与扩展」Tab（禁止双入口：树里只留 tools 一个 key）。
// 治理面板（v7.2 §7 六面板 + 审计导出）：**工作台内扩展，不建独立 Web App**（UI 五坑④）。
// 单一组件 + `panel` 参数（同 ContentPanel 的"key 即参数语义"约定，见 derivePanelParams）。
const GovernancePanels = lazy(() => import('@/pages/hub/governance'))

/** 导航项 */
export interface HubNavItem {
  /** 唯一键 */
  key: string
  label: string
  icon: LucideIcon
  /** 无 children 的叶子项：渲染组件 */
  component?: ComponentType
  /** 有 children 的分组项 */
  children?: HubNavItem[]
}

/** 全量导航树 */
export const HUB_NAV: HubNavItem[] = [
  // 【阶段 3】顶层收敛（13 → 8 个语义桶）；【第三轮 IA】再并为 6 桶（记忆+资产合桶、
  // 装配车间并入会话与能力）。桶内子项 key 一律不变 ⇒ 旧深链仍有效；
  // 消失的「组 key」（engine / workshop）走 LEGACY_NAV_KEY_MAP 兼容映射。
  {
    // 【2026-11-21 Owner】桶名「会话与配置」→「会话与能力」：配置已成独立桶的语义
    // （admin = 配置（低频·危险）），同名两处会让人以为这个桶也在"配置系统"；
    // 桶内 9 叶实际是「会话 / 分身 / 提示词」+「能力获取 / 技能 / 工作流 / 工具」+「记忆 / 资产」。
    // **key 不变（workspace）** ⇒ 顶层深链与 LEGACY 映射全部照旧。
    key: 'workspace', label: '会话与能力', icon: MessageSquare,
    children: [
      // 【2027-01-01 Owner】桶内分成两节：「会话」（对话 / 协作 / 分身 / 提示词）与
      // 「能力」（获取 / 技能 / 工作流 / 工具 / 记忆 / 资产）。叶子 key 一个不动 ⇒ 旧深链照旧；
      // 节 key 只用于展开/折叠（不带 component，不是可导航叶子）。
      {
        key: 'workspace/chat', label: '会话', icon: MessageSquare,
        children: [
          { key: 'session', label: '会话任务', icon: MessageSquare, component: WorkbenchChatPage },
          // 协作交接：DSH 与云枢共享台账（data/collab/ledger.jsonl）+ git/CI 共同认知。
          // 放在会话任务之后：先对话、再看双方怎么交接；写操作（留言）只写运行期台账，不碰仓库。
          { key: 'collab', label: '协作交接', icon: Handshake, component: CollabPage },
          // 【2026-10-17 IA】用户口径：分身创建与组装紧跟「会话任务」（先对话、再配分身）。
          // 【第三轮 IA】装配车间并入「会话与能力」：分身创建与组装 = 对话侧配置。
          // 【2026-10-15 IA】「系统自我复制」并入本页第 3 视图「带走 / 自复制」——后端契约本就是
          // /api/subagent/<name>/bundle（按分身打包），与「分身」是同一条主线的两端；独立叶子
          // workshop/replicate 移除 ⇒ 旧深链经 LEGACY_NAV_KEY_MAP 落到本页（禁止双入口）。
          // 【2026-10-31 IA 改名】侧栏被截断的「分身创建与组装」→「分身」；页内 5 个视图
          // （分身 / 组装台 / 带走·自复制 / 主线档案 / 主线×四面）自己会说明分工。key 不变。
          // 【2026-12-06 Owner 提问】叶子里的第 3 个视图是「带走 / 自复制」，只叫「分身」会让人
          // 以为带走/离线包在别处 ⇒ 改名「分身与带走」。key 不变 ⇒ 深链 ?panel=workshop/agents 照旧。
          { key: 'workshop/agents', label: '分身与带走', icon: Users, component: WorkshopAgents },
          // 【2026-11-15 Owner 改名】叶子「提示词实验室」→「提示词」：侧栏这一列本来就窄，
          // 页面内部三个 Tab（提示词影响因素 / 身份提示词 / LLM 通信监控）已经说明它是什么。
          // key 不变 ⇒ 深链 ?panel=prompt-lab 与 LEGACY_NAV_KEY_MAP 全部照旧。
          { key: 'prompt-lab', label: '提示词', icon: FlaskConical, component: PromptLab },
        ],
      },
      {
        key: 'workspace/capability', label: '能力', icon: Layers,
        children: [
          // 2026-10-24：吞噬前移到技能中心之前 —— 获取（获取外来能力）在前、管理（技能中心/工作流）在后，
          // 与「单一获取入口」的口径一致：先拿到东西，再谈管理与编排。
          // 【2026-10-31 IA 改名】'吞噬' 是内部黑话，用户看不出是"获取外来能力" ⇒ 改「能力获取」；
          // key 不变 ⇒ 旧深链 `?panel=ingestion` 照旧有效。
          { key: 'ingestion', label: '能力获取', icon: PackagePlus, component: IngestionPage },
          // 技能中心 = 单一 LLM 表（模型执行）；工作流 = 独立叶子（本地执行 + 可视化编排），
          // 2026-10-24 IA 拆出，避免两类执行模型在同一页用 Tab 混装。
          { key: 'skills-center', label: '技能中心', icon: Hammer, component: SkillCenter },
          { key: 'workflow', label: '工作流', icon: Workflow, component: WorkflowHub },
          // 工具与接入（2026-10-28 由「工具调用」改名）：可调用面 + 各类接入/宿主同页 6 个 Tab
          // （工具集 / 插件与扩展 / MCP 系统 / CLI 软件 / Computer Use / 工具治理）。
          // 【为什么把插件并进来】四类都是「能力从哪接进来」，又各自决定工具为什么不可调用 ——
          // 同页才有诊断闭环；插件包的定义/清单与 MCP/CLI/Computer Use 的启停/健康在同一处。
          { key: 'tools', label: '工具与接入', icon: Wrench, component: ToolsPage },
          // 【第四轮 IA · 2026-10-14】「记忆与资产」整桶并入本桶（顶层再少一个桶）；
          // 「插件与扩展」「网络配置」从被取消的「系统组件」桶迁入。叶子 key 一律不变
          // ⇒ 旧深链 ?panel=memory / ?panel=assets / ?panel=components/plugins / ?panel=network 仍有效。
          { key: 'memory', label: '记忆管理', icon: Brain, component: MemoryHub },
          { key: 'assets', label: '资产管理', icon: Database, component: AssetsPage },
        ],
      },
    ],
  },
  // ═══ 观测（只读）═══════════════════════════════════════════════════════
  // 【2026-11-22 Owner 要求】取消「运行 / 治理」两个小节，叶子直接挂在桶下
  //   （与「会话与能力」同形：桶 → 叶子，少一层折叠）。
  //   · 小节 key（panorama/run、panorama/govern）**从来不是可导航叶子**（isNavLeaf 只认带
  //     component 的项）⇒ 删小节不影响任何深链；旧链接 ?panel=panorama/run 本来就落默认页，
  //     用例 test/hubNav.test.ts 继续锁着这条；
  //   · 叶子 key 一个没动 ⇒ 系统总览 / 运行监控 / 平台能力 / 日志与审计 / 回放中心 /
  //     治理看板 / 业务看板 的旧链接全部照旧；
  //   · 桶 key 'panorama' 仍映射到第一个叶子（panorama/health）。
  {
    key: 'panorama', label: '观测（只读）', icon: LayoutDashboard,
    children: [
      // 系统总览 = 健康仪表盘（含「管理概览」Tab：原「系统管理 · 仪表盘」并入，同源双入口消除）
      { key: 'panorama/health', label: '系统总览', icon: Activity, component: PanoramaHealth },
      // 运行监控 = 全景感知 + 系统拓扑（2026-11-21 合并，页内两 Tab）
      { key: 'panorama/runtime', label: '运行监控', icon: Server, component: RuntimeMonitor },
      // 【2026-12-03 Owner】「平台能力」叶子已删除：它的三个 Tab（功能单位 / 工具 / 调度）
      // 分别是系统总览·功能单位、工具与接入、调度与开关的只读子集，没有独有信息或写操作。
      // 旧深链 ?panel=panorama/platform 由 LEGACY_NAV_KEY_MAP 落到系统总览（见下）。      // 日志与审计 = 实时日志 / 操作审计 / 系统日志 / 审计链 / 数据导出（五 Tab）
      { key: 'observability/logs', label: '日志与审计', icon: FileText, component: LogsAndAudit },
      // 会话回放是**运行时观测**产物（列表/详情读 /api/replay/*），与日志同类；清理动作在页内
      { key: 'replay', label: '回放中心', icon: Film, component: ReplayCenter },
      // 治理看板 = 消化流水线 / 能力地图 / 成本 ROI / 自愈事故 / 路由覆盖（五 Tab，全部只读）
      { key: 'governance/board', label: '治理看板', icon: Layers, component: GovernanceBoard },
      // 业务看板自带两 Tab（业务指标 / 系统仪表盘）且体量大，不并进治理看板（避免"页签里的页签"）
      { key: 'governance/business', label: '业务看板', icon: BarChart3, component: BusinessBoard },
    ],
  },
  // ═══ 操作（可改）═══════════════════════════════════════════════════════
  // 【2026-11-21 导航重组】只放"会改东西"的页面：审批 / 反馈 / 规范修复 / 调度与开关。
  // 六个只读治理面板已进「观测 · 治理看板」，开关中心并入「引擎」最后一个 Tab，
  // 「安全与权限」「账号」进了配置桶 —— 本桶是日常处置面（P0：审批单据挂单后必须一屏可见）。
  {
    key: 'governance', label: '操作（可改）', icon: Shield,
    children: [
      { key: 'governance/approvals', label: '审批收件箱', icon: ListChecks, component: GovernancePanels },
      { key: 'governance/feedback', label: '反馈中心', icon: MessageSquare, component: FeedbackCenter },
      // 【2026-12-07 Owner 提问后的 IA 复核】「消息与通道」从配置桶移入操作桶：
      // 通知 / 告警是**日常处置面**（与审批、反馈同频），"配置一次、长期不变"的是账号 / 实例 / 安全；
      // 通道配置（含密钥）仍在同页「通道」Tab，仍由 AdminGuard + 审计保护 ⇒ 换桶不减少任何闸。
      // key 不变 ⇒ 旧深链 ?panel=admin/notifications 与顶栏 AlarmBell「查看全部」跳转全部照旧。
      { key: 'admin/notifications', label: '消息与通道', icon: Bell, component: NotificationsPage },
      // 规范守卫：只读检查 + 受控自动修复（POST /api/ui-guard/fix，默认 dry_run）
      { key: 'governance/ui-guard', label: '规范守卫', icon: ShieldCheck, component: UiGuardPage },
      // 会话任务台账：任务列表/详情/事件，取消/恢复/人工裁决；开关默认关时页面显示未启用
      { key: 'governance/session-tasks', label: '会话任务', icon: ListChecks, component: SessionTasksPage },
      // 调度与开关 = 引擎（心跳/定时任务/执行历史/任务队列/语义与规划/开关中心）
      { key: 'engine', label: '调度与开关', icon: Activity, component: EngineHub },
    ],
  },
  // 【第三轮 IA】原顶层叶子「资产管理」已并入上面的「记忆与资产」桶；
  // 原顶层分组「装配车间」的两个子项已并入「会话与能力」。二者不再占顶层槽位。
  // ═══ 配置（低频·危险）═════════════════════════════════════════════════
  // 【2026-11-21 导航重组】"配置一次、长期不变"的写操作：账号、实例/网络、
  // 本机资源、安全与权限。原来这一桶还混着 4 个纯只读页（仪表盘/操作审计/系统日志/数据导出），
  // 它们已迁到观测桶（系统总览 / 日志与审计），本桶现在**整桶可写**。
  // 【2026-12-07】消息通道移出本桶（→ 操作）：它的"通知"Tab 是日常要看的动态面，
  // 只有"通道"Tab 是低频配置；整叶留在配置桶会让日常看告警多跳一层。
  {
    key: 'admin', label: '配置（低频·危险）', icon: Settings,
    children: [
      // 账号与权限 = 用户 / 角色 / 菜单（三 Tab）
      { key: 'admin/accounts', label: '账号与权限', icon: Users, component: AccountsPage },
      { key: 'admin/instances', label: '实例与网络', icon: Cpu, component: InstancesPanel },
      // 【2026-12-07】「消息与通道」已迁到操作桶（通知/告警是日常面）；配置桶只留"配一次长期不变"的写操作。
      // 【2026-10-27 IA · §11.12】本地资源：文件浏览 / 工作区 / 进程（本机级能力）。key 不变 ⇒ ?panel=local 仍有效。
      { key: 'local', label: '本地资源', icon: HardDrive, component: LocalResources },
      { key: 'governance/security', label: '安全与权限', icon: ShieldAlert, component: SecurityPanel },
    ],
  },
  // 【自动发现】features/<key>/index.tsx（export default + manifest）—— 新功能零清单进导航
  ...DISCOVERED_FEATURES,
]

/**
 * 复用组件参数：多个导航项映射到同一页面组件时（assets 8 项共用 AssetsPage、
 * memory/manual | memory/auto 共用 MemoryPage），由导航 key 推导"初始分类/模式"，
 * 配合 ContentPanel 的 key={activeKey} 重挂载实现"点不同菜单渲染对应内容"（缺陷 ②）。
 * 单一来源：key 即参数语义，无需在导航配置里重复声明。
 */
export interface HubPanelParams {
  /** assets/<category>：资产页初始分类（与资产类别 key 一致：memory/prompts/tools/…） */
  initialCategory?: string
  /** memory/manual | memory/auto：记忆页初始模式 */
  mode?: 'manual' | 'auto'
  /** governance/<panel>：治理面板栏目（五面板 + 审计导出 + 开关中心；单组件按参数渲染） */
  panel?: 'pipeline' | 'capabilities' | 'approvals' | 'roi' | 'incidents'
    | 'audit' | 'settings' | 'route-coverage'
}

/** 由导航 key 推导复用页面的初始参数；其余导航项无需参数（返回空对象，组件自带默认视图） */
export function derivePanelParams(activeKey: string): HubPanelParams {
  // 【第二轮 IA】assets / memory 已收敛为叶子（子项在页内 Tab / 分类切换），
  // 不再由导航 key 推导 initialCategory / mode。
  if (activeKey.startsWith('governance/')) {
    return { panel: activeKey.slice('governance/'.length) as HubPanelParams['panel'] }
  }
  return {}
}

/** 展平导航树（含分组路径，用于默认选中） */
export function flattenNav(items: HubNavItem[] = HUB_NAV): HubNavItem[] {
  return items.flatMap((it) => (it.children ? [it, ...flattenNav(it.children)] : [it]))
}

/** 按 key 查找导航项 */
export function findNavItem(key: string): HubNavItem | undefined {
  return flattenNav().find((it) => it.key === key)
}

/**
 * 默认选中项：第一个**叶子**（会话任务）。
 *
 * 【阶段 3 修正】原实现取 HUB_NAV[0].key —— 顶层收敛后 HUB_NAV[0] 是分组
 * 「会话与能力」（无 component），会让工作台默认打开空态（DetachedChatApp 回归用例暴露此点）；
 * 改为展平后取第一个叶子，语义与注释「第一个叶子」一致。
 */
export const DEFAULT_NAV_KEY = flattenNav(HUB_NAV).find((it) => !it.children)?.key ?? 'session'

// ════════════════════════════════════════════════════════════
//  导航检索 + 深链（2026-09-22）
// ════════════════════════════════════════════════════════════

/**
 * 按关键词过滤导航树（侧栏搜索框的唯一实现）
 *
 * 【为什么分组自身命中就整组保留】用户输入「治理」时想要的是**整个治理面板**
 * （他可能还不知道里面叫「审批收件箱」），只回一个子项等于把路又堵一半。
 * 反之只命中某个子项（如输入「审批」）时，只保留该子项——分组标题不参与展开噪音。
 *
 * 【为什么返回新树而不是就地改】HUB_NAV 是模块级单一数据源；就地过滤会让"搜索一次
 * 之后导航永久变短"，这是最难排查的一类状态污染。
 */
export function filterNav(items: HubNavItem[], query: string): HubNavItem[] {
  const q = query.trim().toLowerCase()
  if (!q) return items
  const hit = (text: string) => text.toLowerCase().includes(q)
  const walk = (nodes: HubNavItem[]): HubNavItem[] => {
    const out: HubNavItem[] = []
    for (const node of nodes) {
      if (hit(node.label) || hit(node.key)) {
        out.push(node)
        continue
      }
      if (node.children) {
        const kids = walk(node.children)
        if (kids.length) out.push({ ...node, children: kids })
      }
    }
    return out
  }
  return walk(items)
}

/**
 * 分身包（clone）运行时隐藏的**顶层桶**：观测（只读）与操作（可改）。
 *
 * 【为什么按桶隐藏而不是删叶子】Owner 2026-12-05：「分身包可以不包括导航栏及导航栏里
 * 观测治理功能」。桶内叶子 key 一个不动 —— 旧深链仍能落到组件（只是导航里看不到入口），
 * 避免"换 profile 就把深链全废"。full（母体迁移）不隐藏。
 */
export const CLONE_HIDDEN_BUCKETS: readonly string[] = ['panorama', 'governance']

/** 按运行时 profile 过滤导航树（clone 隐藏观测/治理；其它值原样返回） */
export function visibleHubNav(items: HubNavItem[], profile: string): HubNavItem[] {
  if (String(profile || '').trim().toLowerCase() !== 'clone') return items
  return items.filter((it) => !(it.children?.length && CLONE_HIDDEN_BUCKETS.includes(it.key)))
}

/** 深链参数名：`#/workbench?panel=governance/approvals` */
export const NAV_PANEL_PARAM = 'panel'

/**
 * **启动瞬间**的深链 panel（在导航层改写地址栏之前捕获）。
 *
 * 【为什么必须在模块加载期取】引擎页是懒加载组件，挂载时 `engine/scheduler` 已被
 * 归一成 `engine`；页内再读 hash 只能拿到归一后的值 ⇒ 旧深链会丢掉 Tab 意图。
 */
export const BOOT_PANEL: string = (() => {
  try {
    const raw = typeof window !== 'undefined' ? window.location.hash : ''
    const q = raw.includes('?') ? raw.slice(raw.indexOf('?') + 1) : ''
    return new URLSearchParams(q).get(NAV_PANEL_PARAM) || ''
  } catch {
    return ''
  }
})()

// ════════════════════════════════════════════════════════════
//  旧深链兼容层（2026-10-11 UI 信息架构整合 · 阶段 0）
// ════════════════════════════════════════════════════════════

/**
 * 旧深链 key → 新 key 映射表。
 *
 * 【为什么需要】深链 `?panel=<key>` 是**外部契约**：收藏、文档、他人链接都按旧 key
 * 写死。信息架构调整（合并/移动/删除导航项）后，这些链接会指向树上不存在的 key，
 * 被 navKeyFromSearch 拒绝后落回默认页 —— 人看到的是「工作台坏了」，而不是「链接过时」。
 *
 * 依据：docs/proposals/ui_information_architecture_review_20261011.md §6「阶段 0」。
 */
export const LEGACY_NAV_KEY_MAP: Readonly<Record<string, string>> = Object.freeze({
  // 人格配置并入提示词实验室（阶段 1.1）
  'persona/personality': 'prompt-lab',
  // 经验库先移入记忆管理（阶段 1.3），第二轮再随记忆管理收敛为页内 Tab
  'experience': 'memory',
  // 扩展中心并入系统组件 · 插件管理（阶段 1.2）
  // 【2026-10-28 IA · 方案 A】「插件与扩展」并入「工具与接入」页第一个接入 Tab：
  //   叶子消失 ⇒ 两条旧 key 都落到 tools（页内按 panel 打开 plugins Tab，见 tools/index.tsx）。
  'components/plugins': 'tools',
  'extensions': 'tools',
  // 【2026-10-17 IA】引擎三合一：心跳/定时任务/执行历史 → 叶子 engine。
  // 旧子项 key 落到本页；engine 自身已是真实叶子，无需再映射。
  'engine/heartbeat': 'engine',
  'engine/scheduler': 'engine',
  // 【第三轮 IA】装配车间并入会话与能力：组 key 消失，落到其原第一个子项
  'workshop': 'workshop/agents',
  // 【2026-10-15 IA】「系统自我复制」并入「分身创建与组装」第 3 视图（带走 / 自复制）：
  //   独立叶子消失 ⇒ 深链落到本页（页内视图记忆会接续用户上次看的视图）
  'workshop/replicate': 'workshop/agents',
  // 【第四轮 IA · 2026-10-14】「记忆与资产」「系统组件」两个桶被取消：
  //   组 key 消失 ⇒ 落到各自的原第一个子项（叶子 key 不变，深链继续有效）。
  'memory-assets': 'memory',
  // 【第五轮 IA · 2026-10-14】「模块列表」并入「系统监控」（两者同读 /api/modules/topology，
  //   是本仓明令避免的"双入口"）：独立叶子 components/modules 消失 ⇒ 连同旧组 key
  //   components 一起落到 panorama/monitor。
  // 【2026-10-15】该页进一步把「总览 / 模块明细」两个 Tab 合为一页（同源同口径，
  //   不再有 Tab 切换），旧深链仍落到本页。
  // 【2026-11-21 重组】系统监控并入「运行监控」第二 Tab ⇒ 旧映射的落点跟着改
  'components': 'panorama/runtime',
  'components/modules': 'panorama/runtime',
  // 【2026-10-18 IA】治理面板的「记忆技能库」并入「记忆管理 · 记忆结构」（只读治理视图）：
  //   独立叶子消失 ⇒ 旧深链落到 memory（Tab 记忆会接续用户上次看的子模块）
  'governance/memory': 'memory',
  // 【2026-10-24 IA】工作流从技能中心拆成独立叶子：旧页内 Tab 的深链（若有人按
  //   ?panel=skills-center&tab=workflow 收藏）统一落到新叶子；技能中心自身仍落 LLM 表。
  'workflow-skills': 'workflow',
  'workflow/visual': 'workflow',
  'visual-workflows': 'workflow',
  // 【2026-10-27 IA】网络配置并入「系统管理 · 实例与网络」（第三 Tab）：
  //   独立叶子消失 ⇒ 旧深链 ?panel=network 落到 admin/instances（页内按 panel 识别 Tab）
  'network': 'admin/instances',
  // 【第二轮 IA】记忆管理子项 → 页内 Tab（落到「记忆管理」页，Tab 记忆接续上次选择）
  'memory/manual': 'memory',
  'memory/auto': 'memory',
  'memory/knowledge': 'memory',
  'memory/experience': 'memory',
  'memory/search': 'memory',
  // 【2026-11-21 导航重组】桶 key 本身也不是可导航目标（三级树里桶只有 children）——
  // 旧链接 ?panel=panorama|governance|admin|workspace 落到各自第一个叶子，不再渲染空白页。
  'workspace': 'session',
  'panorama': 'panorama/health',
  'governance': 'governance/approvals',
  'admin': 'admin/accounts',
  // 【2026-11-21 导航重组 · 观测/操作/配置三分】被合并的 16 个旧叶子 key 全部落到新叶子，
  // 合并页再按 BOOT_PANEL 打开对应 Tab（见 pages/hub/*/… 的 LEGACY 表）。
  //   观测：panorama/sensors|monitor → 运行监控；panorama/logs|admin/audit|admin/logs|
  //         governance/audit|admin/export → 日志与审计；admin/dashboard → 系统总览；
  //         governance/pipeline|capabilities|roi|incidents|route-coverage → 治理看板。
  //   操作：governance/settings → 调度与开关（引擎 · 开关中心 Tab）。
  //   配置：admin/users|roles|menus → 账号与权限。
  // 【2026-12-03】平台能力叶子删除：三块读数各有专门叶子，旧深链落到系统总览（功能单位同页）。
  'panorama/platform': 'panorama/health',
  'panorama/sensors': 'panorama/runtime',
  'panorama/monitor': 'panorama/runtime',
  'panorama/logs': 'observability/logs',
  'admin/audit': 'observability/logs',
  'admin/logs': 'observability/logs',
  'governance/audit': 'observability/logs',
  'admin/export': 'observability/logs',
  'admin/dashboard': 'panorama/health',
  'governance/pipeline': 'governance/board',
  'governance/capabilities': 'governance/board',
  'governance/roi': 'governance/board',
  'governance/incidents': 'governance/board',
  'governance/route-coverage': 'governance/board',
  'governance/settings': 'engine',
  'admin/users': 'admin/accounts',
  'admin/roles': 'admin/accounts',
  'admin/menus': 'admin/accounts',
  // 【第二轮 IA】资产管理子项 → 同一面板（页内分类切换）
  'assets/memory': 'assets',
  'assets/prompts': 'assets',
  'assets/tools': 'assets',
  'assets/skills': 'assets',
  'assets/habits': 'assets',
  'assets/inspires': 'assets',
  'assets/hobbies': 'assets',
  'assets/interactions': 'assets',
})

/** key 是否存在于给定导航树（items 可注入，便于测试「迁移后」的树） */
export function isNavKey(key: string, items: HubNavItem[] = HUB_NAV): boolean {
  return flattenNav(items).some((it) => it.key === key)
}

/**
 * key 是否指向**可渲染的叶子**（带 component、没有 children）。
 *
 * 【2026-11-21 为什么补】导航重组曾引入「桶 → 小节 → 叶子」三级：小节 key（如 panorama/run）
 * 只用于展开/折叠，点它不导航（【2026-11-22】小节已取消，但旧深链 ?panel=panorama/run 仍要落默认页）。
 * 旧版 resolveNavKey 只查「key 存在」⇒ 深链 ?panel=panorama/run
 * 会被接受，activeKey 指向一个没有组件的节点，ContentPanel 渲染兜底空白页（"工作台坏了"）。
 * 现在：只有叶子才可作导航目标；桶/小节 key 落到空串（由调用方回退默认页）。
 */
export function isNavLeaf(key: string, items: HubNavItem[] = HUB_NAV): boolean {
  const node = flattenNav(items).find((it) => it.key === key)
  return !!node && !node.children && !!node.component
}

/**
 * 把深链 key 规范化成导航树里**真实存在**的 key。
 *
 * 语义（三条，缺一不可）：
 *   1. key 本身在树里 ⇒ 原样返回。迁移尚未落地时旧 key 仍在，行为与从前完全一致
 *      （不会把旧入口提前指向还没做好的新页，例如阶段 1.3 之前 memory/experience
 *      还不存在，此时 `?panel=experience` 必须继续打开顶层经验库）；
 *   2. key 已不在树里、但命中 LEGACY_NAV_KEY_MAP 且新 key 存在 ⇒ 落到新 key（兼容生效）；
 *   3. 两者都不在树里 ⇒ 空串（navKeyFromSearch 继续拒绝非法/拼错 key，不渲染空白页）。
 */
export function resolveNavKey(key: string, items: HubNavItem[] = HUB_NAV): string {
  if (!key) return ''
  if (isNavLeaf(key, items)) return key
  const mapped = LEGACY_NAV_KEY_MAP[key]
  return mapped && isNavLeaf(mapped, items) ? mapped : ''
}

/**
 * 从 URL search 取导航 key；**不合法（不在导航树里）一律返回空串**
 *
 * 【为什么必须校验】地址栏是可以手改的。若不校验，一个拼错的 `?panel=` 会把
 * activeKey 设成一个不存在的 key ⇒ ContentPanel 渲染兜底空白页，人看到的是
 * "工作台坏了"，而不是"链接写错了"。
 *
 * 【与兼容层的关系】先经 resolveNavKey 做旧 key → 新 key 归一，再保持「非法 key
 * 返回空串」语义不变（见 LEGACY_NAV_KEY_MAP / resolveNavKey）。
 */
export function navKeyFromSearch(search: string): string {
  try {
    const key = new URLSearchParams(search).get(NAV_PANEL_PARAM) ?? ''
    return resolveNavKey(key)
  } catch {
    return ''
  }
}

/** 生成某个导航 key 的**可点击深链**（hash 形态：`#/workbench?panel=xxx`）。

 * 【为什么必须带 hash】本应用是 hash 路由（见 useNavUrlSync：读写的都是 window.location.hash）。
 * 只写 `?panel=tools` 会把 hash 冲掉、命中路径级 query —— 应用读不到 panel，回落到默认
 * 导航（session 会话任务）。2026-11-07 实测：转化评审里「去工具页启用」点下去就跳到了会话任务。
 */
export function hubHref(key: string, extra?: Record<string, string>,
                        options?: { rawKey?: boolean }): string {
  // rawKey：保留原始 key、不归一成合并页父叶子。用于"合并页按**原始 panel** 选初始 Tab"的
  // 深链（2026-12-06 带走页→开关中心：governance/settings 是引擎页「开关中心」Tab 的旧叶子；
  // 归一成 panel=engine 会丢 Tab 意图，落到心跳）。导航层仍按 resolveNavKey 归一，页内自己读原始 panel。
  // 这里不编码 '/'（保留人能读、能手改的形状；URLSearchParams 解析同样认）。
  const resolved = resolveNavKey(key)
  const base = options?.rawKey
    ? '#/workbench?panel=' + key
    : '#/workbench' + searchForNavKey('', resolved)
  if (!extra) return base
  const params = new URLSearchParams()
  for (const [k, v] of Object.entries(extra)) {
    if (v) params.set(k, v)
  }
  const q = params.toString()
  return q ? base + '&' + q : base
}

/** 把导航 key 写进 URL search（保留其它参数；key 为空则删除该参数） */
export function searchForNavKey(search: string, key: string): string {
  try {
    const params = new URLSearchParams(search)
    if (key) {
      params.set(NAV_PANEL_PARAM, key)
    } else {
      params.delete(NAV_PANEL_PARAM)
    }
    const next = params.toString()
    return next ? `?${next}` : ''
  } catch {
    return ''
  }
}
