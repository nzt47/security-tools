/**
 * SessionLlmMenus —— 会话任务输入区的「模型选择」+「推理等级」两个按钮（2026-12-15）
 * ------------------------------------------------------------------
 * 对齐 DSH composer 的模型位：
 *   · 模型选择：按提供方列出已配置的 LLM 实例，选哪个就由哪个实例承接本会话；
 *     「跟随默认」= 用实例管理里设为默认的实例（/api/llm/instances/{id}/default）。
 *   · 推理等级：默认 / 低 / 高 / 最大 / 关闭 —— 对应 DeepSeek Chat Completions 的
 *     reasoning_effort=low/high/max 或 extra_body.thinking.type=disabled。
 * 选择落会话 meta（PUT /api/sessions/<id>/llm），下一次请求生效；
 * 界面只展示后端回的生效值与可选项，不自己造默认值。
 */
import { useCallback, useEffect, useState } from 'react'
import { Brain, Check, ChevronDown, Cpu, Loader2 } from 'lucide-react'
import { Button, MenuPanel, Notice, RowButton, useMenu } from '@/components/ui'
import { sessionApi, type SessionLlmState, type LlmInstanceOption } from '../../../lib/sessionApi'

export interface SessionLlmMenusProps {
  /** 当前会话 id；空 = 未选会话，两个按钮都不可用 */
  sessionId?: string | null
}

const FALLBACK_EFFORTS: { id: string | null; name: string; hint?: string }[] = [
  { id: null, name: '默认', hint: '跟随模型默认（当前 DeepSeek 默认 high）' },
  { id: 'low', name: '低', hint: '常规/延迟敏感任务' },
  { id: 'high', name: '高', hint: '大多数任务的默认平衡档' },
  { id: 'max', name: '最大', hint: '最难、质量优先的任务' },
  { id: 'off', name: '关闭', hint: '关闭思考模式（更省 token，适合简单任务）' },
]

function modelLabel(data: SessionLlmState | null): string {
  const eff = data?.effective
  if (!data) return '模型'
  if (eff?.instance_name || eff?.model) return eff.instance_name || eff.model || ''
  if (eff?.source === 'none') return '未配置模型'
  return '模型'
}

function modelSubtitle(inst: LlmInstanceOption): string {
  const parts = [inst.provider, inst.model].filter(Boolean)
  return parts.join(' · ')
}

