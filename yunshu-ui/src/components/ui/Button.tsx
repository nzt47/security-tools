/**
 * Button —— 通用按钮（语义 Token 驱动）
 * - variant：primary（主操作）/ default（次级）/ accent（描边强调）/ danger（实心危险）
 *            / danger-outline（描边危险）/ ghost（幽灵）
 * - size：xs / sm / md / icon
 * - loading：加载态（禁用 + 旋转图标，防重复提交）
 * - 颜色一律取自语义 Token（tailwind.config.js / index.css），禁止硬编码
 */
import { Children, forwardRef, isValidElement, useRef, useState } from 'react'
import { Loader2 } from 'lucide-react'
import { cn } from '@/lib/cn'
import { buttonLabel, resolveButtonHint } from '@/lib/buttonHints'
import { useTooltip } from './Tooltip'

/**
 * accent / danger-outline 是 2026-11-17 补的两个**描边**变体：
 * 表格行内与密集面板里的"信息/进阶动作"（原 cyan 描边字）与"删除"（原 rose 描边字）都不该做成实心块
 * —— 一行 5 个按钮时实心会把正文的视觉权重抢走（lib/tableActions.ts 的老口径）。
 * 此前这两档只能靠各页手拼 `border-cyan-700/70 text-cyan-300` 这类第五、第六种强调色，
 * 现在收口到语义 token：accent = 主色描边，danger-outline = 危险色描边。
 */
export type ButtonVariant =
  | 'primary'
  | 'default'
  | 'accent'
  | 'success-outline'
  | 'danger'
  | 'danger-outline'
  | 'ghost'
  // plain：不带任何外观（无边框/底色/排版），只保留可点 + focus ring。
  // 用于「外观由父级或调用方 className 决定」的位置（如工作台菜单项、面板弹出的独立窗口项）。
  | 'plain'
/**
 * icon：正方形只放图标（32×32），用于工具栏/卡片右上角
 * xs  ：行内/工具条上的紧凑控件（24px 高，text-micro）—— 用于右侧面板、会话行等密集区域；
 *       这些位置原来手写 `rounded-sm border border-slate-700 px-1.5 py-0.5 text-[10px]`。
 */
/**
 * icon / icon-sm / icon-xs 是**三档正方形**：32 / 24 / 20。
 * 【为什么要有三档】只有 32 一档时，面板标题行里的 ×/刷新图标只能用
 * `size="icon" className="h-5 w-5"` 这种"外面套原语、里面再覆盖尺寸"的写法 —— 那等于原语没封装住：
 * 2026-11-18 全仓数到 18 处这种覆盖。现在三档都在原语里，调用方只挑档、不再写 h-/w-。
 * toolbar：顶栏 / 会话任务的紧凑文字按钮，外观取右坞 Tabs pill xs：
 *           25px 高（等价右坞 Tabs xs 的 py-1 + text-micro 行高 + 1px 边；定高避免内嵌 Badge 撑高）、
 *           10px 字、gap 6；左右 6px，保留上一轮“背板窄一点”的 2px 收缩。
 * icon-toolbar：同高的 25×25 方形图标按钮（如发送/顶栏图标开关）。
 */
export type ButtonSize = 'xs' | 'sm' | 'md' | 'toolbar' | 'icon' | 'icon-sm' | 'icon-xs' | 'icon-toolbar' | 'bare'

export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  /** 视觉类型，默认 default */
  variant?: ButtonVariant
  /** 尺寸，默认 md */
  size?: ButtonSize
  /**
   * 表面：dark（默认，工作台深色底）/ light（白底编辑器，如 VisualEditor）。
   * 【为什么需要】VisualEditor 是**白底**编辑器，深色 token 的原语放上去对比度全错；
   * 它此前自建了 .ve-btn / .ve-btn-primary / .ve-btn-danger 三个 CSS 类（第三个还带一支 #3b82f6 蓝）。
   * 有了 surface="light" 后那三档由原语表达，颜色仍走 token（primary/danger）。
   */
  surface?: 'dark' | 'light'
  /**
   * "当前生效"态（菜单触发器展开、多选项被选中）。
   * 【为什么放原语里】工作台顶栏的 6 个菜单触发器各自手写展开态颜色（紫/青/橙），
   * 于是同一屏出现多套强调色；这里统一成主色（描边 + 淡底），由调用方只传 active。
   */
  active?: boolean
  /** 加载态：禁用按钮并显示 spinner */
  loading?: boolean
  /**
   * 提示气泡文案（2026-12-04）。不传时按**可见文案**查词典（`src/lib/buttonHints.ts`），
   * 查不到用「点击「文案」执行该操作」兜底，所以每个按钮默认都有提示。
   *
   * 三种来源只出一种，不叠两层：
   *   · 传 `hint` ⇒ 自定义气泡（并**移除**原生 title）；
   *   · 只传 `title`（历史写法）⇒ 保留原生气泡，不再叠自定义；
   *   · 都没传 ⇒ 按文案查词典，出自定义气泡。
   */
  hint?: string
}

