/**
 * 分身 · 任务板 · 联机帮助（设计目的 / 能做什么 / 操作条件 / 说人话的流程）
 * ------------------------------------------------------------------
 * 为什么要有它：任务板上的「认领 / 释放 / 交接 / 重试 / 标记」是**协作语义**，
 * 名字看起来像"让任务跑/停"，其实一个都不改执行结果（口径 §16）。页面上只有按钮，
 * 用户最容易问的三件事恰好都能在这里答：
 *   ① 这块板是干什么的？谁写进去的？（委派链路的公共台账，不是第二个消息中心）
 *   ② 我点了会发生什么？什么时候点不了？（条件表逐条对得上按钮的禁用条件）
 *   ③ 我到底该怎么办？（三个最常见的场景，按步骤说）
 *
 * 内容与后端/前端实现**逐字对得上**（按钮文案、轮次上限、批量上限、租约时长）；
 * 改按钮或改判据时请回来同步这里，别让帮助文档变成"另一个口径"。
 */
import { BookOpen, ClipboardList, Handshake, RotateCcw, UserCheck, UserMinus } from 'lucide-react'
import { Button, ModalBase } from '@/components/ui'

/** 一个动作的说明（条件 / 效果），与行内按钮一一对应 */
export interface BoardActionHelp {
  key: string
  label: string
  icon: typeof UserCheck
  when: string
  effect: string
}

export const BOARD_ACTIONS_HELP: BoardActionHelp[] = [
  {
    key: 'claim', label: '认领', icon: UserCheck,
    when: '这条任务还没有人认领（或认领人就是「认领身份」框里的你）。他人持有**未过期租约**时按钮是灰的。',
    effect: '把「认领」写成你，并给你一段默认 30 分钟的租约。不改任务状态：它不会因此开始、也不会因此停下。',
  },
  {
    key: 'release', label: '释放', icon: UserMinus,
    when: '只有**当前认领人**能点（别人的任务你释放不了）。',
    effect: '清空认领人与租约，任务回到「未认领」；之后任何人都可以认领或重试。',
  },
  {
    key: 'handoff', label: '交接', icon: Handshake,
    when: '只有**当前认领人**能点；弹窗里必须填一个新的接手人。',
    effect: '认领人换成对方、租约重算（30 分钟）；**重试权随之转移** —— 你不再能重试这条任务。',
  },
  {
    key: 'retry', label: '重试', icon: RotateCcw,
    when: '状态是**失败**、看板上有上一轮的 delegation_id、轮次 < 2，且不是他人持有效租约。已到第 2 轮 / 无派发记录时按钮不出现。',
    effect: '用看板上记录的**目标**走既有的「二次派发」，记成第 2 轮；会**消耗 token**，所以点之前有确认对话框。',
  },
]

/** 常见问题（说人话） */
const FAQ: ReadonlyArray<{ q: string; a: string }> = [
  {
    q: '认领之后任务会自动跑吗？',
    a: '不会。认领只是"这条我来跟"的协作标记（口径：任务板的动作都不改 status）。真正执行只有两条路：母体派发（fan_out / delegate），或对失败任务点「重试」。',
  },
  {
    q: '为什么「重试」按钮有时候不出现？',
    a: '三种情况：① 不是失败任务；② 已经是第 2 轮（二次派发最多两轮，再要就新建任务）；③ 别人认领了且租约还没过期（先「交接」接过来，或等租约过期）。',
  },
  {
    q: '「标记」会把失败改成成功吗？',
    a: '不会。它只加一个"人已看过"的时间戳，把这条移出「待介入」视图；状态、成绩、执行结果一律不动。下一次真实执行会写新的一行，标记自然消失。',
  },
  {
    q: '「本页失败全部标记已处理」会删数据吗？',
    a: '不会。它只处理**当前这一页**（每页最多 100 条、后端批量上限 200），数据全在；切到「失败」视图仍然查得到，也仍然可以单条重试。',
  },
  {
    q: '任务板上的「共 N 个任务（事件 M 行）」是什么？',
    a: 'N 是**折叠后**的任务数（同一个 task_id 的多次更新算一条），M 是 append-only 的事件行数。两者分别披露，避免拿事件数冒充任务数；「当前显示 X / 命中 Y」= 本页 X 条、过滤命中 Y 条。',
  },
  {
    q: '认领身份要不要填真名？',
    a: '填你希望别人看到的名字即可。它是界面上的自由文本，**没有身份绑定**，所以不构成权限，只用于团队协作约定（同一台机器上换个名字就能改认领，这是已知边界）。',
  },
]

