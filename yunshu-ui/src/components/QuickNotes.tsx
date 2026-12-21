/**
 * QuickNotes —— 全局「随手记」悬浮窗（2026-12-21 由 🐛 DevConsole 入口改造）
 *
 * 【为什么存在】Owner 想随时记下发现的问题 / 突然想到的点子，并能一条条复制到会话里处理。
 * 走已有的反馈后端「开发随记」通道（category=dev-note，feedback_type=suggestion，rating=0），
 * 与「反馈中心 → 反馈列表 · 开发随记」同一张表、同一套端点，不另起一份存储。
 *
* 【交互】右上角悬浮按钮（角标 = 待处理条数）→ 点开面板：
*   · 上方输入框 +「记下」（Ctrl/⌘+Enter 也可提交）；
*   · 下方「待处理」清单 = category=dev-note 且 status 既非 resolved 也非 archived 的条目；
*   · 每条可「复制」（正文进剪贴板，直接粘到会话）、「已解决」；顶部可「复制全部」。
* 不自动轮询：挂载 / 打开 / 刷新 / 记下 / 解决后重新拉取。
 *
 * 【可移动 / 面板跟随（2026-12-21）】悬浮按钮可拖动（位置存 localStorage）；面板**贴着按钮出现**，
 * 按钮拖动时已打开的面板一起移动；定位规则见 `@/lib/floatingPanel`（夹回视口）。
*/
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Check, ClipboardCopy, Loader2, NotebookPen, RefreshCw, X } from 'lucide-react'
import { Button, Notice, Textarea } from '@/components/ui'
import { hubGet, hubPost } from '@/pages/hub/components/ui'
import { FEEDBACK_LIST, FEEDBACK_SUBMIT, feedbackResolve } from '@/api/endpoints'
import { copyText } from '@/utils/clipboard'
import { placePanelNearFab, loadPanelSize, savePanelSize, clampPanelSize } from '@/lib/floatingPanel'
import FloatingPanelResize from '@/components/FloatingPanelResize'

interface NoteRow {
  feedback_id?: string
  id?: string
  comment?: string
  status?: string
  created_at_iso?: string
}

const rowId = (r: NoteRow): string => String(r.feedback_id ?? r.id ?? '')
const isPending = (r: NoteRow): boolean => r.status !== 'resolved' && r.status !== 'archived'
const failureText = (e: unknown): string => (e instanceof Error ? e.message : String(e))

/** 悬浮按钮位置持久化：拖动后记住（旧 DevConsole 只在本会话内可拖） */
const POS_KEY = 'yunshu.quicknotes.fabPos.v1'
const SIZE_KEY = 'yunshu.quicknotes.panelSize.v1'
const FAB_SIZE = 40
const MIN_PANEL = { w: 300, h: 220 }
const clampPos = (x: number, y: number) => ({
  x: Math.max(8, Math.min(window.innerWidth - FAB_SIZE - 8, x)),
  y: Math.max(8, Math.min(window.innerHeight - FAB_SIZE - 8, y)),
})
function loadPos(): { x: number; y: number } {
  try {
    const raw = window.localStorage.getItem(POS_KEY)
    if (raw) {
      const p = JSON.parse(raw) as { x?: unknown; y?: unknown }
      if (typeof p?.x === 'number' && typeof p?.y === 'number' && Number.isFinite(p.x) && Number.isFinite(p.y)) {
        return clampPos(p.x, p.y)
      }
    }
  } catch { /* 隐私模式 / 坏数据：退回默认位置 */ }
  return { x: -1, y: -1 }
}

