/**
 * PromptLab —— 提示词影响因素管理面板（主页编排）
 * ------------------------------------------------
 * 布局：顶栏（标题 + 模块 Tab 条）+ 【影响因素 Tab：分类筛选 → 因素列 + 生成的提示词/试跑】
 *      / 身份提示词 Tab（分节配置 + 最终注入文本）/ LLM 通信监控 Tab（全宽）
 * 功能：3 类因素调节（提示词内容 / 模型参数 / 人格风格）、实时预览（真实模型试跑 + 读数/Token/导出）、
 *       分类筛选、自定义因素添加/删除、JSON/CSV 导出。
 *
 * 【2026-11-15 拆 Tab】Owner：「把 身份提示词 及身份提示词变化产生的实时预览拆成一个 TAB」
 * ⇒ 影响因素（滑块 + 生成的提示词/试跑）与 身份提示词（分节配置 + 最终注入文本）互不干扰，
 * 各自一屏，各自可拖列宽。
 *
 * 【2026-11-15 两层收口】原先「系统提示词」是独立 Tab，与实验室左栏「身份提示词」、
 * 右栏「最终注入文本」三层同名、各在一处，看着像三份重复的东西。先改成三层同屏
 * （基础模板折叠块），Owner 又定：「基础模板可以不要，分节配置的开关本身就是在组装基础
 * 模板，只要每一个开关修改都可以在实时预览中看到就可以了」⇒ **基础模板编辑器整个删掉**
 * （SystemPromptPanel 与 /api/system-prompt 的三个端点常量一并删），
 * 页面只剩「分节配置 → 最终注入文本」两层（现各自在身份提示词 Tab 里）。存量用户存过 'system-prompt' Tab 的，
 * readSavedTab() 会把它归一到 'factors'（否则刷新后落在一个不存在的 Tab 上）。
 *
 * 【2026-12-17 全面重构】只保留会影响本页试跑的因素；人格 6 维只进试跑提示词
 * （不再是 persona 节/线上人格）。旧 /api/personality 存档仍同步，但没有任何线上消费者。
 *
 * 【深度合并（身份提示词 + LLM 通信并入）】
 *   - 「系统提示词」区不再本地沙箱：由 useIdentityPrompt 直接编辑后端
 *     「身份提示词」线上配置（启停/自定义内容/保存/重置），预览与
 *     「请求真实输出」注入的 system message 由后端模板引擎生成。
 *   - 原页面**最底部**的「LLM 通信监控」已提到**主内容区**，与「提示词影响因素
 *     实验室」并列为一个 Tab（req：从最后位置移至主内容区，TAB 形式并列展示）。
 *   - 顶栏不再提供「返回工作台」按钮（工作台内导航由左侧导航树负责）。
 *
 * 子组件拆分见 prompt-lab/ 目录：FactorControl / FactorCard /
 * CustomFactorForm / PreviewPanel / IdentityPromptPanel / LlmMonitorPanel。
 */
import { useEffect, useMemo, useState } from 'react';
import type { CSSProperties } from 'react';
import { FileText, FlaskConical, Plus, Radio, RotateCcw, TriangleAlert } from 'lucide-react';
import { SectionTitle, Button, Tabs } from '@/components/ui';
import { PageTabsHeader } from '../hub/components/ui';
import { usePromptLabStore } from '../../stores/usePromptLabStore';
import { downloadFile } from '../../utils/system';
import {
  CATEGORIES,
  allFactors,
  buildPrompt,
  estimateTokens,
  exportCsv,
  exportJson,
  factorHighlightText,
  factorsOfCategory,
  numOf,
  requestSummaryOf,
  requestLlmPreview,
  requestBackendLlmPreview,
  usageReport,
} from '../../lib/promptFactors';
import type { FactorCategory, FactorValue } from '../../lib/promptFactorTypes';
import FactorCard from './FactorCard';
import CustomFactorForm from './CustomFactorForm';
import PreviewPanel, { type TrialMeta } from './PreviewPanel';
import IdentityPromptPanel, { toIdentityPromptPanelProps } from './IdentityPromptPanel';
import { readPromptLabDeepLink } from './deepLink';
import LlmMonitorPanel from './LlmMonitorPanel';
// 2026-10-18：系统提示词模板（3 条 /api/system-prompt*）并入本页 Tab ——
// 它与"影响因素/人格"同属"模型侧配置"，此前只有后端与手改文件。
// 【2026-11-15 人格不再有两份】原「人格」Tab（pages/hub/personality.tsx）已删除，
// 6 维滑块 + 预设 + 重置全部住在影响因素页的「人格」分类里（单一入口）。
import { useIdentityPrompt, useRolePromptSets } from './identityPrompt';
// 人格 6 维 ↔ /api/personality 的同步（首屏 GET 覆盖 + 防抖 400ms POST）
import { usePersonalityFactors } from './personalityFactors';
// 三列宽度可拖拽 + 自动保存（Owner 2026-11-15：「由我来定列宽吧」）
import { useColumnLayout } from './columnLayout';
import '../PromptLab.css';

