#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""上下文成本复核（只读）：最近会话的 token / 前缀缓存 / 费用 + 云枢与 DSH 的窗口归一对照。

口径（2027-01-02）：
  · 压缩/换会话的阈值必须是**窗口占比**（云枢 W−O−C−S；DSH 的 W−输出预留−余量），
    不能拿两个引擎的绝对 token 数直接比（云枢当前生效窗口 65536，DSH 1000000）；
  · 是否换会话按**token 费用**衡量：热前缀缓存命中价约为未命中价 1/50，
    低占用时换会话会丢掉热缓存并重付一次未命中价 —— 因此污染/边界类信号也要达到最低窗口占比；
  · 本脚本只读 data/sessions/*/llm_usage.jsonl、data/agent_lines 与 DSH profile，不写任何文件。

用法：python scripts/audit/context_cost_review.py [--sessions 20] [--json]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def _dsh_window():
    p = (Path(os.environ.get('USERPROFILE') or str(Path.home()))
         / '.dsh' / 'profiles' / 'desktop' / 'cordis.patch.yml')
    try:
        hits = re.findall(r'contextWindow:\s*(\d+)', p.read_text(encoding='utf-8', errors='replace'))
    except OSError:
        return 1000000, 'default(1,000,000；未读到 profile)'
    if not hits:
        return 1000000, 'default(1,000,000；profile 无 contextWindow)'
    return max(int(h) for h in hits), str(p)


def _yunshu_window():
    try:
        from config import MEMORY_TOKEN_LIMIT_DEFAULT
        from agent.lines.context_window import resolve_window
        return resolve_window(None, MEMORY_TOKEN_LIMIT_DEFAULT)
    except Exception as exc:  # noqa: BLE001
        return 0, 'unavailable:%s' % type(exc).__name__


def _recent_stats(limit: int):
    from agent import session_usage as su
    base = Path(su.DEFAULT_SESSIONS_DIR)
    rows = []
    if not base.is_dir():
        return rows
    items = []
    for d in base.iterdir():
        up = d / su.USAGE_FILE_NAME
        try:
            st = up.stat()
        except OSError:
            continue
        items.append((st.st_mtime_ns, d.name, st.st_size))
    items.sort(reverse=True)
    for _, sid, size in items[:limit]:
        try:
            st = su.session_stats(sid)
        except Exception:
            st = None
        if not st or not st.get('total'):
            continue
        rows.append({
            'session_id': sid, 'usage_bytes': size, 'calls': st.get('total'),
            'prompt_tokens': st.get('total_request_tokens'),
            'completion_tokens': st.get('total_response_tokens'),
            'cache_hit_tokens': st.get('cache_hit_tokens'),
            'cache_miss_tokens': st.get('cache_miss_tokens'),
            'cache_hit_ratio': st.get('cache_hit_ratio'),
            'cost_cents': st.get('cost_cents'), 'cost_currency': st.get('cost_currency'),
        })
    return rows


def build_report(sessions: int = 20) -> dict:
    from agent.context import window_policy as wp
    from agent.model_router.cost_tracker import cny_prices
    yw, ysrc = _yunshu_window()
    dw, dsrc = _dsh_window()
    pol = wp.derive_policy(yw, 16384) if yw else {}
    y_ratio = lambda k: (round(pol.get(k, 0) / yw * 100, 1) if yw else None)
    dsh_trigger = max(0, dw - 256000 - 65536) if dw else 0
    rows = _recent_stats(sessions)
    price = cny_prices('deepseek-flash') or {}
    peak = price.get('peak') or {}
    hit_p = float(peak.get('input_hit') or 0)
    miss_p = float(peak.get('input_miss') or 0)
    out_p = float(peak.get('output') or 0)
    hit_total = sum(int(r.get('cache_hit_tokens') or 0) for r in rows)
    miss_total = sum(int(r.get('cache_miss_tokens') or 0) for r in rows)
    prompt_total = sum(int(r.get('prompt_tokens') or 0) for r in rows)
    comp_total = sum(int(r.get('completion_tokens') or 0) for r in rows)
    ratio = round(hit_total / (hit_total + miss_total), 4) if (hit_total + miss_total) else None
    # 若这些命中 token 全按未命中价计费，会多花的钱（元）
    extra_yuan = round(hit_total / 1000.0 * max(0.0, miss_p - hit_p), 4)
    model_cost_yuan = round((hit_total * hit_p + miss_total * miss_p + comp_total * out_p) / 1000.0, 4)
    return {
        'sessions': rows,
        'totals': {
            'sessions': len(rows), 'calls': sum(int(r.get('calls') or 0) for r in rows),
            'prompt_tokens': prompt_total, 'completion_tokens': comp_total,
            'cache_hit_tokens': hit_total, 'cache_miss_tokens': miss_total,
            'cache_hit_ratio': ratio, 'peak_price_cny_per_1k': peak,
            'model_cost_yuan': model_cost_yuan, 'cache_saving_yuan': extra_yuan,
        },
        'windows': {
            'yunshu': {'window': yw, 'source': ysrc, 'l1': pol.get('l1'), 'l2': pol.get('l2'),
                       'l3': pol.get('l3'), 'hard': pol.get('hard'),
                       'l1_pct': y_ratio('l1'), 'l2_pct': y_ratio('l2'),
                       'l3_pct': y_ratio('l3'), 'hard_pct': y_ratio('hard'),
                       'compress_threshold': 0.8},
            'dsh': {'window': dw, 'source': dsrc,'auto_compact_tokens': dsh_trigger,
                    'auto_compact_pct': round(dsh_trigger / dw * 100, 1) if dw else None,
                    'warn_switch_pct': 65.0},
        },
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description='上下文成本复核（只读）')
    ap.add_argument('--sessions', type=int, default=20)
    ap.add_argument('--json', action='store_true')
    args = ap.parse_args(argv)
    rep = build_report(max(1, min(200, args.sessions)))
    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
        return 0
    t = rep['totals']; w = rep['windows']
    print('== 上下文成本复核（最近 %d 个会话）==' % t['sessions'])
    print('调用 %d 次 · prompt %s tok（命中 %s / 未命中 %s，命中率 %s）· 输出 %s tok' % (
        t['calls'], f"{t['prompt_tokens']:,}", f"{t['cache_hit_tokens']:,}",
        f"{t['cache_miss_tokens']:,}", ('%.1f%%' % (t['cache_hit_ratio'] * 100)) if t['cache_hit_ratio'] is not None else '未上报',
        f"{t['completion_tokens']:,}"))
    print('按 deepseek-flash 高峰价（元/1k）：%s · 模型费用约 ¥%.4f · 缓存命中省下约 ¥%.4f' % (
        t['peak_price_cny_per_1k'], t['model_cost_yuan'], t['cache_saving_yuan']))
    yw = w['yunshu']
    print('云枢窗口 %s（%s）：L1 %.1f%% / L2 %.1f%% / L3 %.1f%% / hard %.1f%%（旧压缩阈值 80%%）' % (
        f"{yw['window']:,}", yw['source'], yw['l1_pct'], yw['l2_pct'], yw['l3_pct'], yw['hard_pct']))
    dw = w['dsh']
    print('DSH 窗口 %s（%s）：自动压缩 %.1f%% · 建议换会话 %.0f%%' % (
        f"{dw['window']:,}", dw['source'], dw['auto_compact_pct'], dw['warn_switch_pct']))
    pk = t.get('peak_price_cny_per_1k') or {}
    hit_unit = float(pk.get('input_hit') or 0)
    miss_unit = float(pk.get('input_miss') or 0)
    ratio_n = int(round(miss_unit / hit_unit)) if hit_unit > 0 else 0
    print('标准：按窗口占比与真实缓存价目比较（命中价约为未命中价 1/%d）；绝对 token 数不可直接比较。' % ratio_n)
    return 0


if __name__ == '__main__':
    sys.exit(main())