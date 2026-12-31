/**
 * 记忆管理联机帮助（六个 Tab 的操作指南）—— 2026-12-31 QuickNote 165
 * ------------------------------------------------------------------
 * 为什么要有它：Owner 问「记忆管理叶子下几个 Tab 平时怎么操作、经验库经验是否自动生成、
 * 能否在 UI 手工引入其他智能体的经验」⇒ 把每个 Tab 的常用操作/边界/经验来源写成手册。
 * 与 docs/ui/页面说明/hub-memory.md 同源；改行为先改文档再改这里。
 */
import { BookOpen } from 'lucide-react'
import { Button, ModalBase } from '@/components/ui'

interface Guide {
  title: string
  what: string
  steps: string[]
  note?: string
}

const GUIDES: Guide[] = [
  {
    title: '记忆结构',
    what: '只读总览：记忆分几层、三库（向量记忆 / 知识库 / 经验库）各自存什么、谁写谁读。',
    steps: [
      '先看分层与「谁写谁读」表，弄清每种记忆的数据来源与边界。',
      '再核对各库计数；数字不同源（切片/卡片/经验样本）不必相等。',
      '本页只做导航与说明，写入/删除到对应 Tab 操作。',
    ],
  },
  {
    title: '向量记忆',
    what: '记忆本体：手动录入 + 对话中自动沉淀，统一走向量检索。',
    steps: [
      '语义检索：输入一句话 → 检索 → 结果可展开全文；删除只删向量文档（先确认再删）。',
      '手动添加：写内容/来源/标签 →「写入向量库」，保存后即可被检索；不写会话消息。',
      '最近写入：查看最近 20 条向量文档，可刷新、展开、单条删除（不可撤销）。',
      '导入外部记忆（折叠面板）：选来源（Claude Code / Trae / DSH）→ 生成预览 → 勾选批次并确认后写入；可回滚批次。',
    ],
    note: '导入外部「会话」不在本页：用会话栏「导入会话」。顶部两张统计卡各有真源，不要用一个数字推断另一个。',
  },
  {
    title: '知识库系统',
    what: '知识卡片（概念/实体/洞见）+ 主题类分类 + 融合检索 + 健康巡检。',
    steps: [
      '列表与统计：按状态/类型/主题类筛选；「新建卡片」写结构化卡片，「新增知识文档」直写向量库（纯文本）。',
      '主题类（业务域）决定智能体可读范围：在「智能工坊 → 智能体线」勾选 topics（分身在组装台勾 memory_topics）；general 是默认公共类，可跨智能体共享。',
      '融合检索：输入问题 → 检索（RRF + 双链扩展 + 精排）。',
      '健康巡检：看健康分与孤儿/死链/索引漂移/超期未访问/未裁决矛盾，可点「重新巡检」。',
      '点卡片标题打开详情，可点入链/出链跳转；删除有入链的卡片会被拒并列出引用方。',
    ],
  },
  {
    title: '经验库',
    what: '审阅 / 检索预览 / 统计 / 批次回滚「从会话提炼的经验」。投喂不等于学会。',
    steps: [
      '经验不是页面自动生成的：由离线 CLI 从其他智能体会话提炼（DSH .zstd / Claude Code .jsonl）：python -m agent.experience_cli extract <会话目录或文件> --out samples.ndjson；再用本页「导入经验样本」或接口 POST /api/experience/ingest 写入经验库。',
      '手工引入其他智能体的经验：在「导入经验样本」粘贴单条 JSON、JSON 数组或 NDJSON（字段同 samples.ndjson）→ 预览解析 → 确认导入；返回 accepted / rejected / batch_id。',
      '只收元数据 + diff：含 messages/turns/transcript/raw/reasoning 等原始会话字段会被拒；含密钥/凭据的样本也会被拒。',
      '先用检索预览模拟真实问题验证命中，再点开条目审阅 pass / fail；发现整批污染按批次号回滚（整批删除，不可恢复）。',
    ],
    note: '当前没有定时自动提炼；新经验来自 CLI 提炼或手工导入。导入后记得用真实问题验证是否命中。',
  },
  {
    title: '全库检索',
    what: '一个入口，分面检索向量记忆 / 知识库 / 经验库。',
    steps: [
      '选择分面（向量记忆 / 知识库 / 经验库）→ 输入问题 → 检索。',
      '各面分数口径不同，结果不跨面混排；用于验证「有没有记住 / 能不能命中」。',
    ],
  },
  {
    title: '记忆运维',
    what: '审查 / 压缩 / 长期摘要 / 窗口监控 / 向量维护 / 对话缓冲消息删除。',
    steps: [
      '记忆审查：读取最新审查结果，或触发一次完整审查（算陈旧/重复）。',
      '压缩：阅读后果说明并确认后触发（会改写来源数据）。',
      '长期摘要：盲写（后端无读接口），勾确认后才能保存/清空。',
      '窗口监控：更新配置（启用/空闲阈值/轮询间隔等）、查看当前窗口与事件、清空事件（不可撤销，先确认）。',
      '向量维护：查看最近向量、按 id 查看、新增/批量新增、清空向量库（不可撤销，先确认）。',
      '对话缓冲消息删除：按 msg_id 先「查一下」再「确认删除」；只影响对话缓冲，不影响向量库。',
    ],
    note: '改写/清空类动作都不可撤销且要求显式确认；不确定时先导出或先预览。',
  },
]

export default function MemoryHelp({ open, onClose }: { open: boolean; onClose: () => void }) {
  if (!open) return null
  return (
    <ModalBase
      open
      onClose={onClose}
      title="记忆管理使用手册"
      header={(
        <span className="flex items-center gap-2">
          <BookOpen size={14} className="text-primary" />
          记忆管理 · 使用手册
          <span className="text-caption font-normal text-muted-foreground">记忆结构 / 向量记忆 / 知识库系统 / 经验库 / 全库检索 / 记忆运维</span>
        </span>
      )}
      width="max-w-3xl"
      scrollable
      closeButton
      testId="memory-hub-help"
      footer={<Button type="button" variant="accent" size="xs" onClick={onClose}>知道了</Button>}
    >
      <div className="space-y-3 text-caption leading-relaxed text-slate-300" data-testid="memory-hub-help-body">
        <p className="rounded-md border border-cyan-900/50 bg-cyan-950/20 px-2.5 py-2">
          <strong className="text-cyan-200">先记住三句话：</strong>
          记忆是对话上下文，知识是结构化卡片，经验是任务样本——三库各有真源、互相不等。
          改写/清空类动作一律先确认；经验库的经验不是页面自动生成的。
        </p>
        {GUIDES.map((g, i) => (
          <section key={g.title} className="rounded-lg border border-slate-800 bg-slate-900/50 p-3">
            <h3 className="text-body font-semibold text-slate-100">{i + 1}. {g.title}</h3>
            <p className="mt-0.5 text-slate-400">{g.what}</p>
            <ol className="ml-4 mt-1.5 list-decimal space-y-1">
              {g.steps.map((s, j) => <li key={j}>{s}</li>)}
            </ol>
            {g.note && <p className="mt-1.5 text-amber-300/90">注意：{g.note}</p>}
          </section>
        ))}
      </div>
    </ModalBase>
  )
}
