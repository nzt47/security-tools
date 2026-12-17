/**
 * ApiTokenField —— 顶栏「API 令牌」常驻入口（Owner 2026-12-16 A）
 * ---------------------------------------------------------------
 * 背景：插件页头的旧令牌输入已撤掉；B 的 401 全局弹层负责「缺令牌时弹框并自动重试」，
 * 这里补 A 的全局显眼入口：顶栏按钮 → 小面板输入 / 保存 / 清除。
 * 令牌仍存 localStorage（lib/apiToken），全站同源请求自动携带；面板行为
 * （外点 / Esc / 滚动关闭 + portal 定位）交给 ui/Menu。
 */
import { useEffect, useState } from 'react'
import { KeyRound } from 'lucide-react'
import { Button, Input, MenuPanel, useMenu } from '@/components/ui'
import { clearApiToken, getApiToken, setApiToken, subscribeApiToken } from '@/lib/apiToken'

export default function ApiTokenField() {
  const menu = useMenu<HTMLButtonElement>()
  const [value, setValue] = useState(getApiToken())
  const [hasToken, setHasToken] = useState(Boolean(getApiToken()))
  const [saved, setSaved] = useState(false)

  useEffect(
    () =>
      subscribeApiToken((next) => {
        setHasToken(Boolean(next))
        setValue(next)
      }),
    [],
  )

  const openMenu = () => {
    if (!menu.open) {
      setValue(getApiToken())
      setSaved(false)
    }
    menu.toggle()
  }

  const save = () => {
    setApiToken(value.trim())
    setSaved(true)
  }

  const clear = () => {
    clearApiToken()
    setSaved(false)
  }

  return (
    <div className="relative" data-testid="api-token-field">
      <Button
        ref={menu.anchorRef}
        type="button"
        data-testid="api-token-toggle"
        variant="default"
        size="toolbar"
        aria-label="API 令牌"
        aria-haspopup="menu"
        aria-expanded={menu.open}
        hint={
          hasToken
            ? 'API 令牌（已保存；点击可修改或清除）'
            : 'API 令牌（未保存；点击设置 .env 的 FLASK_API_TOKEN）'
        }
        onClick={openMenu}
      >
        <KeyRound size={11} />
        API 令牌{hasToken ? ' ✓' : ''}
      </Button>
      {menu.open && (
        <MenuPanel anchorRef={menu.anchorRef} onClose={menu.close} align="right" width={360} label="API 令牌">
          <div className="flex flex-col gap-2" data-testid="api-token-field-panel">
            <div className="text-caption leading-relaxed text-slate-300">
              后端 <code>.env</code> 的 <code className="text-cyan-300">FLASK_API_TOKEN</code>（仅存本机浏览器）；
              受保护请求自动携带；缺失/无效时 401 弹层也会提示并自动重试。
            </div>
            <Input
              type="password"
              size="sm"
              data-testid="api-token-input"
              aria-label="API 令牌（FLASK_API_TOKEN）"
              value={value}
              onChange={(e) => setValue(e.target.value)}
              placeholder="输入 FLASK_API_TOKEN（留空保存=清除）"
              autoComplete="off"
            />
            <div className="flex items-center gap-2">
              <Button type="button" data-testid="api-token-save" onClick={save} variant="primary" size="xs">
                {saved ? '已保存 ✓' : '保存'}
              </Button>
              <Button
                type="button"
                data-testid="api-token-clear"
                onClick={clear}
                variant="default"
                size="xs"
                disabled={!hasToken}
              >
                清除
              </Button>
            </div>
          </div>
        </MenuPanel>
      )}
    </div>
  )
}
