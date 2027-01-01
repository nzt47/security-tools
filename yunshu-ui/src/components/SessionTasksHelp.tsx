/**
 * 会话任务 · 联机帮助（它是什么 / 能做什么 / 怎么操作 / 边界）
 * ------------------------------------------------------------------
 * 为什么要有它：这一页把「任务台账」从接口变成可读可处置的界面，用户最容易问：
 *   ① 任务和会话/计划任务什么关系？② 排队中/阻塞/取消中是什么意思？
 *   ③ 取消/恢复/人工裁决各会做什么？④ 页面为空是不是坏了？
 * 内容与页面按钮、后端判据逐字对齐（开关 CP_TASK_LEDGER_ENABLED 默认关；
 * 恢复只对 blocked 且无 uncertain 步骤生效；人工裁决只对 uncertain 步骤生效）。
 */
import { BookOpen, ListChecks, RotateCcw, ShieldQuestion } from 'lucide-react'
import { Button, ModalBase } from '@/components/ui'

const FAQ: ReadonlyArray<{ q: string; a: string }> = [
  {
    q: '列表是空的，是坏了吗？',
    a: '先看页面顶部：如果提示「任务台账未启用」，说明后端开关 CP_TASK_LEDGER_ENABLED 还是 0（默认关）——开启并重启后端后才会产生任务记录。开关开启后仍为空，通常意味着还没有工作台回合、收件箱投递或委派任务被记入台账。',
  },
  {
    q: '任务和会话、计划任务是一回事吗？',
    a: '不是。会话是对话历史，计划任务是触发器，任务是「一次用户可见的执行实例」：工作台一轮对话、收件箱里一条待投递消息、计划任务一次投递、委派子任务各是一条任务。任务通过 session_id / trace_id / parent_task_id 与它们关联，但不替代它们。',
  },
  {
    q: '排队中、运行中、已阻塞、取消中分别是什么意思？',
    a: '排队中 = 已登记但还没开始执行（例如收件箱投递等会话空闲）；运行中 = 执行器正在跑；已阻塞 = 等待依赖、审批、用户或进程中断后待恢复；取消中 = 已收到取消请求，等待执行器或看门狗确认收尾。终态为已成功 / 部分成功 / 失败 / 已取消。',
  },
  {
    q: '点「取消任务」会发生什么？',
    a: '排队中的任务立即变为已取消，收件箱里对应的待投递条目也会被撤下；运行中的任务先转「取消中」并触发中止回调，由执行器收尾或看门狗在宽限期后收敛为已取消。已经执行完的工具副作用不会被回滚。',
  },
  {
    q: '点「恢复任务」会发生什么？',
    a: '只对「已阻塞（进程中断 / 需人工裁决）」的任务开放：后端把任务置回运行中并以后台 runner 从检查点续跑。存在 uncertain 步骤时必须先在详情里人工裁决；连续中断两次及以上需要确认崩溃循环（本页按后端返回的提示走，不自动确认）。',
  },
  {
    q: '人工裁决（标记成功 / 标记失败）有风险吗？',
    a: '有：它改变的是台账对步骤结果的认定，会影响任务能否恢复与收口（失败步骤未解除时任务至多「部分成功」）。只应在核对过工作区/工具结果后使用；裁决会写事件与审计，当前不提供撤销。',
  },
]

