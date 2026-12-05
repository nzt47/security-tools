/**
 * Table 单元测试
 * - 列头 / 单元格渲染（缺省取值 + 自定义 render）
 * - loading 显示加载态；空数据显示空态
 */
import { describe, it, expect, afterEach, vi } from 'vitest'
import { render, screen, cleanup, fireEvent } from '@testing-library/react'
import Table, { type TableColumn } from './Table'
import { COL_RESIZER_LABEL } from '../ColResizer'

afterEach(cleanup)

interface Row {
  name: string
  /** 可选：空值排序用例要造"没有这一列"的行 */
  age?: number
  role?: string
}

const columns: TableColumn<Row>[] = [
  { key: 'name', header: '名称' },
  { key: 'age', header: '年龄', align: 'center' },
  { key: 'role', header: '角色', render: (r) => r.role ?? '—' },
]

describe('Table · 虚拟滚动（opt-in，2026-12-05）', () => {
  const rows = (n: number): Row[] =>
    Array.from({ length: n }, (_, i) => ({ name: 'row-' + String(i).padStart(4, '0'), age: i % 90 }))

  it('不传 virtualize 时 2000 行仍全部渲染（默认行为不变）', () => {
    render(<Table columns={columns} dataSource={rows(2000)} rowKey={(r) => r.name} />)
    expect(screen.getAllByRole('row')).toHaveLength(2001) // 1 表头 + 2000 行
  })

  it('低于阈值（999 行）不启用窗口化', () => {
    render(<Table columns={columns} dataSource={rows(999)} rowKey={(r) => r.name} virtualize />)
    expect(screen.getAllByRole('row')).toHaveLength(1000)
  })

  it('2000 行只渲染一个窗口，且首行可见', () => {
    render(<Table columns={columns} dataSource={rows(2000)} rowKey={(r) => r.name} virtualize />)
    const bodyRows = screen.getAllByRole('row').slice(1)
    expect(bodyRows.length).toBeLessThan(40)
    expect(screen.getByText('row-0000')).toBeInTheDocument()
    expect(screen.queryByText('row-1999')).toBeNull()
  })

  it('滚动后窗口跟着移动，末行出现、首行消失', () => {
    render(<Table columns={columns} dataSource={rows(2000)} rowKey={(r) => r.name} virtualize />)
    const viewport = screen.getByTestId('table-virtual-viewport')
    // 2000 行 × 41px，滚动到最底部
    Object.defineProperty(viewport, 'scrollTop', { value: 2000 * 41, configurable: true })
    fireEvent.scroll(viewport)
    expect(screen.getByText('row-1999')).toBeInTheDocument()
    expect(screen.queryByText('row-0000')).toBeNull()
  })

  it('占位行撑起滚动高度（虚拟表仍保留真实 <table> 语义）', () => {
    render(<Table columns={columns} dataSource={rows(2000)} rowKey={(r) => r.name} virtualize />)
    expect(document.querySelector('table')).not.toBeNull()
    expect(document.querySelector('thead')?.className).toContain('sticky')
    const spacers = document.querySelectorAll('tr[aria-hidden="true"]')
    expect(spacers.length).toBeGreaterThan(0)
  })
})
describe('Table', () => {
  it('渲染列头与数据行（缺省取值 + 自定义 render）', () => {
    render(
      <Table
        columns={columns}
        dataSource={[{ name: '张三', age: 30, role: 'admin' }]}
        rowKey={(r) => r.name}
      />,
    )
    expect(screen.getByText('名称')).toBeInTheDocument()
    expect(screen.getByText('年龄')).toBeInTheDocument()
    expect(screen.getByText('张三')).toBeInTheDocument()
    expect(screen.getByText('30')).toBeInTheDocument()
    expect(screen.getByText('admin')).toBeInTheDocument()
  })

  it('render 未提供时缺省回退文案', () => {
    render(
      <Table
        columns={columns}
        dataSource={[{ name: '李四', age: 25 }]}
        rowKey={(r) => r.name}
      />,
    )
    expect(screen.getByText('—')).toBeInTheDocument()
  })

  it('loading 时数据区显示加载态', () => {
    const { container } = render(
      <Table columns={columns} dataSource={[]} loading rowKey={(r) => r.name} />,
    )
    expect(container.querySelector('.animate-spin')).not.toBeNull()
    expect(screen.queryByText('暂无数据')).toBeNull()
  })

  it('空数据且非 loading 时显示空态文案', () => {
    render(<Table columns={columns} dataSource={[]} rowKey={(r) => r.name} />)
    expect(screen.getByText('暂无数据')).toBeInTheDocument()
  })

  it('支持自定义空态文案', () => {
    render(
      <Table
        columns={columns}
        dataSource={[]}
        rowKey={(r) => r.name}
        emptyText="没有匹配的用户"
      />,
    )
    expect(screen.getByText('没有匹配的用户')).toBeInTheDocument()
  })

  it('columns.title 与 header 等价（兼容 hub DataTable 的旧字段名）', () => {
    render(
      <Table
        columns={[{ key: 'name', title: '标题别名' }]}
        dataSource={[{ name: '张三' }]}
        rowKey={(r) => r.name}
      />,
    )
    expect(screen.getByText('标题别名')).toBeInTheDocument()
  })

  it('rowProps 只合到命中的数据行（深链锚点）', () => {
    const { container } = render(
      <Table
        columns={columns}
        dataSource={[{ name: '张三', age: 30 }, { name: '李四', age: 25 }]}
        rowKey={(r) => r.name}
        rowProps={(r) => (r.name === '李四' ? { 'data-focus-row': r.name } : {})}
      />,
    )
    expect(container.querySelector('[data-focus-row="李四"]')).not.toBeNull()
    expect(container.querySelector('[data-focus-row="张三"]')).toBeNull()
  })

  it('resizable：colgroup 宽度 / colWidths 覆盖 / 拖动手柄', () => {
    render(
      <Table
        columns={columns}
        dataSource={[{ name: '张三', age: 30, role: 'admin' }]}
        rowKey={(r) => r.name}
        resizable
        colStore="t.cols.test"
        colWidths={{ age: 90 }}
      />,
    )
    const cols = Array.from(document.querySelectorAll('col'))
    expect(cols).toHaveLength(3)
    expect(cols[0].style.width).toBe('240px')
    expect(cols[1].style.width).toBe('90px')
    expect(screen.getAllByRole('separator', { name: COL_RESIZER_LABEL })).toHaveLength(3)
  })

  it('resizable：拖动后宽度落 localStorage（松手才写）', () => {
    localStorage.removeItem('t.cols.drag')
    render(
      <Table
        columns={columns}
        dataSource={[{ name: '张三', age: 30, role: 'admin' }]}
        rowKey={(r) => r.name}
        resizable
        colStore="t.cols.drag"
      />,
    )
    const handle = screen.getAllByRole('separator', { name: COL_RESIZER_LABEL })[0]
    fireEvent.mouseDown(handle, { clientX: 100 })
    expect(localStorage.getItem('t.cols.drag')).toBeNull()
    fireEvent.mouseMove(window, { clientX: 140 })
    fireEvent.mouseUp(window)
    expect(JSON.parse(localStorage.getItem('t.cols.drag') ?? '{}').name).toBe(280)
    localStorage.removeItem('t.cols.drag')
  })
})