/** 三种最常见的使用流程 */
const FLOWS: ReadonlyArray<{ title: string; steps: string[] }> = [
  {
    title: '场景 A：我看到一条失败，想再跑一次',
    steps: [
      '切到「失败」视图，看清「任务」列的目标（重试用的就是这段文字，超过 160 字会被截断）。',
      '点「认领」把自己写成认领人（可选，但推荐：这样别人不会同时重试）。',
      '点「重试」→ 确认对话框会再念一遍目标与"记成第 2 轮、消耗 token" → 确认。',
      '等这一轮跑完：任务会以第 2 轮的新状态重新出现在板上（旧的失败被标成"被取代"）。',
    ],
  },
  {
    title: '场景 B：两个人跟同一条任务，我要交给对方',
    steps: [
      '先确认认领人是你（「认领」列显示你的名字；不是你则先让对方「释放」或你等他过期）。',
      '点「交接」，在弹窗里填接手人的名字 → 「确认交接」。',
      '对方成为认领人：只有他能「释放 / 交接 / 重试」；你这边这三个按钮会变灰。',
    ],
  },
  {
    title: '场景 C：历史失败太多，把「待介入」清干净',
    steps: [
      '默认的「待介入」视图就是需要人看的任务（待办 / 进行中 / 失败且未标记）。',
      '确认这一页的失败都不需要重跑了 → 点「本页失败全部标记已处理（N）」。',
      '清完这一页会重新拉取；还有剩下的就翻页再清。数据不删，切到「失败」仍可逐条查看/重试。',
    ],
  },
]