/** 浅色表面（白底）下的变体：边框/文字用 slate 明色，主色仍是 --color-primary */
const LIGHT_VARIANT_CLASSES: Record<ButtonVariant, string> = {
  primary: 'bg-primary text-primary-foreground shadow-sm hover:bg-primary/90',
  default: 'border border-border bg-background text-foreground shadow-sm hover:bg-muted',
  accent: 'border border-primary/60 text-primary shadow-sm hover:bg-primary/10',
  'success-outline': 'border border-success/60 text-success shadow-sm hover:bg-success/10',
  danger: 'bg-danger text-danger-foreground shadow-sm hover:bg-danger/90',
  'danger-outline': 'border border-danger/50 text-danger shadow-sm hover:bg-danger/10',
  ghost: 'text-foreground hover:bg-muted',
  plain: 'bg-transparent text-inherit',
}

// 【2026-12-25 QuickNote 5efdbaa5】可操作 vs 只读徽章：按钮一律手型光标 + select-none +
// 轻阴影（描边/实心变体）、按下有反馈；徽章（ui/Badge）则无边框无阴影、默认光标。
// 一眼能分：凸起有边的是能点的，平底无边的只是状态标签。
const VARIANT_CLASSES: Record<ButtonVariant, string> = {
  primary: 'bg-primary text-primary-foreground shadow-sm hover:bg-primary/90',
  default: 'border border-border bg-card text-foreground shadow-sm hover:bg-muted',
  accent: 'border border-primary/50 text-primary shadow-sm hover:bg-primary/10',
  // 「正向但不必抢视线」的动作（登记 / 取消归档 / 通过）：描边绿。原先是手写 emerald 描边字，
  // 与 accent（主色）/ danger-outline（危险）拼成一套"语义描边"，颜色只来自 --color-success。
  'success-outline': 'border border-success/50 text-success shadow-sm hover:bg-success/10',
  danger: 'bg-danger text-danger-foreground shadow-sm hover:bg-danger/90',
  'danger-outline': 'border border-danger/50 text-danger shadow-sm hover:bg-danger/10',
  ghost: 'text-foreground hover:bg-muted',
  plain: 'bg-transparent text-inherit',
}

const SIZE_CLASSES: Record<ButtonSize, string> = {
  xs: 'h-6 rounded-control px-2 text-micro',
  sm: 'h-8 rounded-control px-3 text-body',
  md: 'h-9 rounded-control px-4 text-ui',
  toolbar: 'h-[25px] rounded-control px-1.5 text-micro gap-1.5',
  icon: 'h-8 w-8 rounded-control p-0',
  'icon-sm': 'h-6 w-6 rounded-control p-0',
  'icon-xs': 'h-5 w-5 rounded-control p-0',
  'icon-toolbar': 'h-[25px] w-[25px] rounded-control p-0',
  // bare：不设高度与内边距（外观全交给 className），用于"可点区域"类按钮
  bare: 'p-0',
}