describe('Table · 排序与分页（2026-12-04）', () => {
  const rows: Row[] = [
    { name: '张三', age: 30 },
    { name: '李四', age: 25 },
    { name: '王五', age: 35 },
  ]
  const sortCols: TableColumn<Row>[] = [
    { key: 'name', header: '名称' },
    { key: 'age', header: '年龄' },
  ]
  const bodyRows = () => screen.getAllByRole('row').slice(1).map((r) => r.textContent ?? '')

  it('默认不排序：表头不是按钮，也没有排序指示（既有页面行为不变）', () => {
    render(<Table columns={sortCols} dataSource={rows} rowKey={(r) => r.name} />)
    expect(screen.queryByRole('button', { name: '名称' })).toBeNull()
    expect(document.querySelector('th[aria-sort]')).toBeNull()
  })

  it('打开排序：点表头 升序 → 降序 → 取消，aria-sort 同步', () => {
    render(<Table columns={sortCols} dataSource={rows} rowKey={(r) => r.name} sortable />)
    const ageHeader = screen.getByRole('button', { name: /年龄/ })
    // 行文本是「名称 + 年龄」，按年龄升序后名字顺序应为 李四(25) / 张三(30) / 王五(35)
    fireEvent.click(ageHeader)
    expect(bodyRows().map((t) => t.slice(0, 2))).toEqual(['李四', '张三', '王五'])
    expect(document.querySelector('th[aria-sort="ascending"]')).not.toBeNull()

    fireEvent.click(ageHeader)
    expect(bodyRows().map((t) => t.slice(0, 2))).toEqual(['王五', '张三', '李四'])
    expect(document.querySelector('th[aria-sort="descending"]')).not.toBeNull()

    fireEvent.click(ageHeader)
    expect(bodyRows().map((t) => t.slice(0, 2))).toEqual(['张三', '李四', '王五'])
    expect(document.querySelector('th[aria-sort="ascending"]')).toBeNull()
  })

  it('空值恒排最后（升/降序都不把 — 顶到前面）', () => {
    const withNull: Row[] = [...rows, { name: '赵六' }]
    render(<Table columns={sortCols} dataSource={withNull} rowKey={(r) => r.name} sortable />)
    const ageHeader = screen.getByRole('button', { name: /年龄/ })
    fireEvent.click(ageHeader)
    expect(bodyRows().at(-1)).toContain('赵六')
    fireEvent.click(ageHeader)
    expect(bodyRows().at(-1)).toContain('赵六')
  })

  it('pageSize：只渲染当前页，Pagination 显示总数并回传页码', () => {
    const onPageChange = vi.fn()
    render(
      <Table
        columns={sortCols}
        dataSource={rows}
        rowKey={(r) => r.name}
        pageSize={2}
        onPageChange={onPageChange}
      />,
    )
    expect(bodyRows()).toHaveLength(2)
    expect(screen.getByText('共 3 条')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '下一页' }))
    expect(bodyRows()).toHaveLength(1)
    expect(onPageChange).toHaveBeenCalledWith(2)
  })

  it('pageSize 大于总数时不出分页条', () => {
    render(<Table columns={sortCols} dataSource={rows} rowKey={(r) => r.name} pageSize={10} />)
    expect(screen.queryByText(/共 \d+ 条/)).toBeNull()
  })
})

