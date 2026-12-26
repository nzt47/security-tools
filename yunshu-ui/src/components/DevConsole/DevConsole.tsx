/**
 * DevConsole 浮层容器
 *
 * 功能：
* - 右上角可拖动 FAB 图标，点击唤起/收起浮层
 * - 面板贴着 FAB 出现并随 FAB 拖动一起移动（定位规则见 @/lib/floatingPanel）
 * - Tab 切换：网络 / 错误 / 性能
 * - 通过 React Portal 挂载到 body，不侵入业务布局
 * - FAB badge 显示错误数（红色高亮）
 *
 * 异常处理：组件内部所有错误边界兜底，确保不影响业务页面渲染。
 *
 * 状态同步机制说明：暂停状态由 store 集中管理，FAB 与面板共用同一 store 实例，
 * 保证 UI 与数据状态绝对同步。
 */

import React, { useState, useEffect, useLayoutEffect, useRef, useCallback } from 'react';
import { createPortal } from 'react-dom';
import { useDevConsoleStore } from './store';
import { isObservabilityEnabled, trackEvent, TrackEventName } from '@/config/observability';
import NetworkPanel from './NetworkPanel';
import ErrorPanel from './ErrorPanel';
import PerformancePanel from './PerformancePanel';
import './DevConsole.css';
import { Button } from '@/components/ui';
import { placePanelNearFab, clampFabPosition, loadPanelSize, savePanelSize, clampPanelSize } from '@/lib/floatingPanel';
import FloatingPanelResize from '@/components/FloatingPanelResize';

const FAB_SIZE = 40;
const SIZE_KEY = 'yunshu.devconsole.panelSize.v1';
const MIN_PANEL = { w: 420, h: 240 };

/** Tab 描述符（支持外部注入额外 Tab，如 StateInspector） */
export interface TabDescriptor {
  /** 唯一 key */
  key: string;
  /** 显示名称 */
  label: string;
  /** 计数（显示在 label 右侧） */
  count?: number;
  /** 计数是否高亮为错误色 */
  countError?: boolean;
  /** 渲染该 Tab 内容的函数 */
  render: () => React.ReactNode;
}

interface DevConsoleProps {
  /** 初始是否展开 */
  defaultOpen?: boolean;
  /** 额外注入的 Tab（用于组合 StateInspector 等面板） */
  extraTabs?: TabDescriptor[];
}

