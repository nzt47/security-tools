/**
 * Table —— 通用表格壳（泛型组件）
 * 统一表格容器 / 表头 / loading / 空态，业务只提供列定义与数据。
 * 样式一律语义 Token：容器 border-border + bg-card，表头 bg-muted/50。
 *
 * 【2026-11-19 能力合并】hub 的 DataTable 此前自带一套表格（可拖列宽 + colStore +
 * rowProps + columns.title）。要让它变成**薄封装**而不是"再抄一遍"，先把这些能力补进原语：
 * - `resizable` / `colStore` / `colWidths` / `minWidth`：列宽拖动，状态在
 *   `lib/tableCols`（与技能中心 / 工具集 / 工作流同一份实现）——宽度落 localStorage，
 *   双击手柄恢复**该列**默认值，拖动范围有上下限；
 * - `rowProps`：逐行附加 DOM 属性（"从别处深链过来定位某一行"用，如 `data-focus-tool`）；
 * - `columns.title`：DataTable 的旧字段名，与 `header` 等价（兼容层，新代码用 header）；
 * - `bordered={false}`：外层不画卡片边框（嵌在已有 Card 里时用，避免双层框）。
 */
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { cn } from '@/lib/cn'
import ColResizer from '@/components/ColResizer'
import { useResizableColumns } from '@/lib/tableCols'
import Empty from './Empty'
import Loading from './Loading'
import Pagination from './Pagination'
import { Tooltip } from './Tooltip'
import Button from './Button'
import Input from './Input'

export interface TableColumn<T> {
  /** 列唯一标识（同时作为缺省取值键） */
  key: string
  /** 表头文案（新 API） */
  header?: ReactNode
  /** 表头文案（兼容 hub DataTable 的旧字段名，与 header 等价） */
  title?: ReactNode
  /** 单元格渲染；缺省取 record[key] 直出 */
  render?: (record: T, index: number) => ReactNode
  /** 对齐方式，默认 left */
  align?: 'left' | 'center' | 'right'
  /** 列宽（Tailwind 宽度类），可选 */
  width?: string
  /** 该列是否可排序（需 Table 传 `sortable`；只对有意义的列打开） */
  sortable?: boolean
  /** 排序取值；缺省取 `record[key]`。返回 null/undefined 的排在最后 */
  sortValue?: (record: T) => string | number | null | undefined
  /** 表头提示气泡：列名意思不显然时写一句（例：这里的「可调用」指模型能自己发起） */
  hint?: string
  /** 该列的筛选取值（缺省取 record[key]）；渲染文案与数据不一致时用它对齐 */
  filterValue?: (record: T) => string | number | null | undefined
}

export interface TableSort {
  key: string
  dir: 'asc' | 'desc'
}