export default function TaskBoardHelp({ open, onClose }: { open: boolean; onClose: () => void }) {
  if (!open) return null
  return (
    <ModalBase
      open
      onClose={onClose}
      title="任务板使用手册"
      header={(
        <span className="flex items-center gap-2">
          <BookOpen size={14} className="text-primary" /> 分身 · 任务板
          <span className="text-caption font-normal text-muted-foreground">它是什么、四个按钮怎么用、什么时候能点</span>
        </span>
      )}
      width="max-w-3xl"
      scrollable
      closeButton
      footer={<Button type="button" onClick={onClose} variant="accent" size="xs">知道了</Button>}
    >
      <div className="text-caption leading-relaxed text-slate-300" data-testid="board-help-body">
        <p className="rounded-md border border-cyan-900/50 bg-cyan-950/20 px-2.5 py-2">
          <strong className="text-cyan-200">一句话：</strong>
          任务板是委派任务的<strong className="text-slate-100">公共台账</strong>——回答"有哪些任务、谁在跟、
          失败了要不要重跑"。它<strong className="text-slate-100">不执行任务、不改成绩</strong>：
          认领 / 释放 / 交接只是协作标记，重试才真的会再派发一轮，标记只是把噪音移出视野。
        </p>

        <div className="mt-3 flex items-center gap-1.5 text-body font-medium text-slate-100">
          <ClipboardList size={13} /> 设计目的（当初为什么要这块板）
        </div>
        <ul className="mt-1 list-disc space-y-1 pl-4">
          <li><strong>同一个目标被重复派发</strong>：分身 / 子代理并行时，两个人可能同时重跑同一条失败任务 ⇒「认领 + 租约」让"谁在跟"可见，重试权归认领者。</li>
          <li><strong>失败容易"看过就忘"</strong>：失败任务需要一个归口 ⇒「待介入」视图 +「标记已处理」把处理过的折叠起来（不删数据）。</li>
          <li><strong>协作面必须与执行结果解耦</strong>：谁在做、谁接手，不能伪造"跑完了" ⇒ 所有动作都不改 status（口径 §16）。</li>
          <li><strong>人要知道"板上一共有多少"</strong>：旧实现只读文件尾窗（1363 个任务只显示 50 个）⇒ 现在全量折叠，并把"退回尾窗"如实标出来。</li>
        </ul>

        <div className="mt-3 text-body font-medium text-slate-100">能做什么 / 不做什么</div>
        <div className="mt-1 grid gap-1.5 sm:grid-cols-2">
          <div className="rounded-md border border-emerald-900/50 bg-emerald-950/20 px-2.5 py-1.5">
            <div className="font-medium text-emerald-200">能做</div>
            <div>看全量任务与三组读数 · 认领 / 释放 / 交接 · 失败「重试」（第 2 轮）· 标记已处理 · 本页批量标记。</div>
          </div>
          <div className="rounded-md border border-slate-700 bg-slate-900/40 px-2.5 py-1.5">
            <div className="font-medium text-slate-200">不做</div>
            <div>不改变执行状态与成绩 · 认领不会开始/停止任务 · 不是审批（审批去「审批收件箱」）· 不删数据 · 不是第二个消息中心（告警去顶栏铃铛）。</div>
          </div>
        </div>

        <div className="mt-3 text-body font-medium text-slate-100">四个按钮：条件与效果</div>
        <div className="mt-1 space-y-1.5">
          {BOARD_ACTIONS_HELP.map((a) => {
            const Icon = a.icon
            return (
              <div key={a.key} className="rounded-md border border-slate-800 bg-slate-950/40 px-2.5 py-1.5" data-testid={'board-help-action-' + a.key}>
                <div className="flex items-center gap-1.5 font-medium text-slate-100">
                  <Icon size={12} className="text-cyan-300" /> {a.label}
                </div>
                <div className="mt-0.5"><span className="text-slate-500">什么时候能点：</span>{a.when}</div>
                <div><span className="text-slate-500">点了会怎样：</span>{a.effect}</div>
              </div>
            )
          })}
        </div>

        <div className="mt-3 text-body font-medium text-slate-100">三个最常见的流程（照做就行）</div>
        <div className="mt-1 space-y-1.5">
          {FLOWS.map((f) => (
            <div key={f.title} className="rounded-md border border-slate-800 bg-slate-950/40 px-2.5 py-1.5">
              <div className="font-medium text-slate-100">{f.title}</div>
              <ol className="mt-0.5 list-decimal space-y-0.5 pl-4">
                {f.steps.map((s, i) => <li key={i}>{s}</li>)}
              </ol>
            </div>
          ))}
        </div>

        <div className="mt-3 text-body font-medium text-slate-100">读数的意思</div>
        <ul className="mt-1 list-disc space-y-1 pl-4">
          <li><strong>共 N 个任务（事件 M 行）</strong>：N = 按 task_id 折叠后的任务数；M = append-only 事件行数（同一任务每次更新一行）。</li>
          <li><strong>待介入</strong>：待办 / 进行中 / 失败，且**没有被标记已处理** —— 默认视图就只显示这些。</li>
          <li><strong>当前显示 X / 命中 Y</strong>：本页 X 条，当前筛选一共命中 Y 条（还有更多就翻页/换筛选）。</li>
          <li><strong>"看板文件过大"</strong>：文件超过全量读上限，读数只覆盖最近窗口 —— 这时不要把它当全量。</li>
        </ul>

        <div className="mt-3 text-body font-medium text-slate-100">常见问题</div>
        <div className="mt-1 space-y-1">
          {FAQ.map((f) => (
            <div key={f.q} className="rounded-md border border-slate-800 px-2.5 py-1.5">
              <div className="font-medium text-slate-100">Q：{f.q}</div>
              <div className="text-slate-400">A：{f.a}</div>
            </div>
          ))}
        </div>

        <p className="mt-3 rounded-md border border-amber-900/50 bg-amber-950/20 px-2.5 py-1.5 text-amber-200">
          <strong>已知边界：</strong>认领身份是界面自由文本（没有身份绑定）⇒ 它不构成权限；重试最多两轮（再要请新建任务）；
          claim / handoff **不接调度器**（不会自动派发）；「批量重试」刻意不做（避免一次烧 N 次 token）。
        </p>
      </div>
    </ModalBase>
  )
}
