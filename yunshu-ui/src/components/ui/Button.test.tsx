/**
 * ui/Button 单元测试
 *
 * 守三件事（都是踩过坑的）：
 * 1. 变体语义落成**特征类**（primary=实底主色 / accent=主色描边 / success-outline=成功描边 /
 *    danger-outline=危险描边 / default=中性描边 / ghost=无底）—— 页面断言用同一套特征类；
 * 2. 固定高度下标签不折行（whitespace-nowrap；§11.135 实测「前往组装台」被挤到 61px 宽折两行）；
 * 3. loading 时禁用 + 出 spinner（防重复提交）。
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, fireEvent, cleanup, act, waitFor } from '@testing-library/react'
import Button from './Button'

afterEach(cleanup)

describe('ui/Button', () => {
  it('默认是 default 变体 + md 尺寸', () => {
    render(<Button>确定</Button>)
    const b = screen.getByRole('button', { name: '确定' })
    expect(b.className).toContain('border-border')
    expect(b.className).toContain('h-9')
  })

  it.each([
    ['primary', 'bg-primary'],
    ['accent', 'text-primary'],
    ['success-outline', 'text-success'],
    ['danger', 'bg-danger'],
    ['danger-outline', 'text-danger'],
    ['ghost', 'hover:bg-muted'],
  ] as const)('variant=%s 落成特征类 %s', (variant, klass) => {
    render(<Button variant={variant}>动作</Button>)
    expect(screen.getByRole('button', { name: '动作' }).className).toContain(klass)
  })

  it('标签不折行（固定高度下折行会溢出到相邻元素）', () => {
    render(<Button>前往组装台</Button>)
    expect(screen.getByRole('button', { name: '前往组装台' }).className).toContain('whitespace-nowrap')
  })

  it('loading：禁用 + 出 spinner；点击不触发 onClick', () => {
    const onClick = vi.fn()
    const { container } = render(<Button loading onClick={onClick}>提交</Button>)
    const b = screen.getByRole('button', { name: '提交' })
    expect(b).toBeDisabled()
    expect(container.querySelector('svg')).not.toBeNull()
    fireEvent.click(b)
    expect(onClick).not.toHaveBeenCalled()
  })

  it('可操作外观：手型光标 + 不选中文本 + 轻阴影（与只读徽章一眼可分，QuickNote 5efdbaa5）', () => {
    render(<Button>执行</Button>)
    const cls = screen.getByRole('button', { name: '执行' }).className
    expect(cls).toContain('cursor-pointer')
    expect(cls).toContain('select-none')
    expect(cls).toContain('shadow-sm')
  })

  it('只读变体（ghost/plain）不加重阴影，但仍可点击', () => {
    render(<Button variant="plain">菜单项</Button>)
    const cls = screen.getByRole('button', { name: '菜单项' }).className
    expect(cls).toContain('cursor-pointer')
    expect(cls).not.toContain('shadow-sm')
  })

  it('size=xs 是 24px 档（表格行内 / 工具条用）', () => {
    render(<Button size="xs">紧凑</Button>)
    expect(screen.getByRole('button', { name: '紧凑' }).className).toContain('h-6')
  })

  it('size=toolbar 对齐右坞 Tabs xs：25px 高 / 10px 字 / 左右 6px / gap 6px', () => {
    render(<Button size="toolbar">工具条</Button>)
    const cls = screen.getByRole('button', { name: '工具条' }).className
    expect(cls).toContain('h-[25px]')
    expect(cls.split(' ')).toContain('px-1.5')
    expect(cls.split(' ')).toContain('text-micro')
    expect(cls.split(' ')).toContain('gap-1.5')
    expect(cls).not.toContain('h-7')
    expect(cls).not.toContain('text-body')
  })

  it('size=icon-toolbar 是 25×25 方形，与右坞 Tabs xs 同高', () => {
    render(<Button size="icon-toolbar" aria-label="发送">→</Button>)
    const cls = screen.getByRole('button', { name: '发送' }).className
    expect(cls).toContain('h-[25px]')
    expect(cls).toContain('w-[25px]')
  })

  it('active 态走主色（菜单触发器展开 / 多选项选中）', () => {
    render(<Button active>模式</Button>)
    const el = screen.getByRole('button', { name: '模式' })
    expect(el.className).toContain('border-primary/60')
    expect(el.className).toContain('bg-primary/10')
  })

  it('active 不改写 primary 的重视觉', () => {
    render(<Button variant="primary" active>提交</Button>)
    expect(screen.getByRole('button', { name: '提交' }).className).toContain('bg-primary ')
  })

  // ── 提示气泡（2026-12-04：每个按钮都要能说清"点了会发生什么"）────────────────

  it('默认按可见文案查词典：保存 → 说清行为而不是复述按钮名', () => {
    render(<Button>保存</Button>)
    fireEvent.focus(screen.getByRole('button', { name: '保存' }))
    const bubble = screen.getByRole('tooltip')
    expect(bubble.textContent).toContain('保存当前修改')
    expect(bubble.textContent).not.toBe('保存')
  })

  it('显式 hint 优先于词典', () => {
    render(<Button hint="只改当前这一条，不动其它">保存</Button>)
    fireEvent.focus(screen.getByRole('button', { name: '保存' }))
    expect(screen.getByRole('tooltip').textContent).toBe('只改当前这一条，不动其它')
  })

  it('历史写法 title 保留原生气泡，但不再叠自定义气泡（避免两层）', () => {
    render(<Button title="旧写法的提示">动作</Button>)
    const b = screen.getByRole('button', { name: '动作' })
    expect(b.getAttribute('title')).toBe('旧写法的提示')
    fireEvent.focus(b)
    expect(screen.queryByRole('tooltip')).toBeNull()
  })

  it('显式 hint 会顶掉原生 title（一个按钮只出一种气泡）', () => {
    render(<Button hint="新气泡" title="旧原生">动作</Button>)
    const b = screen.getByRole('button', { name: '动作' })
    expect(b.getAttribute('title')).toBeNull()
    fireEvent.focus(b)
    expect(screen.getByRole('tooltip').textContent).toBe('新气泡')
  })

  it('词典没有的自定义文案也兜底出提示（不会出现"点了不知道会怎样"的按钮）', () => {
    render(<Button>把三份周报合成一份</Button>)
    fireEvent.focus(screen.getByRole('button', { name: '把三份周报合成一份' }))
    expect(screen.getByRole('tooltip').textContent).toContain('把三份周报合成一份')
  })

  it('图标按钮（无可见文案）优先用 aria-label 查词典，命中时给具体说明而不是泛泛的“点击执行”', () => {
    render(<Button aria-label="导出全部资产">→</Button>)
    fireEvent.focus(screen.getByRole('button', { name: '导出全部资产' }))
    const bubble = screen.getByRole('tooltip')
    expect(bubble.textContent).toContain('把 prompts/memory 等全部资产导出成 JSON 下载')
    expect(bubble.textContent).not.toContain('点击执行')
  })

  it('禁用按钮同样有提示（能解释为什么点不了）', () => {
    render(<Button disabled>删除</Button>)
    fireEvent.focus(screen.getByRole('button', { name: '删除' }))
    expect(screen.getByRole('tooltip').textContent).toContain('不可撤销')
  })

  // 【2027-01-02】Owner：云枢其他按钮也要有进行中状态和防连点锁。
  // 原语统一接管「onClick 返回 Promise」：立即禁用 + spinner + aria-busy；同步 ref 锁挡同 tick 连点。
  it('onClick 返回 Promise：立即进入进行中状态，连点只触发一次，完成后恢复', async () => {
    let resolve!: () => void
    const onClick = vi.fn(() => new Promise<void>((r) => { resolve = r }))
    const { container } = render(<Button onClick={onClick}>提交</Button>)
    const b = screen.getByRole('button', { name: '提交' })
    fireEvent.click(b)
    expect(onClick).toHaveBeenCalledTimes(1)
    expect(b).toBeDisabled()
    expect(b).toHaveAttribute('aria-busy', 'true')
    expect(b).toHaveAttribute('data-busy', 'true')
    expect(container.querySelector('svg')).not.toBeNull()
    fireEvent.click(b)
    fireEvent.click(b)
    expect(onClick).toHaveBeenCalledTimes(1)
    await act(async () => { resolve() })
    await waitFor(() => expect(b).not.toBeDisabled())
    expect(b).not.toHaveAttribute('data-busy')
    fireEvent.click(b)
    expect(onClick).toHaveBeenCalledTimes(2)
  })

  it('同步 onClick 不产生进行中状态（不改变原行为）', () => {
    const onClick = vi.fn()
    render(<Button onClick={onClick}>切换</Button>)
    const b = screen.getByRole('button', { name: '切换' })
    fireEvent.click(b)
    expect(onClick).toHaveBeenCalledTimes(1)
    expect(b).not.toBeDisabled()
    expect(b).not.toHaveAttribute('aria-busy')
  })

  it('返回的 Promise 被拒绝：记录错误并解锁，不永久卡在 busy', async () => {
    const spy = vi.spyOn(console, 'error').mockImplementation(() => {})
    let reject!: (err: unknown) => void
    const onClick = vi.fn(() => new Promise<void>((_, rej) => { reject = rej }))
    render(<Button onClick={onClick}>保存</Button>)
    const b = screen.getByRole('button', { name: '保存' })
    fireEvent.click(b)
    expect(b).toBeDisabled()
    await act(async () => { reject(new Error('boom')) })
    expect(b).not.toBeDisabled()
    expect(spy).toHaveBeenCalled()
    spy.mockRestore()
    fireEvent.click(b)
    expect(onClick).toHaveBeenCalledTimes(2)
  })
})