export interface TableProps<T> {
  columns: TableColumn<T>[]
  dataSource: T[]
  /** 行唯一键 */
  rowKey: (record: T, index: number) => string | number
  /** 加载中：数据区显示 Loading */
  loading?: boolean
  /** 空态文案，默认「暂无数据」 */
  emptyText?: string
  className?: string
  /** 逐行附加 DOM 属性（data-* 锚点等），合到 <tr> 上 */
  rowProps?: (record: T, index: number) => Record<string, string>
  /** 列宽可拖动（table-fixed + colgroup）；宽度存 localStorage，双击手柄恢复该列默认值 */
  resizable?: boolean
  /** 列宽的 localStorage 键（**每张表一个**，互不串味） */
  colStore?: string
  /** 逐列默认宽度（px）；不传就按首列宽、其余等宽 */
  colWidths?: Record<string, number>
  /** 表格最小宽度（px）：窄屏时横向滚动，而不是把列挤成不可读 */
  minWidth?: number
  /** 是否画外层卡片边框，默认 true；嵌在已有 Card 里时传 false */
  bordered?: boolean
  /**
   * 打开表头排序（默认关闭，保持既有页面行为不变）。点表头循环：升序 → 降序 → 取消。
   * 只排**当前 dataSource**（客户端排序）；服务端分页的大表请把排序放在查询参数里。
   */
  sortable?: boolean
  /** 初始排序（受控与否都可：这里只做初始值） */
  defaultSort?: TableSort
  /**
   * 每页条数（0/不传 = 不分页）。分页在**客户端切片**，只用于"一次性拉回来的中小列表"；
   * 审计/日志这类服务端分页的表不要用它。
   */
  pageSize?: number
  /** 翻页回调（可选：外部想同步页码/埋点时用） */
  onPageChange?: (page: number) => void
  /**
   * 打开**客户端关键字筛选**（默认关闭）。对所有列的文本值做不区分大小写的包含匹配，
   * 列可用 `filterValue` 指定文案（如把枚举显示成中文）。只筛"已拉回来的数据"；
   * 服务端分页/服务端查询的大表请把条件带进请求参数。
   */
  filterable?: boolean
  /** 筛选框占位文案（默认「筛选…」） */
  filterPlaceholder?: string
  /**
   * 虚拟滚动（2026-12-05，opt-in）：行数 ≥ `virtualizeThreshold` 时只渲染可视窗口，
   * 用上下两个**占位行**撑起滚动高度 —— 仍是真正的 `<table>`（可选中/可复制/Ctrl+F
   * 命中已渲染行），不做 Canvas 重写（见 docs/ui/表格能力与演进评估.md）。
   * 只对**客户端表**有意义：服务端分页的大表（审计/日志）靠 pageSize 已只渲染一页。
   */
  virtualize?: boolean
  /** 触发虚拟滚动的行数阈值（默认 1000，低于它照常全量渲染） */
  virtualizeThreshold?: number
  /** 行高（px）：虚拟滚动按它算窗口；默认 41 = td py-3 + 正文行高 */
  rowHeight?: number
  /** 虚拟滚动视口高度（px），默认 560；表头 sticky 在顶部 */
  virtualizeHeight?: number
}

/** 首列默认宽度（px）：名字/标题列总是最需要宽的那个 */
const FIRST_COL_WIDTH = 240
/** 其余列默认宽度（px） */
const OTHER_COL_WIDTH = 160

/** 各列默认宽度：首列宽一点，其余等宽；调用方可用 colWidths 逐列覆盖 */
function defaultColWidths(keys: string[], override?: Record<string, number>): Record<string, number> {
  const out: Record<string, number> = {}
  keys.forEach((key, i) => { out[key] = i === 0 ? FIRST_COL_WIDTH : OTHER_COL_WIDTH })
  return { ...out, ...(override ?? {}) }
}

const ALIGN_CLASS: Record<NonNullable<TableColumn<never>['align']>, string> = {
  left: 'text-left',
  center: 'text-center',
  right: 'text-right',
}