type Filter = 'all' | FactorCategory;

/**
 * 主内容区模块 Tab（并列展示）：影响因素实验室 / LLM 通信监控。
 *
 * 【2026-11-15 人格 Tab 删除】Owner：「人格不要两份，合成到轻量版就可以，TAB 的可以删掉。」
 * 人格 6 维 + 预设 + 重置现在只在「影响因素 → 人格」分类里（pages/hub/personality.tsx 已删）。
 */
type LabTab = 'factors' | 'identity' | 'llm-monitor';

const LAB_TABS: { id: LabTab; label: string; icon: typeof FlaskConical; hint: string }[] = [
  { id: 'factors', label: '提示词实验室', icon: FlaskConical, hint: '只影响本页试跑：调提示词内容、模型参数与人格风格 → 看生成的 user 消息、真实试跑读数、Token 估算、导出' },
  // 【2026-11-15 Owner】「把 身份提示词 及身份提示词变化产生的 实时预览拆成一个 TAB」
  { id: 'identity', label: '身份提示词', icon: FileText, hint: '分节配置（开关决定该节是否发出）→ 右侧实时预览；悬停或聚焦左侧节会自动高亮并滚动到对应段落' },
  { id: 'llm-monitor', label: 'LLM 通信监控', icon: Radio, hint: '每次 LLM 调用的完整收发内容（折叠展开）+ Token 统计' },
];

/** 记住上次所在 Tab（会话级偏好，刷新不跳回） */
const TAB_STORAGE_KEY = 'yunshu.prompt-lab.tab';

const readSavedTab = (): LabTab => {
  try {
    const v = localStorage.getItem(TAB_STORAGE_KEY);
    // 存量值归一（2026-11-15 三层合并）：'system-prompt' 这个 Tab 已经不存在了，
    // 老用户浏览器里还存着它 —— 不归一就会刷新后落在一个没有对应分支的 Tab 上（空白页）。
    if (v === 'system-prompt') return 'factors';
    // 同理：'personality' Tab 已于 2026-11-15 删除（人格并进影响因素），存量值也要归一
    if (v === 'personality') return 'factors';
    return LAB_TABS.some((t) => t.id === v) ? (v as LabTab) : 'factors';
  } catch {
    return 'factors';
  }
};

const dateTag = () => new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);

