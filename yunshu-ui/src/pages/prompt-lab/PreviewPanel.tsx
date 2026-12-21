/**
 * PreviewPanel —— 提示词实验室右侧实时预览面板
 * 从 prompt-lab/index.tsx 拆分（原 aside 部分）。
 *
 * 【2026-11-15 重排：去掉「模拟 / 真实接口」双模式，再去掉"模拟输出"】
 * Owner 原话：「实时预览怎么还分 模拟 和 真实接口？看不懂。」→「你真知我，按你说的做。」
 * 原来的设计把两件不同的事并列成"两种预览模式"，而"模拟"其实**不是模型输出** ——
 * 它只是把滑块组合翻译成人话（lib/promptFactors.simulateOutput），却长得像一段回答。
 * 现在（两步走完）：
 *   1. 主路径只有一条 —— 「试跑一次（真实模型）」，一个按钮，默认走云枢已配置的模型；
 *   2. 自己填 Endpoint/API Key 的入口收进折叠的「高级」里（默认不用碰）；
 *   3. **"模拟输出"整块删除**（连带 lib 里的 simulateOutput 一起删）：面板只留
 *      系统提示词 / 生成的提示词 / 真跑结果 / 效果评估 / Token / 导出。
 * 组件不再接收 mode / onModeChange / sim。
 */
import { useEffect, useRef } from 'react';
import { Loader2, Settings2, Download, Wrench } from 'lucide-react';
import { Button, Checkbox, Input } from '@/components/ui'
import { usePromptLabStore } from '../../stores/usePromptLabStore';

/** 最近一次试跑的真实读数；只描述这是哪次请求/返回多大，不是回答质量评分 */
export interface TrialMeta {
  elapsedMs: number;
  model: string;
  provider: string;
  outputChars: number;
  outputTokensEstimate: number;
}

export interface PreviewUsage {
  systemTotal: number;
  userTokens: number;
  total: number;
  windowSize: number;
  usedPct: number;
}

interface PreviewPanelProps {
  /**
   * 这个预览属于哪个 Tab（2026-11-15 Owner：「把 身份提示词 及身份提示词变化产生的实时预览
   * 拆成一个 TAB」）：
   *  · 'identity' —— 只显示「最终注入文本」（由 ① 分节配置的开关组装）
   *  · 'factors'  —— 显示因素滑块的产物：生成的提示词 / 试跑 / 评估 / Token / 导出
   */
  part: 'identity' | 'factors';
  /**
   * 「不在 system message 模板里」的节（emit_stage ≠ system_prompt：tools 参数 / 独立 system
   * 消息 / 用户消息前置 / 运行期注入）。2026-11-15 Owner 问「为什么到 ## 记忆线索 {memory_context}
   * 就没有下文了」——就是因为 LifeTrace / 工作记忆 / 工具定义这些**本来就不在模板里**，
   * 它们按发出阶段走别的通道；这段文本只到模板的最后一行。列表由界面按后端 emit_stage 现算，
   * 不写死。2026-12-21：启用与未启用都列（未启用标「不发出」）；emitText 是后端给出的
   * 通道/发出说明，供左侧卡片悬停/聚焦时在右侧高亮对应项。
   */
  offTemplateSections?: { key: string; label: string; stageLabel: string; stage: string; enabled: boolean; emitText: string }[];
  /** 注入 system message：后端身份提示词配置生成的模板（可含运行时占位符） */
  systemPrompt: string;
  /**
   * 聚焦面板项的发出内容：命中则在该段高亮。
   *  · identity：左侧身份提示词节的原文；
   *  · factors：左侧因素的对应内容（试跑提示词里的段落/行，或「本次请求参数」里的一项）。
   */
  highlightSnippet?: string | null;
  prompt: string;
  /** 本次试跑将发送的取样/长度参数（只用于展示，真实值随请求发送） */
  requestSummary?: string;
  /** 最近一次试跑的真实读数（耗时/返回模型/输出规模） */
  trialMeta?: TrialMeta | null;
  token: PreviewUsage;
  llmOutput: string | null;
  llmError: string | null;
  llmLoading: boolean;
  onRunLlm: () => void;
  onExport: (kind: 'json' | 'csv') => void;
}

