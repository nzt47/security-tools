/**
 * 回放中心 · 联机帮助（它是什么 / 三个按钮怎么用 / 数据为什么大 / 清理怎么做）
 * ------------------------------------------------------------------
 * 为什么要有它：这一页只有按钮和一段 JSON，用户最容易问的四件事恰好都能在这里答：
 *   ① 回放是什么、谁产生的？（rrweb 会话事件流，前端按采样率上传）
 *   ② 元数据 / 数据 有什么区别？为什么数据会几十万字符？
 *   ③ 我看不到内容 / 点了像卡死？（已改成抽屉 + 截断预览，这里解释边界）
 *   ④ 清理会不会误删？（先 dry_run 预览、再勾确认；物理删除不可恢复）
 *
 * 内容与页面按钮、后端判据逐字对齐（days 1~365、预览只读、最多列 200 条）。
 */
import { BookOpen, Database, Film, Trash2 } from 'lucide-react'
import { Button, ModalBase } from '@/components/ui'

const FAQ: ReadonlyArray<{ q: string; a: string }> = [
  {
    q: '为什么列表是空的 / 很少？',
    a: '回放由前端按采样率上传（VITE_REPLAY_SAMPLE_RATE，默认 1%），且列表默认只看最近 24 小时。没有回放通常意味着：采样没命中、超出保留期被清理、或这段时间没有需要排障的会话。',
  },
  {
    q: '「元数据」和「数据」有什么区别？',
    a: '元数据 = 这一条回放的索引：replay_id / 时间 / 大小 / 事件数 / 关联的 trace_id、user_session_id、error_id（体积小，秒开）。数据 = rrweb 事件数组本体（DOM 快照 + 增量事件，决定回放能不能播），几十万字符很常见。',
  },
  {
    q: '点「数据」以前会卡死，现在呢？',
    a: '现在取回的是原始文本，不做 JSON.parse、不做缩进美化，并且只渲染前 120,000 字符（超出会明确标「预览已截断」）。全文用「复制全文」或「下载 JSON」——浏览器不会因为一次渲染几十万字符而卡住。',
  },
  {
    q: '回放能直接播放吗？',
    a: '这一页只提供原始事件 JSON（给 rrweb-player 消费的格式）：用于核对现场、导出给外部工具。页内播放器不在本页范围内。',
  },
  {
    q: '清理会不会误删？',
    a: '必须先点「预览（dry_run，不删除）」：后端只读查询、列出将删的条数与明细；看清后勾「我确认删除这些过期回放」，「执行清理」才可点。执行是文件 + 索引一起物理删除，不可恢复。',
  },
  {
    q: '预览说 200 条，是真的只有 200 条吗？',
    a: '不是。预览最多列出前 200 条（响应体积上限），但上面的「将删除 N 条 / 共 X MB」是**全部**过期记录的口径；执行会按全部过期记录删除。',
  },
]