export default function PromptLab() {
  const values = usePromptLabStore((s) => s.values);
  const customFactors = usePromptLabStore((s) => s.customFactors);
  const llm = usePromptLabStore((s) => s.llm);
  const setValue = usePromptLabStore((s) => s.setValue);
  const removeCustomFactor = usePromptLabStore((s) => s.removeCustomFactor);
  const resetValues = usePromptLabStore((s) => s.resetValues);

  // 深度合并：线上「身份提示词」配置（后端模板 = 注入 system message 的唯一来源）
  const identity = useIdentityPrompt();
  // 分身角色方案（按角色类型多套身份提示词；取不到就不渲染那块，不影响本页）
  const roleSets = useRolePromptSets();
  /**
   * 「不在 system message 模板里」的节（emit_stage ≠ system_prompt）：tools 参数 /
   * 独立 system 消息 / 用户消息前置 / 运行期注入。2026-11-15 Owner 问「为什么到
   * ## 记忆线索 {memory_context} 就没有下文了」——预览只到模板最后一行，这些节按别的
   * 通道走，界面上要把它们列出来（见 PreviewPanel）。
   * 2026-12-21：启用/未启用都列出（未启用标「不发出」）；`emitText` 取后端 emit_text
   * 说明，未启用时回退 emitHint/description，供左侧卡片悬停/聚焦时在右侧高亮对应说明。
   */
  const offTemplateSections = useMemo(
    () =>
      identity.rows
        .filter((r) => r.emitStage && r.emitStage !== 'system_prompt')
        .map((r) => ({
          key: r.key,
          label: r.label,
          stageLabel: r.emitStageLabel,
          stage: r.emitStage,
          enabled: r.enabled,
          emitText: r.emitText || r.emitHint || r.description,
        })),
    [identity.rows],
  );
  // 人格 6 维：首屏 GET 覆盖默认值，拖动后防抖 400ms 写回 /api/personality
  const setValues = usePromptLabStore((s) => s.setValues);
  const personality = usePersonalityFactors(values, setValues);

  /** 三列宽度：拖拽条改，松手写 localStorage（Owner：「由我来定列宽吧」） */
  const columns = useColumnLayout();

  // 【2026-12-02】深链：「本轮装配 → 查看完整请求」带 tab=llm-monitor&session=<id> 进来，
  // 直接落到 LLM 通信监控并按该会话定位（而不是让用户从全部会话的记录里自己找）。
  const deepLink = useMemo(
    () => readPromptLabDeepLink(typeof window !== 'undefined' ? window.location.hash : '', LAB_TABS.map((t) => t.id)),
    [],
  )
  const [tab, setTab] = useState<LabTab>(() => (deepLink.tab as LabTab) || readSavedTab())
  const [focusSession, setFocusSession] = useState<string>(deepLink.session);
  const [filter, setFilter] = useState<Filter>('all');
  const [showForm, setShowForm] = useState(false);
  // 身份提示词面板聚焦项：悬停某面板项 → 右侧提示词区域高亮该节的发出内容
  const [focusRowKey, setFocusRowKey] = useState<string | null>(null);
  // 因素卡片聚焦项：悬停/聚焦某因素 → 右侧预览高亮它对应的内容
  const [focusFactorId, setFocusFactorId] = useState<string | null>(null);
  const [llmOutput, setLlmOutput] = useState<string | null>(null);
  const [llmError, setLlmError] = useState<string | null>(null);
  const [llmLoading, setLlmLoading] = useState(false);
  const [trialMeta, setTrialMeta] = useState<TrialMeta | null>(null);

  useEffect(() => {
    try {
      localStorage.setItem(TAB_STORAGE_KEY, tab);
    } catch {
      /* localStorage 不可用时仅内存态 */
    }
  }, [tab]);

  // 页面已打开时再点深链（只变 hash、组件不重挂）也要跟着切 Tab / 换定位会话
  useEffect(() => {
    const onHashChange = () => {
      const link = readPromptLabDeepLink(window.location.hash, LAB_TABS.map((t) => t.id))
      if (link.tab) setTab(link.tab as LabTab)
      setFocusSession(link.session)
    }
    window.addEventListener('hashchange', onHashChange)
    return () => window.removeEventListener('hashchange', onHashChange)
  }, []);

  const defs = useMemo(() => allFactors(customFactors), [customFactors]);

  // 自定义因素必须一起传：旧版只把 values 给 buildPrompt ⇒ 自定义因素从未进过提示词。
  const prompt = useMemo(() => buildPrompt(values, customFactors), [values, customFactors]);
  const systemPrompt = identity.template;
  const token = useMemo(
    () => usageReport(systemPrompt, prompt, llm.contextWindow),
    [systemPrompt, prompt, llm.contextWindow],
  );

  const shownCategories = useMemo(
    () => (filter === 'all' ? CATEGORIES : CATEGORIES.filter((c) => c.id === filter)),
    [filter],
  );

  /**
   * 人格 6 维的后端同步状态（一行小字，如实说现在是"后端值"还是"还没读到"）。
   * 【2026-11-15 删除人格 Tab 后】预设/重置也在这里，故状态里要能看出"正在应用预设"。
   */
  const personalityStatus = personality.loading
    ? '正在读取旧人格存档…'
    : personality.error
      ? personality.error
      : personality.applying
        ? '正在应用人格预设…'
        : personality.saving
          ? '正在写入旧人格存档 /api/personality…'
          : personality.syncedAt !== null
            ? `已写入旧人格存档 /api/personality（档位 ${personality.profile || 'custom'}）；该存档当前无线上消费者`
            : `已载入旧人格存档（档位 ${personality.profile || '未知'}）· 拖动会写回存档；这些值只进入试跑提示词`;

  // 修改模型/接口设置后，上一条回答也不再对应当前请求，清掉旧结果与读数。
  useEffect(() => {
    setLlmOutput(null);
    setTrialMeta(null);
  }, [llm.useBackend, llm.endpoint, llm.apiKey, llm.model]);

  const runLlm = async () => {
    if (!llm.useBackend && !llm.endpoint.trim()) {
      setLlmError('先勾选「用云枢默认 LLM」（推荐），或在「高级：改用自己填的接口」里填 Endpoint。');
      return;
    }
    if (!llm.useBackend && !llm.model.trim()) {
      setLlmError('自定义接口需要填写模型名。');
      return;
    }
    setLlmLoading(true);
    setLlmError(null);
    setTrialMeta(null);
    const startedAt = Date.now();
    const temperature = numOf(values, 'temperature');
    const topP = numOf(values, 'top_p');
    const maxTokens = numOf(values, 'max_tokens');
    // 【2026-10-14 修 404】默认走后端代理（用 .env 已配置的 LLM），
    // 只有用户显式取消勾选时才直连自带的 OpenAI 兼容地址。
    const res = llm.useBackend
      ? await requestBackendLlmPreview({
          systemPrompt,
          prompt,
          maxTokens,
          temperature,
          topP,
        })
      : await requestLlmPreview({
          endpoint: llm.endpoint.trim(),
          apiKey: llm.apiKey,
          model: llm.model,
          systemPrompt,
          prompt,
          temperature,
          topP,
          maxTokens,
        });
    const elapsedMs = Math.max(0, Date.now() - startedAt);
    setLlmLoading(false);
    if (res.ok === true) {
      setLlmOutput(res.text);
      setLlmError(null);
      setTrialMeta({
        elapsedMs,
        model: res.model || (llm.useBackend ? '后端未回报' : llm.model),
        provider: res.provider || (llm.useBackend ? '' : '自定义 OpenAI 兼容接口'),
        outputChars: res.text.length,
        outputTokensEstimate: estimateTokens(res.text),
      });
    } else {
      setLlmError(res.error);
      setTrialMeta(null);
    }
  };

  const onValueChange = (id: string, v: FactorValue) => {
    setValue(id, v);
    setLlmOutput(null); // 参数变化后旧的模型回答失效（避免拿旧答案对照新参数）
    setTrialMeta(null);
  };

  const exportWith = (kind: 'json' | 'csv') => {
    const tag = dateTag();
    if (kind === 'json')
      downloadFile(`prompt-factors-${tag}.json`, exportJson(values, customFactors, systemPrompt, llm.contextWindow), 'application/json');
    else downloadFile(`prompt-factors-${tag}.csv`, exportCsv(values, customFactors), 'text/csv;charset=utf-8');
  };

  const activeTab = LAB_TABS.find((t) => t.id === tab) ?? LAB_TABS[0];
  const ActiveTabIcon = activeTab.icon;
  // 身份提示词左侧当前聚焦行：模板节取发出原文；非模板节取后端给出的通道路由说明
  // （未启用时 emitText 为空，用 emitHint/description 回退，右侧清单同样能高亮）。
  const focusedIdentityRow = focusRowKey ? identity.rows.find((r) => r.key === focusRowKey) ?? null : null;
  const identityHighlightSnippet = focusedIdentityRow
    ? (focusedIdentityRow.emitStage !== 'system_prompt'
        ? (focusedIdentityRow.emitText || focusedIdentityRow.emitHint || focusedIdentityRow.description)
        : focusedIdentityRow.emitText)
    : null;

  return (
    <div className="pl-root">
      {/* 页头（2026-11-21 统一）：与其它叶子页同一个原语 PageTabsHeader —— 标题恒在页签上面。
          旧版是自有 .pl-topbar（真机 h1 @ (248,66)、页签条 y=121 h=40、首项 12px），
          与统一页头（h1 @ (228,70)、页签条 y=106 h=32）差在 logo 徽章与外层 padding；
          本页保留「吸顶 + 毛玻璃」外观（.pl-page-header），因为本页是整页滚动、页头要跟着吸顶。 */}
      <PageTabsHeader
        className="pl-page-header"
        icon={<ActiveTabIcon size={14} className="text-muted-foreground" aria-hidden />}
        title="提示词"
        hint={activeTab.hint}
        actions={
          tab === 'factors' ? (
            <>
              <Button type="button" variant="default" size="xs" onClick={() => setShowForm(true)}>
                <Plus size={12} />
                添加因素
              </Button>
              <Button type="button" variant="default" size="xs" onClick={resetValues} hint="所有因素恢复默认值">
                <RotateCcw size={12} />
                重置
              </Button>
            </>
          ) : null
        }
        tabs={
          <Tabs
            variant="folder"
            className="-mb-px"
            aria-label="提示词实验室模块"
            value={tab}
            onChange={(v) => setTab(v as typeof tab)}
            items={LAB_TABS.map((t) => {
              const Icon = t.icon;
              return { value: t.id, label: <><Icon size={13} />{t.label}</>, title: t.hint };
            })}
          />
        }
      />
      {tab === 'factors' ? (
        <>
          {/* 分类筛选 */}
          <nav className="pl-filter" aria-label="因素分类筛选">
            {(['all', ...CATEGORIES.map((c) => c.id)] as Filter[]).map((f) => (
              <Button variant="plain" size="bare"
                key={f}
                type="button"
                className={`pl-filter-chip ${filter === f ? 'active' : ''}`}
                onClick={() => setFilter(f)}
                hint={'只显示「' + (f === 'all' ? '全部' : CATEGORIES.find((c) => c.id === f)?.short) + '」类因素；只改筛选'}
              >
                {f === 'all' ? '全部' : CATEGORIES.find((c) => c.id === f)?.short}
              </Button>
            ))}
          </nav>

          <div className="pl-warn-strip pl-warn-strip-narrow mx-4" role="note" aria-label="作用范围">
            <TriangleAlert size={13} aria-hidden />
            <span>
              <strong>作用范围：只影响本页「跑一次看效果」。</strong>
              试跑是一次独立请求：不带线上会话历史、工具或工作记忆，也不改线上对话的身份提示词、模型、推理等级或工具。
              线上系统提示词请在「身份提示词」Tab 维护。
            </span>
          </div>

          {/* 三列宽度由 Owner 拖定（两条拖拽条，松手即写 localStorage）：
              宽度用 CSS 变量下发给 .pl-factors / .pl-identity-col，正文列仍是 flex:1 吃剩余，
              因此窄屏（≤1300 纵向堆叠）的媒体查询可以直接把它们复位成满宽。 */}
          <div
            className={`pl-body ${columns.dragging ? 'pl-body-dragging' : ''}`}
            ref={columns.bodyRef}
            style={
              {
                '--pl-col-factors': `${columns.cols.factors}px`,
                '--pl-col-identity': `${columns.cols.identity}px`,
              } as CSSProperties
            }
          >
            {/* 第 1 列：因素（分类筛选在上方）。
                2026-11-15 Owner：「上面那个『全部』（不是按钮）字样也删了」—— 那一行是列标题，
                分类标题本来就自明（还有筛选条），它只是多占一行。 */}
            <main className="pl-factors">
              {shownCategories.map((cat) => (
                <section key={cat.id} className="pl-category">
                  <SectionTitle
                    level={2}
                    actions={
                      <span className="pl-category-count">
                        {factorsOfCategory(defs, cat.id).length} 项
                      </span>
                    }
                  >
                    {cat.label}
                  </SectionTitle>
                  <p className="pl-category-desc">{cat.desc}</p>
                  {/* 人格 6 维现在只进试跑提示词；仍保留对旧 /api/personality 存档的同步（兼容既有设置）。 */}
                  {cat.id === 'personality' && (
                    <>
                      {/* 预设人格 + 重置：原本在「人格」Tab 的 PageHeader 与预设卡里，
                          Tab 删除后搬到这里。现在它们同样只用于试跑风格。 */}
                      {Object.keys(personality.profiles).length > 0 && (
                        <div className="pl-preset-row" role="group" aria-label="人格预设">
                          {Object.entries(personality.profiles).map(([key, preset]) => (
                            <Button
                              key={key}
                              type="button"
                              variant="plain"
                              size="bare"
                              className={`pl-preset-chip ${personality.profile === key ? 'active' : ''}`}
                              onClick={() => personality.applyProfile(key)}
                              disabled={personality.applying}
                              title={preset.description || preset.name}
                              aria-pressed={personality.profile === key}
                            >
                              {preset.name}
                            </Button>
                          ))}
                          <Button
                            type="button"
                            variant="plain"
                            size="bare"
                            className="pl-preset-chip"
                            onClick={personality.reset}
                            disabled={personality.applying}
                            title="回到默认档（温和助人型）"
                          >
                            重置
                          </Button>
                        </div>
                      )}
                      <p className="pl-personality-status">{personalityStatus}</p>
                    </>
                  )}
                  <div className="pl-card-grid">
                    {factorsOfCategory(defs, cat.id).map((def) => (
                      <FactorCard
                        key={def.id}
                        def={def}
                        value={values[def.id] ?? def.defaultValue}
                        onChange={(v) => onValueChange(def.id, v)}
                        onRemove={removeCustomFactor}
                        focused={focusFactorId === def.id}
                        onFocusChange={(focused) => setFocusFactorId(focused ? def.id : null)}
                      />
                    ))}
                  </div>
                </section>
              ))}
            </main>

            {/* 拖拽条：因素列 ↔ 预览（拖动只改因素列宽；双击复位） */}
            <div
              className="pl-col-split"
              role="separator"
              aria-orientation="vertical"
              aria-label="拖动调整因素列宽"
              title="拖动调整列宽（双击恢复默认）"
              onMouseDown={columns.startDrag('factors')}
              onDoubleClick={columns.reset}
            />

            {/* 右侧：因素滑块的产物（生成的提示词 / 试跑 / 评估 / Token / 导出）。
                「身份提示词组装出来的最终注入文本」已按 Owner 要求挪到独立 Tab。 */}
            <PreviewPanel
              part="factors"
              systemPrompt={systemPrompt}
              prompt={prompt}
              requestSummary={requestSummaryOf(values)}
              highlightSnippet={focusFactorId ? factorHighlightText(focusFactorId, values, customFactors) : null}
              trialMeta={trialMeta}
              token={token}
              llmOutput={llmOutput}
              llmError={llmError}
              llmLoading={llmLoading}
              onRunLlm={() => void runLlm()}
              onExport={exportWith}
            />
          </div>
        </>
      ) : tab === 'identity' ? (
        /* 【2026-11-15 Owner】「把 身份提示词 及身份提示词变化产生的 实时预览拆成一个 TAB」——
           这个 Tab = 分节配置（开关）+ 它组装出来的最终注入文本（实时）。 */
        <div
          className={`pl-body ${columns.dragging ? 'pl-body-dragging' : ''}`}
          ref={columns.bodyRef}
          style={
            {
              '--pl-col-factors': `${columns.cols.factors}px`,
              '--pl-col-identity': `${columns.cols.identity}px`,
            } as CSSProperties
          }
        >
          <section className="pl-identity-col" aria-label="身份提示词（分节配置）">
            <h2 className="pl-col-title text-ui">分节配置（哪些节启用）</h2>
            <IdentityPromptPanel
              {...toIdentityPromptPanelProps(identity)}
              roleSets={roleSets.groups}
              focusedKey={focusRowKey}
              onFocusRow={setFocusRowKey}
            />
          </section>

          <div
            className="pl-col-split"
            role="separator"
            aria-orientation="vertical"
            aria-label="拖动调整身份提示词列宽"
            title="拖动调整列宽（双击恢复默认）"
            onMouseDown={columns.startDrag('identity')}
            onDoubleClick={columns.reset}
          />

          <PreviewPanel
            part="identity"
            offTemplateSections={offTemplateSections}
            systemPrompt={systemPrompt}
            highlightSnippet={identityHighlightSnippet}
            prompt={prompt}
            token={token}
            llmOutput={llmOutput}
            llmError={llmError}
            llmLoading={llmLoading}
            onRunLlm={() => void runLlm()}
            onExport={exportWith}
          />
        </div>
      ) : (
        /* LLM 通信监控：主内容区整屏（原页面底部并入 → 提为主 Tab） */
        <div className="pl-tab-body">
          <LlmMonitorPanel focusSession={focusSession} />
        </div>
      )}

      {showForm && <CustomFactorForm onClose={() => setShowForm(false)} />}
    </div>
  );
}