export default function QuickNotes() {
  const [open, setOpen] = useState(false)
  const [rows, setRows] = useState<NoteRow[]>([])
  const [text, setText] = useState('')
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState('')
  const [err, setErr] = useState('')
  const [msg, setMsg] = useState('')
  // -1 = 没拖过/没存过，用 CSS 默认位置（右下角）
  const [fabPos, setFabPos] = useState<{ x: number; y: number }>(() => loadPos())
  const [panelPos, setPanelPos] = useState<{ left: number; top: number } | null>(null)
  const [winSize, setWinSize] = useState(() => ({ w: window.innerWidth, h: window.innerHeight }))
  const [panelSize, setPanelSize] = useState<{ w: number; h: number } | null>(() => loadPanelSize(SIZE_KEY))
  const panelRef = useRef<HTMLDivElement | null>(null)
  // 上一次贴按钮定位的 key（按钮位置 + 视口）：手动调过尺寸后，清单/提示变化不再重排面板
  const lastPlacement = useRef('')
  // 上一次定位时的按钮位置 + 视口：按钮被拖动时面板整块平移（不跳回对齐）
  const prevFab = useRef<{ x: number; y: number; w: number; h: number } | null>(null)
  // 用户拖过右下角手柄后记住尺寸（默认仍按内容自适应、最高 70vh）
  const effectiveSize = panelSize ? clampPanelSize(panelSize, winSize, MIN_PANEL) : null
  const dragState = useRef({
    dragging: false, moved: false, startX: 0, startY: 0, origX: 0, origY: 0, lastX: 0, lastY: 0,
  })

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const r = await hubGet<{ success?: boolean; data?: NoteRow[]; error?: string }>(
        FEEDBACK_LIST + '?limit=50&offset=0&category=dev-note',
      )
      if (r?.success === false) { setErr('读取随记失败：' + (r.error || 'success=false')); return }
      const arr = Array.isArray(r?.data) ? r.data : []
      setRows(arr.filter(isPending))
      setErr('')
    } catch (e) {
      setErr('读取随记失败：' + failureText(e))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { void load() }, [load])

  // 打开面板时刷新待处理（关闭再打开也能看到别处新记 / 已解决的）
  useEffect(() => {
    if (!open) return
    setErr(''); setMsg('')
    void load()
  }, [open, load])

  /** 拖动：mousedown 起拖 → mousemove 跟随（>3px 记为拖动）→ mouseup：
   *  没移动 = 点击展开/收起（与旧 DevConsole 一致）；移动了 = 记住位置。 */
  const handleFabMouseDown = useCallback((e: React.MouseEvent) => {
    if (e.button !== 0) return
    const orig = fabPos.x < 0
      ? { x: window.innerWidth - 16 - FAB_SIZE, y: window.innerHeight - 16 - FAB_SIZE }
      : fabPos
    dragState.current = {
      dragging: true, moved: false, startX: e.clientX, startY: e.clientY,
      origX: orig.x, origY: orig.y, lastX: orig.x, lastY: orig.y,
    }
  }, [fabPos])

  useEffect(() => {
    const onMove = (e: MouseEvent) => {
      const d = dragState.current
      if (!d.dragging) return
      const dx = e.clientX - d.startX
      const dy = e.clientY - d.startY
      if (Math.abs(dx) > 3 || Math.abs(dy) > 3) d.moved = true
      const p = clampPos(d.origX + dx, d.origY + dy)
      d.lastX = p.x; d.lastY = p.y
      setFabPos(p)
    }
    const onUp = () => {
      const d = dragState.current
      if (!d.dragging) return
      d.dragging = false
      if (d.moved) {
        try { window.localStorage.setItem(POS_KEY, JSON.stringify({ x: d.lastX, y: d.lastY })) } catch { /* ignore */ }
      } else {
        setOpen((v) => !v)
      }
    }
    window.addEventListener('mousemove', onMove)
    window.addEventListener('mouseup', onUp)
    return () => {
      window.removeEventListener('mousemove', onMove)
      window.removeEventListener('mouseup', onUp)
    }
  }, [])

  // 窗口尺寸变化后把按钮夹回视口内（避免记在屏外）
  useEffect(() => {
    const onResize = () => {
      setWinSize({ w: window.innerWidth, h: window.innerHeight })
      setFabPos((p) => (p.x < 0 ? p : clampPos(p.x, p.y)))
    }
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [])

  // 面板贴着按钮出现（按钮在右半屏右对齐、左半屏左对齐；下方放不下放上方），并夹回视口。
  // 依赖 fabPos：按钮被拖动时，已打开的面板一起跟着走。
  useLayoutEffect(() => {
    if (!open) { lastPlacement.current = ''; prevFab.current = null; return }
    const el = panelRef.current
    if (!el) return
    const fabX = fabPos.x < 0 ? window.innerWidth - 16 - FAB_SIZE : fabPos.x
    const fabY = fabPos.x < 0 ? window.innerHeight - 16 - FAB_SIZE : fabPos.y
    const key = `${fabX},${fabY}|${winSize.w},${winSize.h}`
    // 用户拖过右下角手柄后（显式尺寸），只有重开 / 拖按钮 / 窗口变化才重排；
    // 否则内容变化（清单刷新、提示条）会把面板重新贴回按钮，拖动中的手柄会跳。
    if (panelSize && lastPlacement.current === key) return
    const prev = prevFab.current
    // 按钮被拖动（且视口没变）：面板整块跟手平移（不改左右对齐，不跳）
    if (prev && prev.w === winSize.w && prev.h === winSize.h && (prev.x !== fabX || prev.y !== fabY)) {
      const dx = fabX - prev.x
      const dy = fabY - prev.y
      const w = el.offsetWidth || Math.min(420, window.innerWidth - 32)
      const h = el.offsetHeight || 320
      setPanelPos((cur) => cur ? {
        left: Math.max(8, Math.min(window.innerWidth - w - 8, cur.left + dx)),
        top: Math.max(8, Math.min(window.innerHeight - h - 8, cur.top + dy)),
      } : cur)
      prevFab.current = { x: fabX, y: fabY, w: winSize.w, h: winSize.h }
      lastPlacement.current = key
      return
    }
    const fab = fabPos.x < 0
      ? { x: window.innerWidth - 16 - FAB_SIZE, y: window.innerHeight - 16 - FAB_SIZE, w: FAB_SIZE, h: FAB_SIZE }
      : { x: fabPos.x, y: fabPos.y, w: FAB_SIZE, h: FAB_SIZE }
    const pos = placePanelNearFab({
      fab,
      panel: {
        w: el.offsetWidth || Math.min(420, window.innerWidth - 32),
        h: el.offsetHeight || 320,
      },
      viewport: { w: window.innerWidth, h: window.innerHeight },
    })
    setPanelPos(pos)
    prevFab.current = { x: fabX, y: fabY, w: winSize.w, h: winSize.h }
    lastPlacement.current = key
  }, [open, fabPos, panelSize, winSize, rows, loading, err, msg])

  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false) }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open])

  const save = async () => {
    const body = text.trim()
    if (!body || busy) return
    setBusy('save'); setErr(''); setMsg('')
    try {
      const r = await hubPost<{ ok?: boolean; success?: boolean; error?: string }>(FEEDBACK_SUBMIT, {
        trace_id: 'dev-note:' + Date.now(),
        feedback_type: 'suggestion',
        category: 'dev-note',
        rating: 0,
        comment: body,
        context: { source: 'quick-notes' },
      })
      if (r?.ok === false || r?.success === false) { setErr('记录失败：' + (r?.error || '后端拒绝')); return }
      setText(''); setMsg('已记下，出现在下方待处理')
      await load()
    } catch (e) {
      setErr('记录失败：' + failureText(e))
    } finally {
      setBusy('')
    }
  }

  const resolve = async (r: NoteRow) => {
    const id = rowId(r)
    if (!id || busy) return
    setBusy('resolve:' + id); setErr(''); setMsg('')
    try {
      const res = await hubPost<{ ok?: boolean; success?: boolean; error?: string }>(
        feedbackResolve(id), { resolution: '已在会话处理' },
      )
      if (res?.ok === false || res?.success === false) { setErr('标记失败：' + (res?.error || '后端拒绝')); return }
      setMsg('已标记为已解决：' + id)
      await load()
    } catch (e) {
      setErr('标记失败：' + failureText(e))
    } finally {
      setBusy('')
    }
  }

  const copyOne = async (r: NoteRow) => {
    const body = String(r.comment ?? '').trim()
    const ok = await copyText(body || JSON.stringify(r))
    if (ok) { setMsg('已复制，可直接粘贴到会话'); setErr('') }
    else setErr('复制失败：浏览器拒绝了剪贴板写入（可选中文本手动复制）')
  }

  const copyAll = async () => {
    const txt = rows.map((r, i) => `${i + 1}. ${String(r.comment ?? '').trim()}`).join('\n')
    const ok = await copyText(txt)
    if (ok) { setMsg('已复制全部 ' + rows.length + ' 条待处理随记'); setErr('') }
    else setErr('复制失败：浏览器拒绝了剪贴板写入（可选中文本手动复制）')
  }

  return createPortal(
    <div className="pointer-events-none fixed inset-0 font-sans" style={{ zIndex: 100000 }}>
      <Button
        variant="default" size="bare"
        className="pointer-events-auto fixed bottom-4 right-4 h-10 w-10 cursor-grab rounded-lg bg-card text-primary shadow-lg active:cursor-grabbing"
        style={fabPos.x < 0 ? undefined : { left: fabPos.x, top: fabPos.y, right: 'auto', bottom: 'auto' }}
        aria-label="打开随手记"
        hint="随手记（拖动可换位置，位置会记住；点击展开）"
        onMouseDown={handleFabMouseDown}
        onClick={(e) => { if (e.detail === 0) setOpen((v) => !v) }}
      >
        <NotebookPen size={18} />
        {rows.length > 0 && !open && (
          <span className="absolute -right-1 -top-1 min-w-4 rounded-full bg-primary px-1 text-center text-micro leading-4 text-primary-foreground">
            {rows.length > 99 ? '99+' : rows.length}
          </span>
        )}
      </Button>

      {open && (
        <div
          ref={panelRef}
          role="dialog" aria-label="随手记"
          className="pointer-events-auto fixed flex w-[420px] flex-col overflow-hidden rounded-lg border border-border bg-card shadow-2xl"
          style={{
            left: panelPos?.left,
            top: panelPos?.top,
            width: effectiveSize?.w,
            height: effectiveSize?.h,
            maxWidth: effectiveSize ? undefined : 'calc(100vw - 32px)',
            maxHeight: effectiveSize ? undefined : '70vh',
            visibility: panelPos ? 'visible' : 'hidden',
          }}
        >
          <div className="flex items-center gap-2 border-b border-border px-3 py-2">
            <NotebookPen size={14} className="text-primary" />
            <span className="text-body font-medium text-foreground">随手记</span>
            <span className="text-micro text-muted-foreground">待处理 {rows.length}</span>
            <span className="ml-auto flex items-center gap-1">
              <Button variant="plain" size="icon-xs" onClick={() => void load()} aria-label="刷新随记" hint="刷新待处理清单">
                {loading ? <Loader2 size={12} className="animate-spin" /> : <RefreshCw size={12} />}
              </Button>
              <Button variant="plain" size="icon-xs" onClick={() => setOpen(false)} aria-label="关闭随手记" hint="关闭随手记">
                <X size={13} />
              </Button>
            </span>
          </div>

          <div className="space-y-1.5 border-b border-border px-3 py-2">
            <Textarea
              size="sm"
              className="min-h-[56px]"
              aria-label="记下发现的问题或想法"
              placeholder="发现的问题、突然想到的点子……记下来，随时复制到会话处理"
              value={text}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => { if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') { e.preventDefault(); void save() } }}
            />
            <div className="flex items-center gap-2">
              <span className="text-micro text-muted-foreground">Ctrl/⌘+Enter 记下 · 与反馈中心「开发随记」同源</span>
              <Button variant="accent" size="xs" className="ml-auto shrink-0" onClick={() => void save()} disabled={!text.trim() || busy !== ''}>
                {busy === 'save' ? <Loader2 size={11} className="animate-spin" /> : <Check size={11} />} 记下
              </Button>
            </div>
          </div>

          {err && <Notice tone="danger" size="sm" className="mx-3 mt-2">{err}</Notice>}
          {msg && <Notice tone="success" size="sm" className="mx-3 mt-2">{msg}</Notice>}

          <div className="flex items-center gap-2 px-3 pt-2">
            <span className="text-micro font-medium text-foreground">待处理</span>
            <span className="text-micro text-muted-foreground">{rows.length} 条</span>
            <Button variant="default" size="xs" className="ml-auto" onClick={() => void copyAll()} disabled={rows.length === 0}>
              <ClipboardCopy size={11} /> 复制全部
            </Button>
          </div>

          <div className="min-h-0 flex-1 overflow-y-auto px-3 pb-3 pt-1.5">
            {rows.map((r) => (
              <div key={rowId(r)} className="mb-1.5 rounded-sm border border-border bg-background/60 px-2 py-1.5">
                <div className="whitespace-pre-wrap break-words text-caption text-foreground">{r.comment ?? ''}</div>
                <div className="mt-1 flex items-center gap-2">
                  <span className="font-mono text-micro text-muted-foreground">{String(r.created_at_iso ?? '').replace('T', ' ').slice(0, 16)}</span>
                  <span className="ml-auto flex items-center gap-1">
                    <Button variant="default" size="xs" onClick={() => void copyOne(r)} aria-label={'复制随记 ' + rowId(r)}>
                      <ClipboardCopy size={11} /> 复制
                    </Button>
                    <Button variant="success-outline" size="xs" onClick={() => void resolve(r)} disabled={busy !== ''} aria-label={'标记已解决 ' + rowId(r)}>
                      {busy === 'resolve:' + rowId(r) ? <Loader2 size={11} className="animate-spin" /> : <Check size={11} />} 已解决
                    </Button>
                  </span>
                </div>
              </div>
            ))}
            {rows.length === 0 && (
              <div className="py-4 text-center text-caption text-muted-foreground">
                {loading ? '读取中…' : '没有待处理随记；发现什么就先记一条。'}
              </div>
            )}
          </div>
          <FloatingPanelResize
            getStartSize={() => ({
              w: panelRef.current?.offsetWidth || effectiveSize?.w || 420,
              h: panelRef.current?.offsetHeight || effectiveSize?.h || 320,
            })}
            minW={MIN_PANEL.w}
            minH={MIN_PANEL.h}
            getMaxSize={() => {
              const r = panelRef.current?.getBoundingClientRect()
              return {
                w: Math.max(MIN_PANEL.w, window.innerWidth - 8 - (r?.left ?? 8)),
                h: Math.max(MIN_PANEL.h, window.innerHeight - 8 - (r?.top ?? 8)),
              }
            }}
            onResize={(s) => setPanelSize(s)}
            onResizeEnd={(s) => { setPanelSize(s); savePanelSize(SIZE_KEY, s) }}
            ariaLabel="拖动调整随手记面板大小"
          />
        </div>
      )}
    </div>,
    document.body,
  )
}
