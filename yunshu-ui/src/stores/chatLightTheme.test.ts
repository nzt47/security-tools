/**
 * 浅色气泡配色守卫（2026-11-28）
 * ------------------------------------------------------------------
 * 气泡颜色是内联 CSS 变量（chatStyleVars），html.light 覆盖不到 ⇒ 必须有 JS 侧浅色表。
 * 钉住：五套主题都有浅色变体、变量键与深色表一致、解析值确实不同。
 */
import { describe, expect, it } from 'vitest'
import { CHAT_THEMES, LIGHT_CHAT_THEMES, chatStyleVars } from './useChatPrefsStore'

const THEMES = ['midnight', 'ocean', 'forest', 'warm', 'purple'] as const

describe('chatStyleVars · 浅色主题', () => {
  it('每套主题都有浅色变体，且变量键与深色表一致', () => {
    for (const theme of THEMES) {
      const darkKeys = Object.keys(CHAT_THEMES[theme].vars).sort()
      const lightKeys = Object.keys(LIGHT_CHAT_THEMES[theme].vars).sort()
      expect(lightKeys, theme).toEqual(darkKeys)
    }
  })

  it('resolved=light 用浅色表，resolved=dark 用原表', () => {
    const prefs = { theme: 'ocean', bubbleStyle: 'rounded', fontSize: 'normal' } as const
    expect(chatStyleVars(prefs, 'light')['--chat-bot-bg']).toBe(LIGHT_CHAT_THEMES.ocean.vars['--chat-bot-bg'])
    expect(chatStyleVars(prefs, 'dark')['--chat-bot-bg']).toBe(CHAT_THEMES.ocean.vars['--chat-bot-bg'])
    expect(chatStyleVars(prefs, 'light')['--chat-bot-bg']).not.toBe(chatStyleVars(prefs, 'dark')['--chat-bot-bg'])
  })

  it('不传第二参时保持旧行为（深色）', () => {
    const prefs = { theme: 'warm', bubbleStyle: 'rounded', fontSize: 'normal' } as const
    expect(chatStyleVars(prefs)['--chat-bot-bg']).toBe(CHAT_THEMES.warm.vars['--chat-bot-bg'])
  })
})

// ─── 对比度守卫（2026-11-30）─────────────────────────────────
// 【为什么钉】浅色气泡是**内联变量**，html.light 的 CSS 覆盖不到；颜色改错不会有
//   任何编译期报错，只会在某个主题下"字看不见"。这里用 WCAG 2.1 相对亮度算实际
//   对比度：正文文字 ≥ 4.5:1（AA）。用户气泡底色是带 alpha 的 8 位 hex（如 #0f172a14），
//   必须**先合成到页面底色上**再算 —— 直接拿原色算会得出偏乐观的结论。
const PAGE_BG: [number, number, number] = [248, 249, 250] // light-theme.css: --background 210 25% 98%
const WHITE: [number, number, number] = [255, 255, 255]
const TEXT_MIN_CONTRAST = 4.5

function parseHex(value: string): { rgb: [number, number, number]; alpha: number } {
  const hex = value.replace('#', '')
  const seg = hex.length === 8
    ? [hex.slice(0, 2), hex.slice(2, 4), hex.slice(4, 6), hex.slice(6, 8)]
    : [hex.slice(0, 2), hex.slice(2, 4), hex.slice(4, 6), 'ff']
  return {
    rgb: [parseInt(seg[0], 16), parseInt(seg[1], 16), parseInt(seg[2], 16)],
    alpha: parseInt(seg[3], 16) / 255,
  }
}

function over(fg: [number, number, number], alpha: number, bg: [number, number, number]): [number, number, number] {
  return [
    Math.round(fg[0] * alpha + bg[0] * (1 - alpha)),
    Math.round(fg[1] * alpha + bg[1] * (1 - alpha)),
    Math.round(fg[2] * alpha + bg[2] * (1 - alpha)),
  ]
}

function luminance(rgb: [number, number, number]): number {
  const channel = (v: number) => {
    const s = v / 255
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4
  }
  return 0.2126 * channel(rgb[0]) + 0.7152 * channel(rgb[1]) + 0.0722 * channel(rgb[2])
}

function contrast(a: [number, number, number], b: [number, number, number]): number {
  const la = luminance(a)
  const lb = luminance(b)
  return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05)
}

describe('chatStyleVars · 浅色气泡对比度（WCAG AA）', () => {
  it('五套主题的用户/机器人文字在其气泡底色上均 ≥ 4.5:1', () => {
    for (const theme of THEMES) {
      const vars = LIGHT_CHAT_THEMES[theme].vars
      const userBg = parseHex(vars['--chat-user-bg'])
      const userText = parseHex(vars['--chat-user-text']).rgb
      const botBg = parseHex(vars['--chat-bot-bg']).rgb
      const botText = parseHex(vars['--chat-bot-text']).rgb

      for (const [label, page] of [['页面底色', PAGE_BG], ['纯白', WHITE]] as const) {
        const composed = over(userBg.rgb, userBg.alpha, page)
        const ratio = contrast(userText, composed)
        expect(ratio, theme + '/用户气泡/' + label).toBeGreaterThanOrEqual(TEXT_MIN_CONTRAST)
      }
      const botRatio = contrast(botText, botBg)
      expect(botRatio, theme + '/机器人气泡').toBeGreaterThanOrEqual(TEXT_MIN_CONTRAST)
    }
  })
})