/** 把模板按高亮片段切成 [前, 片段, 后]，未命中时返回 null（不做高亮） */
export function splitHighlight(
  text: string,
  snippet?: string | null,
): [string, string, string] | null {
  const s = (snippet ?? '').trim();
  if (!text || !s) return null;
  const idx = text.indexOf(s);
  if (idx < 0) return null;
  return [text.slice(0, idx), s, text.slice(idx + s.length)];
}

/**
 * 高亮段不在预览滚动视口里时，算出要让该段居中的 scrollTop；已完整可见/无需滚动返回 null。
 * 只算 `.pl-preview` 自己的滚动（不滚外层页面）：否则悬停左侧行时页面会被一起滚走，
 * 指针离开该行 → 高亮消失，反复抖动。坐标都相对预览盒顶边。
 */
export function highlightScrollTop(
  m: { markTop: number; markBottom: number; scrollTop: number; scrollHeight: number; clientHeight: number },
  margin = 16,
): number | null {
  if (m.clientHeight <= 0 || m.scrollHeight <= m.clientHeight) return null;
  if (m.markTop >= margin && m.markBottom <= m.clientHeight - margin) return null;
  const markHeight = Math.max(1, m.markBottom - m.markTop);
  const room = Math.max(1, m.clientHeight - margin * 2);
  const offset = markHeight >= room ? margin : (m.clientHeight - markHeight) / 2;
  const target = Math.round(m.scrollTop + m.markTop - offset);
  return Math.max(0, Math.min(target, Math.max(0, Math.round(m.scrollHeight - m.clientHeight))));
}