export default function SessionTasksHelp({ open, onClose }: { open: boolean; onClose: () => void }) {
  if (!open) return null
  return (
    <ModalBase
      open
      onClose={onClose}
      title="会话任务使用手册"
      header={(
        <span className="flex items-center gap-2">
          <BookOpen size={14} className="text-primary" /> 会话任务 · 使用手册
          <span className="text-caption font-normal text-muted-foreground">它是什么、状态怎么读、处置动作怎么用</span>
        </span>
      )}
      width="max-w-3xl"
      scrollable
      closeButton
      testId="session-tasks-help-modal"
      footer={<Button type="button" onClick={onClose} variant="accent" size="xs">知道了</Button>}
    >
      <div className="text-caption leading-relaxed text-slate-300" data-testid="session-tasks-help-body">
        <p className="rounded-md border border-cyan-900/50 bg-cyan-950/20 px-2.5 py-2">
          <strong className="text-cyan-200">一句话：</strong>
          会话任务是<strong className="text-slate-100">一次执行实例</strong>的台账——
          把「排队 / 运行 / 阻塞 / 失败」和失败原因摊开，让你不用翻日志就能判断这一轮到底跑完没有、卡在哪一步。
        </p>

        <div className="mt-3 flex items-center gap-1.5 text-body font-medium text-slate-100">
          <ListChecks size={13} /> 它是什么
        </div>
        <ul className="mt-1 list-disc space-y-1 pl-4">
          <li>每条任务有唯一 <code className="text-cyan-300">task_id</code>，状态只有 8 种：排队中 / 运行中 / 已阻塞 / 取消中 / 已成功 / 部分成功 / 失败 / 已取消。</li>
          <li>任务记录会落步骤（LLM 调用、工具调用）与事件时间线；成功由收口聚合判定，模型说「完成」不算数。</li>
          <li>工作台回合、收件箱投递、计划任务投递、委派子任务都会记入台账；任务不是会话历史，也不替代 <code className="text-cyan-300">goal</code> 或 todo。</li>
          <li>数据源：<code className="text-cyan-300">/api/session-tasks/*</code>（需令牌；开关 <code className="text-cyan-300">CP_TASK_LEDGER_ENABLED</code> 默认关，关时接口 404 disabled）。</li>
        </ul>

        <div className="mt-3 flex items-center gap-1.5 text-body font-medium text-slate-100">
          <RotateCcw size={13} /> 能做什么
        </div>
        <div className="mt-1 space-y-1.5">
          <div className="rounded-md border border-slate-800 bg-slate-950/40 px-2.5 py-1.5">
            <div className="font-medium text-slate-100">概览与列表</div>
            <div>顶部统计各状态数量、未结束任务数、最老运行时长、24h 失败/部分数与心跳超时数；列表最多显示最近 50 条，可按状态/会话 id 精确筛选。</div>
          </div>
          <div className="rounded-md border border-slate-800 bg-slate-950/40 px-2.5 py-1.5">
            <div className="font-medium text-slate-100">任务详情</div>
            <div>点列表里的「详情」：看阻塞原因、等待对象、错误码与错误消息、最近 50 个步骤（尝试次数/耗时/输入输出预览/失败分类）、最近 200 条原始事件。提示词与结果只展示截断后的预览（不显示全文）。</div>
          </div>
          <div className="rounded-md border border-slate-800 bg-slate-950/40 px-2.5 py-1.5">
            <div className="font-medium text-slate-100">取消任务 / 恢复任务</div>
            <div>取消：排队中立即取消，运行中转入「取消中」并由执行器收尾；已产生的副作用不回滚。恢复：只对已阻塞（进程中断 / 需人工裁决）的任务开放，先满足裁决要求再由后台续跑。</div>
          </div>
          <div className="rounded-md border border-slate-800 bg-slate-950/40 px-2.5 py-1.5">
            <div className="font-medium text-slate-100">人工裁决</div>
            <div>标为 uncertain（不确定）的步骤会出现「标记成功 / 标记失败」：标记成功解除该失败；标记失败仍计入未解决失败，<strong className="text-red-300">不能撤销</strong>。</div>
          </div>
        </div>

        <div className="mt-3 flex items-center gap-1.5 text-body font-medium text-slate-100">
          <ShieldQuestion size={13} /> 怎么操作（照做就行）
        </div>
        <ol className="mt-1 list-decimal space-y-1 pl-4">
          <li><strong>先看概览</strong>：有没有排队/运行中/已阻塞/stale（心跳超时）——先定位哪类异常。</li>
          <li><strong>点「详情」看卡在哪</strong>：读阻塞原因与失败步骤；失败步骤的 error_code / error_class / input_preview 会告诉你下一步。</li>
          <li><strong>需要中止就取消</strong>：确认不是有用的长任务后再点「取消任务」；已结束任务没有取消按钮。</li>
          <li><strong>需要续跑先满足前置</strong>：存在 uncertain 步骤 → 先在步骤表里人工裁决 → 再点「恢复任务」；连续中断提示需确认崩溃循环时按接口返回的提示处理。</li>
          <li><strong>动作后看提示</strong>：成功/失败都会在页头下方显示；失败会带后端中文原因（如开关未启用、runner 不可用、版本已变化）。</li>
        </ol>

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
          <strong>边界：</strong>恢复不会自动执行任何写/执行类工具重放——未完成步骤只会标为 uncertain，需人工裁决；取消不可回滚已发生的副作用；开关关闭时本页只显示未启用提示，不会创建任务库文件。
        </p>
        <p className="mt-3 text-caption text-muted-foreground">
          文档位置：docs/ui/页面说明/hub-governance-session-tasks.md
        </p>
      </div>
    </ModalBase>
  )
}