const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { className, variant = 'default', size = 'md', surface = 'dark', active = false, loading = false, disabled, children, hint, title, onClick, ...props },
  ref,
) {
  // 每个按钮都有提示：hint ⇒ 自定义气泡；只有 title ⇒ 原生气泡（不叠）；都没有 ⇒ 词典兜底
  const tip = useTooltip(
    hint ? hint : title ? undefined : resolveButtonHint(buttonLabel(children), props['aria-label']),
  )
  // 【2027-01-02 QuickNote 172 之后 Owner 要求：云枢其他按钮也要有进行中状态和防连点锁】
  // 【为什么下沉到原语】全站约 915 个 Button、300+ 个 onClick 是 async（`void xxx()` / `async`）。
  // 逐个给按钮补 busy/disabled 防不住回潮；原语统一接管：
  //   · onClick 返回 Promise ⇒ 立即 pending：禁用 + 旋转图标 + aria-busy（不需要调用方再写 loading）；
  //   · 同步 ref 锁挡同 tick/连点（state 在两次点击事件间未必已重渲染，disabled 只是视觉）；
  //   · 不返回 Promise 的同步 onClick 不受影响（原行为）。
  // 调用方只需让 onClick **返回**那个 Promise（不要 `() => void fn()` 把返回值吞掉）。
  const [pending, setPending] = useState(false)
  const pendingRef = useRef(false)
  // 已有调用方自己在 children 里放了 Loader2/旋转图标（旧写法）：自动 pending 不再叠第二个 spinner。
  // 「进行中」仍由 disabled + aria-busy 表达；没有自备 spinner 的按钮由原语补一个。
  const ownSpinner = (() => {
    let found = false
    const scan = (node: React.ReactNode) => {
      Children.forEach(node, (child) => {
        if (found || !isValidElement(child)) return
        if (child.type === Loader2) { found = true; return }
        const p = child.props as { className?: string; children?: React.ReactNode }
        if (typeof p?.className === 'string' && p.className.includes('animate-spin')) { found = true; return }
        if (p?.children) scan(p.children)
      })
    }
    scan(children)
    return found
  })()
  const handleClick = (event: React.MouseEvent<HTMLButtonElement>) => {
    if (disabled || loading || pendingRef.current) return
    if (!onClick) return
    const ret = (onClick as unknown as (e: React.MouseEvent<HTMLButtonElement>) => unknown)(event)
    if (ret && typeof (ret as PromiseLike<unknown>).then === 'function') {
      pendingRef.current = true
      setPending(true)
      Promise.resolve(ret as PromiseLike<unknown>).then(
        () => { pendingRef.current = false; setPending(false) },
        (err) => { pendingRef.current = false; setPending(false); console.error('[Button] 异步动作失败：', err) },
      )
    }
  }
  return (
    <button
      ref={ref}
      type="button"
      disabled={disabled || loading || pending}
      className={cn(
        // whitespace-nowrap：按钮标签不允许折行。固定高度（h-6/h-8/h-9）下折行会溢出到相邻元素上，
        // 而 flex 项的 min-width:auto = min-content（整段标签），所以 nowrap 同时也让按钮不被挤窄（2026-11-16 实测：
        // hub 的「前往组装台」在 1280 下被压到 61px 宽、标签折成两行溢出 43px > 32px）。
        'inline-flex cursor-pointer select-none items-center justify-center gap-1.5 whitespace-nowrap font-medium transition-colors active:translate-y-px',
        'focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-primary/40',
        'disabled:cursor-not-allowed disabled:opacity-60',
        surface === 'light' ? LIGHT_VARIANT_CLASSES[variant] : VARIANT_CLASSES[variant],
        // active 只对"描边/幽灵"两种弱视觉生效（primary/danger 本身已经够重）
        active && variant !== 'primary' && variant !== 'danger' &&
          'border-primary/60 bg-primary/10 text-primary hover:bg-primary/15',
        SIZE_CLASSES[size],
        className,
      )}
      {...props}
      onClick={handleClick}
      aria-busy={loading || pending ? true : props['aria-busy']}
      data-busy={pending ? 'true' : props['data-busy']}
      title={hint ? undefined : title}
      // 气泡与调用方自己的事件处理器合并：先跑调用方的，再跑气泡的
      onMouseEnter={(event) => { props.onMouseEnter?.(event); tip.handlers.onMouseEnter(event) }}
      onMouseLeave={(event) => { props.onMouseLeave?.(event); tip.handlers.onMouseLeave(event) }}
      onFocus={(event) => { props.onFocus?.(event); tip.handlers.onFocus(event) }}
      onBlur={(event) => { props.onBlur?.(event); tip.handlers.onBlur(event) }}
      onKeyDown={(event) => { props.onKeyDown?.(event); tip.handlers.onKeyDown(event) }}
      aria-describedby={tip.open ? tip.describedBy : props['aria-describedby']}
    >
      {(loading || (pending && !ownSpinner)) && <Loader2 className="h-4 w-4 animate-spin" aria-hidden />}
      {children}
      {tip.node}
    </button>
  )
})

export default Button