export default function PreviewPanel({
  part,
  offTemplateSections,
  systemPrompt,
  highlightSnippet,
  prompt,
  requestSummary,
  trialMeta,
  token,
  llmOutput,
  llmError,
  llmLoading,
  onRunLlm,
  onExport,
}: PreviewPanelProps) {
  const llm = usePromptLabStore((s) => s.llm);
  const setLlm = usePromptLabStore((s) => s.setLlm);
  const hl = part === 'identity' ? splitHighlight(systemPrompt, highlightSnippet) : null;
  // 非模板节不在 systemPrompt 里：从右侧清单的「通道/发出说明」里找同一片段高亮
  // （2026-12-21：工具定义 / 智能工具选择 / 工具催促消息 / 工作记忆 等卡片悬停时）。
  const offHl = part === 'identity' && !hl && highlightSnippet
    ? (offTemplateSections ?? [])
        .map((s) => ({ key: s.key, parts: splitHighlight(s.emitText, highlightSnippet) }))
        .find((x) => x.parts) ?? null
    : null;
  // 因素 Tab：先在试跑提示词里找，找不到（模型参数不在提示词里）再去「本次请求参数」里找
  const promptHl = part === 'factors' ? splitHighlight(prompt, highlightSnippet) : null;
  const summaryHl = part === 'factors' && !promptHl
    ? splitHighlight(requestSummary ?? '', highlightSnippet)
    : null;
  const highlightRef = useRef<HTMLElement | null>(null);

  // 左侧某节/因素的关联预览要“跟着走”：高亮段已被渲染但落在预览滚动视口外时，只滚预览盒子到它。
  useEffect(() => {
    if (!highlightSnippet) return;
    const mark = highlightRef.current;
    const scroller = mark?.closest('.pl-preview') as HTMLElement | null;
    if (!mark || !scroller) return;
    const mr = mark.getBoundingClientRect();
    const sr = scroller.getBoundingClientRect();
    const top = highlightScrollTop({
      markTop: mr.top - sr.top,
      markBottom: mr.bottom - sr.top,
      scrollTop: scroller.scrollTop,
      scrollHeight: scroller.scrollHeight,
      clientHeight: scroller.clientHeight,
    });
    if (top === null) return;
    if (typeof scroller.scrollTo === 'function') scroller.scrollTo({ top, behavior: 'smooth' });
    else scroller.scrollTop = top;
  }, [part, highlightSnippet, systemPrompt, prompt, requestSummary, offTemplateSections]);

  if (part === 'identity') {
    // 身份提示词 Tab：这里只有「身份提示词变化产生的实时预览」这一块
    // （Owner 2026-11-15：「把 身份提示词 及身份提示词变化产生的实时预览拆成一个 TAB」）。
    return (
      <aside className="pl-preview">
        <div className="pl-preview-head">
          <h2 className="text-ui">实时预览</h2>
        </div>
        <div className="pl-preview-block">
          <h3 className="text-body">最终注入文本（只读）</h3>
          {/* 这块只由左侧「分节配置」的开关组装；因素滑块改的是另一个 Tab 的「生成的提示词」。
              2026-11-15 补两句「哪份是真发的 / 为什么到记忆线索就没了」，见下面与 offTemplateSections。 */}
          <p className="pl-export-hint">
            这一段是<b>线上每次对话真正发出的 system message 的模板原文</b>（配置模板 → 应用后写
            <code> data/system_prompt.txt</code>，真实请求按同一份组装）。预览里的
            <code>{'{…}'}</code> 占位符<b>不代入</b>——真实请求时才填值；不在模板里的启用节见下。
          </p>
          <pre className="pl-sim-out">
            {systemPrompt ? (
              hl ? (
                <>
                  {hl[0]}
                  <mark ref={highlightRef} className="pl-hl" title="左侧当前聚焦的节在这段模板中的内容">
                    {hl[1]}
                  </mark>
                  {hl[2]}
                </>
              ) : (
                systemPrompt
              )
            ) : (
              '（还没读到注入模板 —— 左侧「分节配置」载入后，这里会随每个开关实时更新）'
            )}
          </pre>

          {/* 「模板到此为止」——Owner 2026-11-15 的原话是"为什么到 ## 记忆线索 {memory_context}
              就没有下文了？LifeTrace 语义检索 以下都没有了"。答案两半：
              ① 模板里只有 system_prompt 阶段的节，剩下的占位符本来就到这一行为止；
              ② LifeTrace / 工作记忆 / 工具定义 走的是别的通道，不在这一段文本里。
              列表按后端 emit_stage 现算，B 级不写死名字（新增运行期节自动出现）。 */}
          <div className="pl-off-template">
            <div className="pl-off-template-head">这段文本只是 system message 模板 —— 下面这些节不在其中</div>
            <ul>
              {(offTemplateSections ?? []).map((s) => {
                const oh = offHl?.key === s.key ? offHl.parts : null
                return (
                  <li key={s.key} className={s.enabled ? undefined : 'is-off'}>
                    <div className="pl-off-template-row">
                      <span className="pl-off-template-name">{s.label}</span>
                      <span className="pl-off-template-stage">{s.stageLabel || s.stage}</span>
                    </div>
                    {!s.enabled && <span className="pl-off-template-off">未启用（不发出）</span>}
                    {s.emitText && (
                      <p className="pl-off-template-desc">
                        {oh ? (
                          <>
                            {oh[0]}
                            <mark ref={highlightRef} className="pl-hl" title="左侧当前聚焦的节实际走的通道与发出内容">
                              {oh[1]}
                            </mark>
                            {oh[2]}
                          </>
                        ) : s.emitText}
                      </p>
                    )}
                  </li>
                )
              })}
              {(offTemplateSections ?? []).length === 0 && <li className="pl-off-template-none">（没有：所有节都在模板里）</li>}
            </ul>
            <p>
              它们按上面的阶段标签走各自通道：标「tools 参数」的走请求体的 <code>tools</code> 字段；
              标「独立 system 消息」的由对应链路单独发出；标「用户消息前置」的拼到 user 消息前面；
              标「运行期注入」的在本轮运行时追加或并入上下文。这些节不在这段模板里，是否真的注入、
              注入到哪里，以「LLM 通信监控」里的原始请求为准。
            </p>
          </div>
        </div>
      </aside>
    )
  }

  // 因素 Tab：滑块能改的东西（试跑提示词 / 试跑 / 读数 / Token / 导出）
  return (
    <aside className="pl-preview">
      <div className="pl-preview-head">
        <h2 className="text-ui">实时预览</h2>
      </div>

      <div className="pl-preview-block">
        <h3 className="text-body">试跑提示词（仅本次试跑 · 左侧因素实时生成）</h3>
        {/* 两份预览里"哪份是真发的"必须写死在这里：这一份**不是**线上对话的 system message，
            它只在点「跑一次看效果」时作为 user 消息发出去。 */}
        <p className="pl-export-hint">
          这一份是<b>试跑时</b>作为 user 消息发出去的文本；线上真实对话发的是你自己输入的那句话，
          <b>不会</b>用这一份。真发的 system message 在「身份提示词」Tab 里。
        </p>
        {requestSummary && (
          <p className="pl-export-hint">
            <b>本次请求参数：</b>
            <code>
              {summaryHl ? (
                <>
                  {summaryHl[0]}
                  <mark ref={highlightRef} className="pl-hl" title="左侧当前聚焦的模型参数在本次请求中的值">
                    {summaryHl[1]}
                  </mark>
                  {summaryHl[2]}
                </>
              ) : requestSummary}
            </code>
            （随试跑请求发送，不写进提示词文本）。
          </p>
        )}
        {/* 用 <pre> 而不是只读 Textarea：左侧悬停/聚焦某个因素时要在原文里插 <mark> 高亮
            （与身份提示词 Tab 同一形态）；文本仍可选中复制。 */}
        <pre className="pl-prompt-out">
          {prompt ? (
            promptHl ? (
              <>
                {promptHl[0]}
                <mark ref={highlightRef} className="pl-hl" title="左侧当前聚焦的因素在这份试跑提示词中的内容">
                  {promptHl[1]}
                </mark>
                {promptHl[2]}
              </>
            ) : prompt
          ) : (
            '（试跑提示词为空）'
          )}
        </pre>
      </div>

      {/* 唯一的"输出"入口：真跑一次。默认走云枢已配置的模型，不需要填任何 Key。 */}
      <div className="pl-preview-block">
        <h3 className="text-body">试跑一次（真实模型）</h3>
        <p className="pl-export-hint">
          用当前这套提示词真跑一次，看模型实际怎么答。默认走云枢 <code>.env</code> 里已配置的模型
          —— 不用填 Key，每点一次消耗一次 token；改过滑块/参数后旧的回答会清空，需要重新点。
        </p>
        <div className="pl-preview-actions">
          <Button type="button" variant="primary" size="sm" onClick={onRunLlm} disabled={llmLoading}>
            {llmLoading ? <Loader2 size={13} className="spin" /> : <Wrench size={13} />}
            {llmLoading ? '请求中…' : '跑一次看效果'}
          </Button>
        </div>
        {llmError && <p className="pl-error">{llmError}</p>}
        <pre className="pl-sim-out">
          {llmOutput ?? '还没跑过。点上面的按钮，用当前提示词请求一次模型。'}
        </pre>

        {/* 高级：只有想绕开云枢默认模型、自己直连 OpenAI 兼容地址时才需要展开 */}
        <details className="pl-llm-config">
          <summary>
            <Settings2 size={12} /> 高级：改用自己填的接口（默认不用管）
          </summary>
          <label className="pl-field">
            <span>用云枢默认 LLM</span>
            <Checkbox checked={llm.useBackend} onChange={(e) => setLlm({ useBackend: e.target.checked })} />
          </label>
          <p className="pl-export-hint">
            勾选（默认）＝由后端用 <code>.env</code> 里已配置的模型生成，无需 Endpoint / API Key。
            取消勾选才直连你自己填的 OpenAI 兼容地址（直连受浏览器 CORS 限制，容易只拿到
            <code>HTTP 4xx</code>）。
          </p>
          <label className="pl-field">
            <span>Endpoint</span>
            <Input value={llm.endpoint} disabled={llm.useBackend} onChange={(e) => setLlm({ endpoint: e.target.value })} placeholder="https://api.openai.com/v1/chat/completions" size="sm" />
          </label>
          <label className="pl-field">
            <span>API Key</span>
            <Input type="password" value={llm.apiKey} disabled={llm.useBackend} onChange={(e) => setLlm({ apiKey: e.target.value })} placeholder="sk-…（仅本地存储）" size="sm" />
          </label>
          {!llm.useBackend && (
            <label className="pl-field">
              <span>模型（仅自定义接口）</span>
              <Input value={llm.model} onChange={(e) => setLlm({ model: e.target.value })} size="sm" />
            </label>
          )}
        </details>
      </div>

      <div className="pl-preview-block">
        <h3 className="text-body">本次试跑读数（非质量评分）</h3>
        {trialMeta ? (
          <>
            <div className="pl-token-table" role="group" aria-label="最近一次试跑的真实读数">
              <div className="pl-token-row">
                <span>返回模型</span>
                <span>{trialMeta.model}{trialMeta.provider ? ` · ${trialMeta.provider}` : ''}</span>
              </div>
              <div className="pl-token-row">
                <span>客户端端到端耗时</span>
                <span>{trialMeta.elapsedMs.toLocaleString()} ms</span>
              </div>
              <div className="pl-token-row">
                <span>输出字符</span>
                <span>{trialMeta.outputChars.toLocaleString()}</span>
              </div>
              <div className="pl-token-row">
                <span>输出 token（估算）</span>
                <span>~{trialMeta.outputTokensEstimate.toLocaleString()} tok</span>
              </div>
            </div>
            <p className="pl-export-hint">
              这是本次请求的真实交付读数（返回模型 / 客户端耗时 / 输出规模）。
              本页不自动给回答质量打分：相关性、创造性、事实准确性需要独立评分标准，不能由滑块自填。
            </p>
          </>
        ) : (
          <p className="pl-export-hint">
            跑一次后显示：实际返回模型、客户端端到端耗时、输出字符数与输出 token 估算。
            本页不提供“相关性 / 创造性 / 准确性”的自动质量评分。
          </p>
        )}
      </div>

      <div className="pl-preview-block">
        <h3 className="text-body">Token 估算（启发式 · 非实测）</h3>
        <p className="pl-export-hint">
          按字符估算「身份提示词模板原文 + 试跑提示词」两段文本：CJK 约 0.7 tok/字，其余约 4 字符/tok。
          未计 tools、运行时注入、推理 token，也不是 provider 的 usage；不能拿它判断费用或缓存命中。
        </p>
        <div className="pl-token-table">
          <div className="pl-token-row">
            <span>身份提示词模板（原文）</span>
            <span>~{token.systemTotal} tok</span>
          </div>
          <div className="pl-token-row">
            <span>试跑提示词</span>
            <span>~{token.userTokens} tok</span>
          </div>
          <div className="pl-token-row total">
            <span>总计</span>
            <span>~{token.total} tok</span>
          </div>
        </div>
        <div className="pl-token-bar">
          <div
            className="pl-token-bar-fill"
            style={{ width: `${Math.max(2, token.usedPct)}%`, background: token.usedPct > 80 ? '#f87171' : '#22d3ee' }}
          />
        </div>
        <div className="pl-token-meta">
          <span>
            占用上下文 {token.usedPct}% / 窗口 {token.windowSize.toLocaleString()}
          </span>
          <label className="pl-token-window-label">
            窗口
            <Input type="number" value={llm.contextWindow} min={1024} step={1024} onChange={(e) => setLlm({ contextWindow: Math.max(1024, Number(e.target.value) || 32768) })} size="sm" />
          </label>
        </div>
      </div>

      <div className="pl-export">
        <h3 className="text-body">数据导出</h3>
        <p className="pl-export-hint">导出当前因素、试跑提示词与身份提示词模板，便于留档与比对。当前没有导入功能；CSV 供表格查看。</p>
        <div className="pl-export-actions">
          <Button type="button" variant="default" size="sm" onClick={() => onExport('json')}>
            <Download size={13} /> 导出 JSON
          </Button>
          <Button type="button" variant="default" size="sm" onClick={() => onExport('csv')}>
            <Download size={13} /> 导出 CSV
          </Button>
        </div>
      </div>
    </aside>
  );
}