const DevConsole: React.FC<DevConsoleProps> = ({
  defaultOpen = false,
  extraTabs = [],
}) => {
  const [open, setOpen] = useState(defaultOpen);
  const [activeTab, setActiveTab] = useState<string>('network');

  // 拖动状态
  const [fabPos, setFabPos] = useState<{ x: number; y: number }>({
    x: -1, // -1 表示未拖动过，使用默认 right 定位
    y: -1,
  });
  // 面板位置（跟随 FAB：按钮拖动后已打开的面板一起走）；null = 还没量到尺寸，先隐藏
  const [panelPos, setPanelPos] = useState<{ left: number; top: number } | null>(null);
  const [winSize, setWinSize] = useState(() => ({ w: window.innerWidth, h: window.innerHeight }));
  const [panelSize, setPanelSize] = useState<{ w: number; h: number } | null>(() => loadPanelSize(SIZE_KEY));
  const panelRef = useRef<HTMLDivElement | null>(null);
  // 上一次贴按钮定位的 key（按钮位置 + 视口）：手动调过尺寸后，网络/错误计数变化不再重排面板
  const lastPlacement = useRef('');
  // 上一次定位时的按钮位置 + 视口：按钮被拖动时面板整块平移（不跳回对齐）
  const prevFab = useRef<{ x: number; y: number; w: number; h: number } | null>(null);
  // 用户拖过右下角手柄后记住尺寸（默认仍 720 宽、最高 70vh）
  const effectiveSize = panelSize ? clampPanelSize(panelSize, winSize, MIN_PANEL) : null;
  const dragState = useRef<{
    dragging: boolean;
    moved: boolean;
    startX: number;
    startY: number;
    origX: number;
    origY: number;
  }>({ dragging: false, moved: false, startX: 0, startY: 0, origX: 0, origY: 0 });

  const networkCount = useDevConsoleStore((s) => s.networkRecords.length);
  const errorCount = useDevConsoleStore((s) => s.errorRecords.length);
  const perfCount = useDevConsoleStore((s) => s.perfRecords.length);
  const paused = useDevConsoleStore((s) => s.paused);
  const togglePause = useDevConsoleStore((s) => s.togglePause);

  // ─── 拖动逻辑 ───
  const handleFabMouseDown = useCallback(
    (e: React.MouseEvent) => {
      // 仅左键触发拖动
      if (e.button !== 0) return;
      const startX = e.clientX;
      const startY = e.clientY;
      const origX = fabPos.x < 0 ? window.innerWidth - 56 : fabPos.x;
      const origY = fabPos.y < 0 ? 16 : fabPos.y;
      dragState.current = {
        dragging: true,
        moved: false,
        startX,
        startY,
        origX,
        origY,
      };
    },
    [fabPos]
  );

  useEffect(() => {
    const handleMouseMove = (e: MouseEvent) => {
      if (!dragState.current.dragging) return;
      const dx = e.clientX - dragState.current.startX;
      const dy = e.clientY - dragState.current.startY;
      if (Math.abs(dx) > 3 || Math.abs(dy) > 3) {
        dragState.current.moved = true;
      }
      const newX = Math.max(
        8,
        Math.min(window.innerWidth - 48, dragState.current.origX + dx)
      );
      const newY = Math.max(
        8,
        Math.min(window.innerHeight - 48, dragState.current.origY + dy)
      );
      setFabPos({ x: newX, y: newY });
    };

    const handleMouseUp = () => {
      if (dragState.current.dragging) {
        // 未移动则视为点击 → 切换展开
        if (!dragState.current.moved) {
          setOpen((prev) => {
            const nextOpen = !prev;
            // 埋点：DevConsole 唤起（D5 指标，单次<1ms，失败静默）
            if (nextOpen) {
              trackEvent(TrackEventName.DEVCONSOLE_OPEN, {
                module: 'dev',
                success: true,
              });
            }
            return nextOpen;
          });
        }
        dragState.current.dragging = false;
      }
    };

    window.addEventListener('mousemove', handleMouseMove);
    window.addEventListener('mouseup', handleMouseUp);
    return () => {
      window.removeEventListener('mousemove', handleMouseMove);
      window.removeEventListener('mouseup', handleMouseUp);
    };
  }, []);

  // 窗口尺寸变化：按钮夹回视口 + 面板重新贴按钮
  useEffect(() => {
    const onResize = () => {
      const size = { w: window.innerWidth, h: window.innerHeight };
      setWinSize(size);
      setFabPos((p) => (p.x < 0 ? p : clampFabPosition(p.x, p.y, FAB_SIZE, size)));
    };
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);

  // 面板贴着按钮（顶栏按钮默认在右上角 → 面板在下方、右缘对齐，与原 top 64 / right 16 等价）
  useLayoutEffect(() => {
    if (!open) { lastPlacement.current = ''; prevFab.current = null; return; }
    const el = panelRef.current;
    if (!el) return;
    const fabX = fabPos.x < 0 ? window.innerWidth - 16 - FAB_SIZE : fabPos.x;
    const fabY = fabPos.x < 0 ? 16 : fabPos.y;
    const key = `${fabX},${fabY}|${winSize.w},${winSize.h}`;
    // 拖过右下角手柄（显式尺寸）后不因采集计数变化重排面板；重开 / 拖按钮 / 窗口变化才重排
    if (panelSize && lastPlacement.current === key) return;
    const prev = prevFab.current;
    // 按钮被拖动（视口没变）：面板整块跟手平移（不改左右对齐，不跳）
    if (prev && prev.w === winSize.w && prev.h === winSize.h && (prev.x !== fabX || prev.y !== fabY)) {
      const dx = fabX - prev.x;
      const dy = fabY - prev.y;
      const w = el.offsetWidth || Math.min(720, window.innerWidth - 32);
      const h = el.offsetHeight || 360;
      setPanelPos((cur) => (cur ? {
        left: Math.max(8, Math.min(window.innerWidth - w - 8, cur.left + dx)),
        top: Math.max(8, Math.min(window.innerHeight - h - 8, cur.top + dy)),
      } : cur));
      prevFab.current = { x: fabX, y: fabY, w: winSize.w, h: winSize.h };
      lastPlacement.current = key;
      return;
    }
    const fab = fabPos.x < 0
      ? { x: window.innerWidth - 16 - FAB_SIZE, y: 16, w: FAB_SIZE, h: FAB_SIZE }
      : { x: fabPos.x, y: fabPos.y, w: FAB_SIZE, h: FAB_SIZE };
    const pos = placePanelNearFab({
      fab,
      panel: {
        w: el.offsetWidth || Math.min(720, window.innerWidth - 32),
        h: el.offsetHeight || 360,
      },
      viewport: { w: window.innerWidth, h: window.innerHeight },
    });
    setPanelPos(pos);
    prevFab.current = { x: fabX, y: fabY, w: winSize.w, h: winSize.h };
    lastPlacement.current = key;
  }, [open, fabPos, activeTab, networkCount, errorCount, perfCount, winSize, panelSize]);

  // ─── 错误边界：捕获子组件渲染异常，避免白屏 ───
  if (!isObservabilityEnabled()) return null;

  const fabStyle: React.CSSProperties =
    fabPos.x < 0
      ? {} // 使用 CSS 默认 right 定位
      : { left: fabPos.x, top: fabPos.y, right: 'auto' };

  return createPortal(
    <ErrorBoundary fallback={null}>
      <div className="devconsole-root">
        {/* 唤起图标 */}
        <div
          className="devconsole-fab"
          style={fabStyle}
          onMouseDown={handleFabMouseDown}
          title="云枢 DevConsole（拖动移动 / 点击展开）"
          role="button"
          tabIndex={0}
        >
          🐛
          {errorCount > 0 && !open && (
            <span className="devconsole-fab-badge">{errorCount}</span>
          )}
        </div>

        {/* 浮层面板 */}
        {open && (
          <div
            ref={panelRef}
            className="devconsole-panel"
            role="dialog" aria-label="DevConsole"
            style={{
              left: panelPos?.left,
              top: panelPos?.top,
              right: 'auto',
              width: effectiveSize?.w,
              height: effectiveSize?.h,
              maxWidth: effectiveSize ? 'none' : undefined,
              maxHeight: effectiveSize ? 'none' : undefined,
              visibility: panelPos ? 'visible' : 'hidden',
            }}
          >
            {/* 头部 Tab 栏 */}
            <div className="devconsole-header">
              <div className="devconsole-tabs">
                <Button variant="plain" size="bare"
                  type="button"
                  className={`devconsole-tab ${
                    activeTab === 'network' ? 'active' : ''
                  }`}
                  onClick={() => setActiveTab('network')}
                  hint="切到网络请求调试面板；只读，不影响业务数据"
                >
                  网络
                  <span className="devconsole-tab-count">{networkCount}</span>
                </Button>
                <Button variant="plain" size="bare"
                  type="button"
                  className={`devconsole-tab ${
                    activeTab === 'error' ? 'active' : ''
                  }`}
                  onClick={() => setActiveTab('error')}
                  hint="切到错误记录调试面板；只读，不修复错误"
                >
                  错误
                  <span
                    className={`devconsole-tab-count ${
                      errorCount > 0 ? 'error' : ''
                    }`}
                  >
                    {errorCount}
                  </span>
                </Button>
                <Button variant="plain" size="bare"
                  type="button"
                  className={`devconsole-tab ${
                    activeTab === 'performance' ? 'active' : ''
                  }`}
                  onClick={() => setActiveTab('performance')}
                  hint="切到性能记录调试面板；只读"
                >
                  性能
                  <span className="devconsole-tab-count">{perfCount}</span>
                </Button>
                {extraTabs.map((tab) => (
                  <Button variant="plain" size="bare"
                    key={tab.key}
                    type="button"
                    className={`devconsole-tab ${
                      activeTab === tab.key ? 'active' : ''
                    }`}
                    onClick={() => setActiveTab(tab.key)}
                    hint={'切到「' + tab.label + '」调试面板；只读'}
                  >
                    {tab.label}
                    {tab.count !== undefined && (
                      <span
                        className={`devconsole-tab-count ${
                          tab.countError ? 'error' : ''
                        }`}
                      >
                        {tab.count}
                      </span>
                    )}
                  </Button>
                ))}
              </div>
              <div className="devconsole-actions">
                <Button aria-label={paused ? '恢复采集' : '暂停采集'} variant="plain" size="bare"
                  type="button"
                  className={`devconsole-btn warning ${paused ? 'active' : ''}`}
                  onClick={togglePause}
                  hint= {paused ? '恢复采集' : '暂停采集'}
                >
                  {paused ? '▶ 恢复' : '⏸ 暂停'}
                </Button>
                <Button
                  type="button"
                  variant="default" size="xs"
                  onClick={() => setOpen(false)}
                  aria-label="收起" hint="收起"
                >
                  ✕
                </Button>
              </div>
            </div>

            {/* 面板内容 */}
            <ErrorBoundary fallback={<div className="devconsole-empty">面板渲染异常</div>}>
              {activeTab === 'network' && <NetworkPanel />}
              {activeTab === 'error' && <ErrorPanel />}
              {activeTab === 'performance' && <PerformancePanel />}
              {extraTabs.map(
                (tab) =>
                  activeTab === tab.key && (
                    <React.Fragment key={tab.key}>
                      {tab.render()}
                    </React.Fragment>
                  )
              )}
            </ErrorBoundary>
            <FloatingPanelResize
              getStartSize={() => ({
                w: panelRef.current?.offsetWidth || effectiveSize?.w || 720,
                h: panelRef.current?.offsetHeight || effectiveSize?.h || 360,
              })}
              minW={MIN_PANEL.w}
              minH={MIN_PANEL.h}
              getMaxSize={() => {
                const r = panelRef.current?.getBoundingClientRect();
                return {
                  w: Math.max(MIN_PANEL.w, window.innerWidth - 8 - (r?.left ?? 8)),
                  h: Math.max(MIN_PANEL.h, window.innerHeight - 8 - (r?.top ?? 8)),
                };
              }}
              onResize={(s) => setPanelSize(s)}
              onResizeEnd={(s) => { setPanelSize(s); savePanelSize(SIZE_KEY, s); }}
              ariaLabel="拖动调整调试台面板大小"
            />
          </div>
        )}
      </div>
    </ErrorBoundary>,
    document.body
  );
};

// ─── 轻量错误边界（class 组件，React 要求） ─────────────────────────────

interface ErrorBoundaryProps {
  children: React.ReactNode;
  fallback: React.ReactNode;
}
interface ErrorBoundaryState {
  hasError: boolean;
}

class ErrorBoundary extends React.Component<
  ErrorBoundaryProps,
  ErrorBoundaryState
> {
  constructor(props: ErrorBoundaryProps) {
    super(props);
    this.state = { hasError: false };
  }

  static getDerivedStateFromError(): ErrorBoundaryState {
    return { hasError: true };
  }

  componentDidCatch(error: Error, info: React.ErrorInfo): void {
    // DevConsole 内部错误仅记录，不影响业务页面
    console.error('[DevConsole] 面板渲染异常:', error, info);
  }

  render(): React.ReactNode {
    if (this.state.hasError) return this.props.fallback;
    return this.props.children;
  }
}

export default DevConsole;
