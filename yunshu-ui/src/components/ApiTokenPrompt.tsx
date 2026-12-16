/**
 * ApiTokenPrompt —— 受保护接口 401 时的一站式令牌引导
 * ---------------------------------------------------------------
 * 输入后端 FLASK_API_TOKEN → 经 lib/apiToken 持久化（yunshu_api_token）。
 * 两个入口共用：技能资产表的页内引导（SkillAssetTable）与全局 401 弹层
 * （ApiTokenGate，Owner 2026-12-16 B）；全局弹层保存后由门禁自动重试原请求。
 */
import { useState, type ReactNode } from 'react'
import { KeyRound } from 'lucide-react'
import { getApiToken, setApiToken } from '@/lib/apiToken'
import { Button, Input } from '@/components/ui'

export interface ApiTokenPromptProps {
  /** 保存令牌后回调（token 已写入 localStorage）；调用方据此重试 */
  onSaved?: (token: string) => void
  /** 取消回调（存在时显示「取消」按钮） */
  onCancel?: () => void
  /** 是否显示内嵌小标题（弹窗自带标题时可关掉） */
  showTitle?: boolean
  title?: string
  description?: ReactNode
  className?: string
}

const DEFAULT_DESCRIPTION = (
  <>
    在此输入后端 .env 的 <code className="text-cyan-300">FLASK_API_TOKEN</code>（仅存本机浏览器）后重试；
    技能启停 / 补说明 / 插件刷新等写操作即会携带令牌。
  </>
)

export default function ApiTokenPrompt({
  onSaved,
  onCancel,
  showTitle = true,
  title = '受保护写接口需要 API 令牌（FLASK_API_TOKEN）',
  description = DEFAULT_DESCRIPTION,
  className = 'mb-3',
}: ApiTokenPromptProps) {
  const [value, setValue] = useState(getApiToken())
  const save = () => {
    const token = value.trim()
    setApiToken(token)
    onSaved?.(token)
  }
  return (
    <div
      className={`rounded-lg border border-amber-800/60 bg-amber-950/20 px-3 py-2.5 ${className}`}
      data-testid="api-token-prompt"
    >
      <div className="flex items-start gap-2 text-caption leading-relaxed text-amber-200">
        <KeyRound size={13} className="mt-0.5 shrink-0" />
        <div>
          {showTitle && <div className="font-medium text-amber-100">{title}</div>}
          <p className="text-amber-200/80">{description}</p>
        </div>
      </div>
      <div className="mt-2 flex items-center gap-2">
        <Input
          size="sm"
          type="password"
          value={value}
          onChange={(e) => setValue(e.target.value)}
          placeholder="FLASK_API_TOKEN（留空保存=清除）"
          autoComplete="off"
        />
        <Button type="button" className="shrink-0" onClick={save} variant="accent" size="xs">
          保存并重试
        </Button>
        {onCancel && (
          <Button type="button" className="shrink-0" onClick={onCancel} variant="ghost" size="xs">
            取消
          </Button>
        )}
      </div>
    </div>
  )
}