export default function Table<T>({
  columns,
  dataSource,
  rowKey,
  loading = false,
  emptyText,
  className,
  rowProps,
  resizable = false,
  colStore = 'yunshu.table.cols.v1',
  colWidths,
  minWidth,
  bordered = true,
  sortable = false,
  defaultSort,
  pageSize = 0,
  onPageChange,
  filterable = false,
  filterPlaceholder,
  virtualize = false,
  virtualizeThreshold = 1000,
  rowHeight = 41,
  virtualizeHeight = 560,
}: TableProps<T>) {
  const colSpan = columns.length
  const [sort, setSort] = useState<TableSort | null>(defaultSort ?? null)
  const [page, setPage] = useState(1)
  const [query, setQuery] = useState('')

  const sorted = useMemo(() => {
    if (!sortable || !sort) return dataSource
    const column = columns.find((c) => c.key === sort.key)
    if (!column) return dataSource
    const valueOf = (record: T): string | number | null | undefined =>
      column.sortValue ? column.sortValue(record) : (record[column.key as keyof T] as unknown as string | number)
    const factor = sort.dir === 'asc' ? 1 : -1
    return [...dataSource].sort((a, b) => {
      const av = valueOf(a); const bv = valueOf(b)
      // 空值恒排最后（不因升降序翻到前面）
      if (av == null && bv == null) return 0
      if (av == null) return 1
      if (bv == null) return -1
      if (typeof av === 'number' && typeof bv === 'number') return (av - bv) * factor
      return String(av).localeCompare(String(bv), 'zh-Hans-CN') * factor
    })
  }, [columns, dataSource, sort, sortable])

  // 客户端关键字筛选：所有列的文本值拼起来做包含匹配（列可用 filterValue 对齐显示文案）
  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase()
    if (!filterable || !needle) return sorted
    return sorted.filter((record) => columns.some((col) => {
      const raw = col.filterValue
        ? col.filterValue(record)
        : (record[col.key as keyof T] as unknown as string | number | null | undefined)
      return raw != null && String(raw).toLowerCase().includes(needle)
    }))
  }, [columns, filterable, query, sorted])

  useEffect(() => { setPage(1) }, [sort, dataSource.length, pageSize, query])
  const visible = pageSize > 0 ? filtered.slice((page - 1) * pageSize, page * pageSize) : filtered

  // ── 虚拟滚动（opt-in）──────────────────────────────────────────
  // 只在"客户端表 + 行数过阈值"时生效：上下各渲染一个占位 <tr> 撑高度，中间只画窗口内行。
  // 这样表格语义（<table>/<tr>/表头 aria-sort/Ctrl+F 命中已渲染行）都不变。
  const useVirtual = virtualize && pageSize === 0 && visible.length >= virtualizeThreshold
  const OVERSCAN = 8
  const viewportRef = useRef<HTMLDivElement>(null)
  const [scrollTop, setScrollTop] = useState(0)
  useEffect(() => {
    // 数据/筛选/排序变了就回到顶部：否则窗口会停在旧索引上，看起来像"空白表"
    setScrollTop(0)
    if (viewportRef.current) viewportRef.current.scrollTop = 0
  }, [dataSource.length, query, sort, page])
  const windowStart = useVirtual ? Math.max(0, Math.floor(scrollTop / rowHeight) - OVERSCAN) : 0
  const windowSize = useVirtual ? Math.ceil(virtualizeHeight / rowHeight) + OVERSCAN * 2 : visible.length
  const windowEnd = useVirtual ? Math.min(visible.length, windowStart + windowSize) : visible.length
  const windowRows = visible.slice(windowStart, windowEnd)

  const toggleSort = (key: string) => {
    setSort((prev) => {
      if (!prev || prev.key !== key) return { key, dir: 'asc' }
      if (prev.dir === 'asc') return { key, dir: 'desc' }
      return null
    })
  }
  const { cols, startDrag, reset } = useResizableColumns(
    defaultColWidths(columns.map((c) => c.key), colWidths),
    colStore,
  )

  return (
    <div
      className={cn(
        'overflow-hidden',
        bordered && 'rounded-lg border border-border bg-card',
        className,
      )}
    >
      {filterable && (
        <div className="flex flex-wrap items-center gap-2 border-b border-border px-4 py-2">
          <Input
            size="sm"
            className="w-64"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder={filterPlaceholder ?? '筛选…'}
            aria-label="筛选表格"
          />
          {query.trim() !== '' && (
            <span className="text-caption text-muted-foreground">
              筛选后 {filtered.length} / {dataSource.length}
            </span>
          )}
        </div>
      )}
      <div
        ref={viewportRef}
        className={cn('overflow-x-auto', useVirtual && 'overflow-y-auto')}
        style={useVirtual ? { maxHeight: virtualizeHeight } : undefined}
        onScroll={useVirtual ? (event) => setScrollTop(event.currentTarget.scrollTop) : undefined}
        data-testid={useVirtual ? 'table-virtual-viewport' : undefined}
      >
        <table
          className={cn('w-full text-sm', resizable && 'table-fixed')}
          style={resizable && minWidth ? { minWidth } : undefined}
        >
          {resizable && (
            <colgroup>
              {columns.map((col) => <col key={col.key} style={{ width: cols[col.key] }} />)}
            </colgroup>
          )}
          <thead className={useVirtual ? 'sticky top-0 z-10' : undefined}>
            <tr className="border-b border-border bg-muted/50">
              {columns.map((col) => (
                <th
                  key={col.key}
                  className={cn(
                    'px-4 py-3 text-left text-xs font-medium uppercase tracking-wide text-muted-foreground',
                    ALIGN_CLASS[col.align ?? 'left'],
                  )}
                  style={col.width ? { width: col.width } : undefined}
                  aria-sort={sortable && col.sortable !== false && sort?.key === col.key
                    ? (sort.dir === 'asc' ? 'ascending' : 'descending')
                    : (sortable && col.sortable !== false ? 'none' : undefined)}
                >
                  {sortable && col.sortable !== false ? (
                    <Button
                      type="button"
                      variant="plain"
                      size="bare"
                      onClick={() => toggleSort(col.key)}
                      hint={'点击排序：升序 → 降序 → 取消' + (col.hint ? '\n' + col.hint : '')}
                      className="items-center gap-1 uppercase tracking-wide hover:text-foreground"
                    >
                      {col.header ?? col.title}
                      <span aria-hidden className="text-[10px]">{sort?.key === col.key ? (sort.dir === 'asc' ? '▲' : '▼') : '↕'}</span>
                    </Button>
                  ) : (
                    <>
                      {col.hint ? <Tooltip content={col.hint}>{col.header ?? col.title}</Tooltip> : (col.header ?? col.title)}
                    </>
                  )}
                  {resizable && <ColResizer onStart={startDrag(col.key)} onReset={() => reset(col.key)} />}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {loading ? (
              <tr>
                <td colSpan={colSpan}>
                  <Loading />
                </td>
              </tr>
            ) : visible.length === 0 ? (
              <tr>
                <td colSpan={colSpan}>
                  <Empty description={query.trim() !== '' ? '没有匹配的行（清空筛选试试）' : emptyText} />
                </td>
              </tr>
            ) : (
              <>
                {useVirtual && windowStart > 0 && (
                  <tr aria-hidden style={{ height: windowStart * rowHeight }}>
                    <td colSpan={colSpan} className="p-0" />
                  </tr>
                )}
                {windowRows.map((record, index) => {
                  // 虚拟滚动时 index 是窗口内偏移，行键/渲染要用**全量下标**
                  const absIndex = windowStart + index
                  return (
                    <tr
                      key={rowKey(record, absIndex)}
                      className="border-b border-border/60 last:border-0 hover:bg-muted/30"
                      {...(rowProps ? rowProps(record, absIndex) : {})}
                    >
                      {columns.map((col) => (
                        <td
                          key={col.key}
                          className={cn('px-4 py-3 text-foreground', ALIGN_CLASS[col.align ?? 'left'])}
                        >
                          {col.render ? col.render(record, absIndex) : String(record[col.key as keyof T])}
                        </td>
                      ))}
                    </tr>
                  )
                })}
                {useVirtual && windowEnd < visible.length && (
                  <tr aria-hidden style={{ height: (visible.length - windowEnd) * rowHeight }}>
                    <td colSpan={colSpan} className="p-0" />
                  </tr>
                )}
              </>
            )}
          </tbody>
        </table>
      </div>
      {pageSize > 0 && filtered.length > pageSize && (
        <div className="px-4">
          <Pagination
            page={page}
            pageSize={pageSize}
            total={filtered.length}
            onChange={(next) => { setPage(next); onPageChange?.(next) }}
          />
        </div>
      )}
    </div>
  )
}