export function SessionLlmMenus({ sessionId }: SessionLlmMenusProps) {
  const [data, setData] = useState<SessionLlmState | null>(null)
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState<'' | 'model' | 'effort'>('')
  const [error, setError] = useState('')
  const modelMenu = useMenu<HTMLButtonElement>()
  const effortMenu = useMenu<HTMLButtonElement>()

  const load = useCallback(async () => {
    if (!sessionId) {
      setData(null)
      setError('')
      return
    }
    setLoading(true)
    try {
      const res = await sessionApi.getLlm(sessionId)
      setData(res)
      setError('')
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setLoading(false)
    }
  }, [sessionId])

  useEffect(() => {
    void load()
    // 切换会话时收起菜单，避免把上一个会话的选项留在屏幕上
    modelMenu.close()
    effortMenu.close()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [load])

  const chooseInstance = async (id: string | null) => {
    if (!sessionId || saving) return
    setSaving('model')
    setError('')
    try {
      const res = await sessionApi.setLlm(sessionId, { instance_id: id })
      setData(res)
      modelMenu.close()
    } catch (e) {
      // 失败时菜单保持打开，错误就地显示（与 DSH 一致：不静默回滚）
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setSaving('')
    }
  }

  const chooseEffort = async (id: string | null) => {
    if (!sessionId || saving) return
    setSaving('effort')
    setError('')
    try {
      const res = await sessionApi.setLlm(sessionId, { reasoning_effort: id })
      setData(res)
      effortMenu.close()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setSaving('')
    }
  }

  const currentInstance = data?.instance_id ?? null
  const currentEffort = data?.reasoning_effort ?? null
  const effortOptions = data?.effort_options?.length ? data.effort_options : FALLBACK_EFFORTS
  const effortLabel = effortOptions.find((o) => o.id === currentEffort)?.name ?? '默认'
  const instances = data?.instances ?? []
  const activeInstances = instances.filter((i) => i.enabled !== false)
  const disabledInstances = instances.filter((i) => i.enabled === false)
  const defaultInst = instances.find((i) => i.id === data?.default_instance_id)
    || instances.find((i) => i.is_default)
  const defaultLabel = defaultInst?.name || data?.effective?.instance_name || data?.effective?.model || '部署默认'
  const noSession = !sessionId

  // 提供方按**小写去重**分组（实例里 "DeepSeek" 与 "deepseek" 是同一家，
  // 原先大小写敏感会出现两个同名分组），分组标题用首次出现的写法。
  const groupMap = new Map<string, { provider: string; rows: LlmInstanceOption[] }>()
  for (const inst of activeInstances) {
    const provider = (inst.provider || '').trim() || '默认提供方'
    const key = provider.toLowerCase()
    const g = groupMap.get(key)
    if (g) g.rows.push(inst)
    else groupMap.set(key, { provider, rows: [inst] })
  }
  const groups = Array.from(groupMap.values())

  return (
    <>
      <div className="relative">
        <Button
          ref={modelMenu.anchorRef}
          type="button"
          size="toolbar"
          variant="default"
          active={modelMenu.open}
          onClick={() => { if (!modelMenu.open) void load(); modelMenu.toggle() }}
          aria-expanded={modelMenu.open}
          aria-haspopup="menu"
          aria-label={`模型：${modelLabel(data)}`}
          hint={noSession
            ? '先选择或新建会话，再选择模型'
            : `本会话使用的模型：${modelLabel(data)}（从下一条消息生效）`}
          disabled={noSession}
          data-testid="session-model-menu"
        >
          {loading ? <Loader2 size={12} className="animate-spin" /> : <Cpu size={12} />}
          <span className="max-w-[140px] truncate">{modelLabel(data)}</span>
          <ChevronDown size={12} className={`transition-transform ${modelMenu.open ? 'rotate-180' : ''}`} />
        </Button>
        {modelMenu.open && (
          <MenuPanel anchorRef={modelMenu.anchorRef} onClose={modelMenu.close} width={320} label="模型选择">
            <div className="mb-1.5 flex items-center justify-between px-1">
              <span className="text-micro uppercase tracking-wider text-slate-500">模型选择</span>
              <span className="text-micro text-slate-600">本会话 · 下一条消息生效</span>
            </div>
            {data?.warning && (
              <Notice tone="warning" size="sm" className="mb-1.5">{data.warning}</Notice>
            )}
            {error && (
              <Notice tone="danger" size="sm" className="mb-1.5">{error}</Notice>
            )}
            <RowButton
              role="menuitemradio"
              aria-checked={currentInstance === null}
              selected={currentInstance === null}
              disabled={saving !== ''}
              onClick={() => void chooseInstance(null)}
              leading={currentInstance === null ? <Check size={12} className="text-emerald-400" /> : <span className="w-3" />}
              className="mb-1 rounded-lg border border-slate-800 px-2 py-1.5"
            >
              <span className="flex items-center gap-1.5">
                <b className="font-medium text-slate-200">跟随默认</b>
                {saving === 'model' && currentInstance === null && <Loader2 size={11} className="animate-spin text-slate-400" />}
              </span>
              <span className="mt-0.5 block text-micro text-slate-500">当前默认：{defaultLabel}</span>
            </RowButton>
            {groups.length === 0 && (
              <p className="px-2 py-2 text-caption text-slate-500">暂无启用的模型实例（跟随部署 .env 默认模型）</p>
            )}
            {groups.map((g) => (
              <div key={g.provider} className="mb-1">
                <div className="px-1 py-0.5 text-micro uppercase tracking-wider text-slate-500">{g.provider}</div>
                {g.rows.map((inst) => {
                  const checked = currentInstance === inst.id
                  return (
                    <RowButton
                      key={inst.id}
                      role="menuitemradio"
                      aria-checked={checked}
                      selected={checked}
                      disabled={saving !== ''}
                      onClick={() => void chooseInstance(inst.id)}
                      leading={checked ? <Check size={12} className="text-emerald-400" /> : <span className="w-3" />}
                      className="mb-1 rounded-lg border border-slate-800 px-2 py-1.5"
                    >
                      <span className="flex items-center gap-1.5">
                        <b className="truncate font-medium text-slate-200">{inst.name}</b>
                        {inst.is_default && <span className="shrink-0 text-micro text-cyan-300">默认</span>}
                        {saving === 'model' && checked && <Loader2 size={11} className="animate-spin text-slate-400" />}
                      </span>
                      <span className="mt-0.5 block truncate text-micro text-slate-500">{modelSubtitle(inst)}</span>
                    </RowButton>
                  )
                })}
              </div>
            ))}
            {disabledInstances.length > 0 && (
              <div className="mt-1 px-1 text-micro text-slate-600">
                已停用实例：{disabledInstances.map((i) => i.name).join('、')}（请在实例管理启用后再选）
              </div>
            )}
            <div className="mt-1 px-1 text-micro leading-relaxed text-slate-600">
              切换模型只影响本会话；下一次请求开始生效，正在生成的这一轮不变。
            </div>
          </MenuPanel>
        )}
      </div>

      <div className="relative">
        <Button
          ref={effortMenu.anchorRef}
          type="button"
          size="toolbar"
          variant="default"
          active={effortMenu.open}
          onClick={() => { if (!effortMenu.open) void load(); effortMenu.toggle() }}
          aria-expanded={effortMenu.open}
          aria-haspopup="menu"
          aria-label={`推理等级：${effortLabel}`}
          hint={noSession
            ? '先选择或新建会话，再选择推理等级'
            : `推理等级：${effortLabel}（默认=跟随模型；关闭=不输出思维链）`}
          disabled={noSession}
          data-testid="session-reasoning-menu"
        >
          <Brain size={12} />
          <span>推理等级：{effortLabel}</span>
          <ChevronDown size={12} className={`transition-transform ${effortMenu.open ? 'rotate-180' : ''}`} />
        </Button>
        {effortMenu.open && (
          <MenuPanel anchorRef={effortMenu.anchorRef} onClose={effortMenu.close} width={280} label="推理等级">
            <div className="mb-1.5 px-1 text-micro uppercase tracking-wider text-slate-500">推理等级</div>
            {error && (
              <Notice tone="danger" size="sm" className="mb-1.5">{error}</Notice>
            )}
            {effortOptions.map((opt) => {
              const checked = currentEffort === opt.id
              return (
                <RowButton
                  key={opt.id ?? 'default'}
                  role="menuitemradio"
                  aria-checked={checked}
                  selected={checked}
                  disabled={saving !== ''}
                  onClick={() => void chooseEffort(opt.id)}
                  leading={checked ? <Check size={12} className="text-emerald-400" /> : <span className="w-3" />}
                  className="mb-1 rounded-lg border border-slate-800 px-2 py-1.5"
                >
                  <span className="flex items-center gap-1.5">
                    <b className="font-medium text-slate-200">{opt.name}</b>
                    {saving === 'effort' && checked && <Loader2 size={11} className="animate-spin text-slate-400" />}
                  </span>
                  {opt.hint && <span className="mt-0.5 block text-micro leading-relaxed text-slate-500">{opt.hint}</span>}
                </RowButton>
              )
            })}
            <div className="mt-1 px-1 text-micro leading-relaxed text-slate-600">
              推理等级随下一次请求发给模型；关闭思考会更快、更省 token，但复杂任务质量可能下降。
            </div>
          </MenuPanel>
        )}
      </div>
    </>
  )
}
