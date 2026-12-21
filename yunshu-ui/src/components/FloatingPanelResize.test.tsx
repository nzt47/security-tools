import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import FloatingPanelResize from './FloatingPanelResize'

afterEach(() => cleanup())

function setup(overrides: Partial<React.ComponentProps<typeof FloatingPanelResize>> = {}) {
  const onResize = vi.fn()
  const onResizeEnd = vi.fn()
  render(
    <FloatingPanelResize
      getStartSize={() => ({ w: 400, h: 300 })}
      minW={300}
      minH={220}
      getMaxSize={() => ({ w: 700, h: 600 })}
      onResize={onResize}
      onResizeEnd={onResizeEnd}
      ariaLabel="拖动调整随手记面板大小"
      {...overrides}
    />,
  )
  return { onResize, onResizeEnd, grip: screen.getByRole('separator', { name: '拖动调整随手记面板大小' }) }
}

describe('FloatingPanelResize', () => {
  it('按拖动位移改尺寸、夹在上限内，松手提交最后一次尺寸', () => {
    const { onResize, onResizeEnd, grip } = setup()
    fireEvent.mouseDown(grip, { button: 0, clientX: 100, clientY: 100 })
    fireEvent.mouseMove(window, { clientX: 250, clientY: 180 })
    expect(onResize).toHaveBeenLastCalledWith({ w: 550, h: 380 })
    fireEvent.mouseMove(window, { clientX: 2000, clientY: 2000 })
    expect(onResize).toHaveBeenLastCalledWith({ w: 700, h: 600 })
    fireEvent.mouseUp(window)
    expect(onResizeEnd).toHaveBeenCalledWith({ w: 700, h: 600 })
  })

  it('向左上拖不会小于最小尺寸', () => {
    const { onResize, onResizeEnd } = setup()
    fireEvent.mouseDown(screen.getByRole('separator'), { button: 0, clientX: 100, clientY: 100 })
    fireEvent.mouseMove(window, { clientX: 0, clientY: 0 })
    expect(onResize).toHaveBeenLastCalledWith({ w: 300, h: 220 })
    fireEvent.mouseUp(window)
    expect(onResizeEnd).toHaveBeenCalledWith({ w: 300, h: 220 })
  })
})
