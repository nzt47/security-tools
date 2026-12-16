/**
 * ApiTokenGate —— 全局 API 令牌输入弹层（Owner 2026-12-16 B）
 * ---------------------------------------------------------------
 * 由 main.tsx 挂载一次；lib/fetchAuthGate 与 axios 拦截器在 401（缺少/无效 API 令牌）
 * 时调用 lib/tokenPrompt.promptForApiToken()，本组件监听并弹出输入。
 * 保存：setApiToken 已在 ApiTokenPrompt 里完成，这里 resolve(token) 让门禁重试；
 * 取消/Esc/遮罩：resolve(null)，调用方原样返回 401。
 */
import { useEffect, useState } from 'react'
import { ModalBase } from '@/components/ui'
import ApiTokenPrompt from '@/components/ApiTokenPrompt'
import { isTokenPromptPending, resolveTokenPrompt, subscribeTokenPrompt } from '@/lib/tokenPrompt'

const GATE_DESCRIPTION = (
  <>
    刚才的请求返回 <strong>401</strong>（缺少或无效的 API 令牌）。请填入后端 .env 里的{' '}
    <code className="text-cyan-300">FLASK_API_TOKEN</code>（仅存本机浏览器）；保存后会自动重试刚才的操作。
  </>
)

export default function ApiTokenGate() {
  const [open, setOpen] = useState(false)

  useEffect(() => {
    const sync = () => setOpen(isTokenPromptPending())
    const unsubscribe = subscribeTokenPrompt(sync)
    sync()
    return unsubscribe
  }, [])

  const cancel = () => {
    setOpen(false)
    resolveTokenPrompt(null)
  }

  return (
    <ModalBase
      open={open}
      onClose={cancel}
      title="需要 API 令牌（FLASK_API_TOKEN）"
      width="max-w-lg"
      testId="api-token-gate"
      closeButton
    >
      <ApiTokenPrompt
        showTitle={false}
        className=""
        description={GATE_DESCRIPTION}
        onSaved={(token) => {
          setOpen(false)
          resolveTokenPrompt(token)
        }}
        onCancel={cancel}
      />
    </ModalBase>
  )
}