export default function ReplayHelp({ open, onClose }: { open: boolean; onClose: () => void }) {
  if (!open) return null
  return (
    <ModalBase
      open
      onClose={onClose}
      title="回放中心使用手册"
      header={(
        <span className="flex items-center gap-2">
          <BookOpen size={14} className="text-primary" /> 回放中心 · 使用手册
          <span className="text-caption font-normal text-muted-foreground">它是什么、三个按钮怎么用、数据为什么大、怎么清理</span>
        </span>
      )}
      width="max-w-3xl"
      scrollable
      closeButton
      testId="replay-help-modal"
      footer={<Button type="button" onClick={onClose} variant="accent" size="xs">知道了</Button>}
    >
      <div className="text-caption leading-relaxed text-slate-300" data-testid="replay-help-body">
        <p className="rounded-md border border-cyan-900/50 bg-cyan-950/20 px-2.5 py-2">
          <strong className="text-cyan-200">一句话：</strong>
          回放中心是<strong className="text-slate-100">排障现场</strong>——把用户在页面上的真实操作序列（rrweb 事件流）
          存下来，事后能复原“当时到底发生了什么”。它<strong className="text-slate-100">不产生数据</strong>：
          数据由前端采样上传，这里只做<strong>查 / 看 / 清</strong>。
        </p>

        <div className="mt-3 flex items-center gap-1.5 text-body font-medium text-slate-100">
          <Film size={13} /> 它是什么、谁写进来的
        </div>
        <ul className="mt-1 list-disc space-y-1 pl-4">
          <li>前端用 <code className="text-cyan-300">rrweb</code> 录 DOM 快照 + 增量事件，按采样率（默认 1%）与“出错/慢请求”触发上传 <code className="text-cyan-300">POST /api/replay/upload</code>。</li>
          <li>后端压缩落盘 + 建索引（replay 表），本页读 <code className="text-cyan-300">GET /api/replay/list</code> 与 <code className="text-cyan-300">/api/replay/&lt;id&gt;</code>、<code className="text-cyan-300">/api/replay/&lt;id&gt;/data</code>。</li>
          <li>与错误 / 追踪 / 用户会话用 <code className="text-cyan-300">trace_id / error_id / user_session_id</code> 关联（右上「关联统计」就是这个窗口内的关联率）。</li>
        </ul>

        <div className="mt-3 flex items-center gap-1.5 text-body font-medium text-slate-100">
          <Database size={13} /> 三个按钮：条件与效果
        </div>
        <div className="mt-1 space-y-1.5">
          <div className="rounded-md border border-slate-800 bg-slate-950/40 px-2.5 py-1.5">
            <div className="font-medium text-slate-100">元数据</div>
            <div>打开右侧抽屉的「元数据」页：索引字段（大小/事件数/关联 id），不含事件正文；可一键复制。</div>
          </div>
          <div className="rounded-md border border-slate-800 bg-slate-950/40 px-2.5 py-1.5">
            <div className="font-medium text-slate-100">数据</div>
            <div>打开抽屉的「数据」页：拉原始事件 JSON，<strong>只预览前 120,000 字符</strong>（超出标注截断），
              全文可「复制全文 / 下载 JSON」。这里刻意不解析、不缩进 —— 大 JSON 一渲染就会卡死主线程。</div>
          </div>
          <div className="rounded-md border border-slate-800 bg-slate-950/40 px-2.5 py-1.5">
            <div className="font-medium text-slate-100">清理（页头右侧）</div>
            <div>弹窗内设置「保留最近 N 天（1~365）」→「预览（dry_run，不删除）」列出将删条数/大小/明细 →
              勾确认 →「执行清理」。<strong className="text-red-300">物理删除，不可恢复。</strong></div>
          </div>
        </div>

        <div className="mt-3 flex items-center gap-1.5 text-body font-medium text-slate-100">
          <Trash2 size={13} /> 操作流程（照做就行）
        </div>
        <ol className="mt-1 list-decimal space-y-1 pl-4">
          <li><strong>先找现场</strong>：看列表的 <code>created_at</code>、URL、大小；必要时把「条数」调大或刷新。</li>
          <li><strong>核对索引</strong>：点「元数据」，确认 trace / error / 会话 id —— 这是把它和错误、追踪对上的关键。</li>
          <li><strong>看事件</strong>：点「数据」；小体量直接读，大体量用「下载 JSON」交给 rrweb-player 或脚本复查。</li>
          <li><strong>要清就清干净的过期数据</strong>：页头「清理」→ 预览 → 勾确认 → 执行；执行后列表自动刷新。</li>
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
          <strong>隐私与边界：</strong>回放里是真实用户的行为与页面内容（可能含输入框文本），属于敏感数据：
          只在本机排障时查看，导出/外发前先脱敏；保留期到期后按本页流程清理。
        </p>
      </div>
    </ModalBase>
  )
}