describe('Table · 关键字筛选（2026-12-05）', () => {
  const rows: Row[] = [
    { name: '张三', age: 30, role: 'admin' },
    { name: '李四', age: 25, role: 'viewer' },
    { name: '王五', age: 35, role: 'admin' },
  ]
  const cols: TableColumn<Row>[] = [
    { key: 'name', header: '名称' },
    { key: 'age', header: '年龄' },
    { key: 'role', header: '角色' },
  ]

  it('输入关键字只留命中行，并显示「筛选后 x / 总数」；清空恢复', () => {
    render(<Table columns={cols} dataSource={rows} rowKey={(r) => r.name} filterable />)
    const input = screen.getByLabelText('筛选表格')
    fireEvent.change(input, { target: { value: '李' } })
    expect(screen.getByText('李四')).toBeInTheDocument()
    expect(screen.queryByText('张三')).toBeNull()
    expect(screen.getByText('筛选后 1 / 3')).toBeInTheDocument()

    fireEvent.change(input, { target: { value: '' } })
    expect(screen.getByText('张三')).toBeInTheDocument()
    expect(screen.queryByText(/筛选后/)).toBeNull()
  })

  it('无命中时给可操作的空态（不是骗人的"暂无数据"）', () => {
    render(<Table columns={cols} dataSource={rows} rowKey={(r) => r.name} filterable />)
    fireEvent.change(screen.getByLabelText('筛选表格'), { target: { value: '不存在' } })
    expect(screen.getByText('没有匹配的行（清空筛选试试）')).toBeInTheDocument()
  })

  it('column.filterValue 可让筛选取值对齐显示文案（而不是原始枚举）', () => {
    const cols2: TableColumn<Row>[] = [
      { key: 'name', header: '名称' },
      { key: 'role', header: '角色', filterValue: (r) => (r.role === 'admin' ? '管理员' : '只读') },
    ]
    render(<Table columns={cols2} dataSource={rows} rowKey={(r) => r.name} filterable />)
    fireEvent.change(screen.getByLabelText('筛选表格'), { target: { value: '管理员' } })
    expect(screen.getByText('张三')).toBeInTheDocument()
    expect(screen.getByText('王五')).toBeInTheDocument()
    expect(screen.queryByText('李四')).toBeNull()
  })

  it('筛选与分页叠加：总数按筛选后算', () => {
    render(
      <Table columns={cols} dataSource={rows} rowKey={(r) => r.name}
        filterable pageSize={1} />,
    )
    fireEvent.change(screen.getByLabelText('筛选表格'), { target: { value: 'admin' } })
    expect(screen.getByText('共 2 条')).toBeInTheDocument()
    expect(screen.getByText('1 / 2')).toBeInTheDocument()
  })
})


