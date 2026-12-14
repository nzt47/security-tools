# -*- coding: utf-8 -*-
"""会话主线 / 会话分身绑定的只读观察（观察项 session-line-usage-watch / session-agent-line-scope）。

背景（Owner 2026-12-13 观察项）：
- session-line-usage-watch：会话绑了非全局主线后，是否真的用到了该线的工具；
- session-agent-line-scope：会话绑分身时，分身钉的线（capability.line / config.line_id）
  是否参与本会话装配（当前语义 A：不参与；工具按会话线/全局线装配）——先观察，
  出现「窄线分身被当会话智能体用」的真实场景再评估是否收紧为交集。

本模块**只读**：扫 data/sessions/*/meta.json（line/agent）与 messages.jsonl 的 steps
（工具调用），读 data/subagents/*.json 与 config/subagent_templates/*.yaml 的分身钉线。
工具是否属于某线白名单由注入的 line_tools 决定（缺省才用 agent.lines.line_whitelist，
测试可注入以免依赖全量注册表）。不写任何文件；坏文件跳过，不抛。
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional

ROOT = Path(__file__).resolve().parents[2]
SESSIONS_DIR = ROOT / 'data' / 'sessions'
SUBAGENTS_DIR = ROOT / 'data' / 'subagents'
TEMPLATES_DIR = ROOT / 'config' / 'subagent_templates'
ACTIVE_LINE_PATH = ROOT / 'data' / 'agent_lines' / '_active.json'

_TOOL_PREFIX = 'tool-real-'
_TOOL_TITLE = '工具调用：'


def _read_json(path: Path) -> Optional[Dict[str, Any]]:
    try:
        doc = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def _tool_names_from_message(row: Mapping[str, Any]) -> List[str]:
    names: List[str] = []
    steps = row.get('steps')
    if not isinstance(steps, list):
        return names
    for step in steps:
        if not isinstance(step, Mapping):
            continue
        sid = str(step.get('id') or '')
        if sid.startswith(_TOOL_PREFIX):
            name = sid[len(_TOOL_PREFIX):].strip()
        else:
            title = str(step.get('title') or '')
            name = title[len(_TOOL_TITLE):].strip() if title.startswith(_TOOL_TITLE) else ''
        if name:
            names.append(name)
    return names


def _session_tool_calls(path: Path) -> Counter:
    """读一个会话的 messages.jsonl → 工具调用次数（只看 assistant 的 steps）。"""
    calls: Counter = Counter()
    try:
        lines = path.read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        return calls
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict) or str(row.get('role') or '') != 'assistant':
            continue
        for name in _tool_names_from_message(row):
            calls[name] += 1
    return calls


def _agent_pinned_lines(root_subagents: Path, root_templates: Path) -> Dict[str, str]:
    """分身名 → 钉的主线（用户保存的 data/subagents JSON + 模板 YAML 的 capability.line）。"""
    pins: Dict[str, str] = {}
    if root_subagents.is_dir():
        for p in sorted(root_subagents.glob('*.json')):
            doc = _read_json(p)
            if not doc:
                continue
            cfg = doc.get('config') if isinstance(doc.get('config'), Mapping) else {}
            line = str(doc.get('line_id') or cfg.get('line_id') or cfg.get('line') or '').strip()
            if not line:
                continue
            for key in (doc.get('name'), cfg.get('name'), p.stem.rsplit('-', 1)[0]):
                if key:
                    pins[str(key)] = line
    if root_templates.is_dir():
        try:
            import yaml
        except Exception:  # PyYAML 缺失时只读 JSON 保存的分身绑定
            yaml = None
        if yaml is not None:
            files = sorted(list(root_templates.glob('*.yaml')) + list(root_templates.glob('*.yml')))
            for p in files:
                try:
                    doc = yaml.safe_load(p.read_text(encoding='utf-8'))
                except Exception:
                    continue
                if not isinstance(doc, Mapping):
                    continue
                cap = doc.get('capability') if isinstance(doc.get('capability'), Mapping) else {}
                cfg = doc.get('config') if isinstance(doc.get('config'), Mapping) else {}
                line = str(doc.get('line_id') or cap.get('line') or cfg.get('line_id') or '').strip()
                if not line:
                    continue
                for key in (doc.get('id'), doc.get('title'), p.stem):
                    if key:
                        pins[str(key)] = line
    return pins


def _active_line(path: Path) -> str:
    doc = _read_json(path)
    return str((doc or {}).get('active') or '')


def _default_line_tools(line_id: str) -> Optional[Iterable[str]]:
    try:
        from .integration import line_whitelist
        tools, _result = line_whitelist(None, line_id=line_id)
        return tools
    except Exception:  # noqa: BLE001 观察读数不可用 ⇒ 如实标未知（不猜）
        return None


def summarize_session_bindings(
    *,
    sessions_dir=None,
    subagents_dir=None,
    templates_dir=None,
    active_line_path=None,
    line_tools: Optional[Mapping[str, Iterable[str]]] = None,
    max_mismatch_examples: int = 20,
) -> Dict[str, Any]:
    """汇总 sessions 的 line/agent 绑定与工具使用（只读，不写任何文件）。

    Args:
        sessions_dir / subagents_dir / templates_dir / active_line_path: 缺省走仓库运行时路径。
        line_tools: {line_id: [tool...]} 白名单注入（测试用）；None = 现取 line_whitelist。
        max_mismatch_examples: 会话线 ≠ 分身钉线的样例上限。
    """
    sroot = Path(sessions_dir) if sessions_dir else SESSIONS_DIR
    aroot = Path(subagents_dir) if subagents_dir else SUBAGENTS_DIR
    troot = Path(templates_dir) if templates_dir else TEMPLATES_DIR
    active_line = _active_line(Path(active_line_path) if active_line_path else ACTIVE_LINE_PATH)
    agent_pins = _agent_pinned_lines(aroot, troot)
    cache: Dict[str, Optional[Iterable[str]]] = {}
    injected = None
    if line_tools is not None:
        injected = {str(k): set(str(t) for t in v) for k, v in line_tools.items()}

    def tools_for(line_id: str):
        if injected is not None:
            return injected.get(line_id)
        if line_id not in cache:
            cache[line_id] = _default_line_tools(line_id)
        return cache[line_id]

    total = 0
    line_counts: Counter = Counter()
    agent_counts: Counter = Counter()
    both_bound = 0
    sessions_with_tools = 0
    tool_calls: Counter = Counter()
    line_usage: Dict[str, Dict[str, Any]] = {}
    mismatch_examples: List[Dict[str, str]] = []
    mismatch_sessions: List[str] = []

    if sroot.is_dir():
        for d in sorted(p for p in sroot.iterdir() if p.is_dir()):
            meta = _read_json(d / 'meta.json')
            if meta is None:
                continue
            total += 1
            my_line = str(meta.get('line') or '').strip()
            my_agent = str(meta.get('agent') or '').strip()
            calls = _session_tool_calls(d / 'messages.jsonl')
            if calls:
                sessions_with_tools += 1
                tool_calls.update(calls)
            if my_line:
                line_counts[my_line] += 1
                entry = line_usage.setdefault(my_line, {
                    'sessions': 0, 'calls': 0, 'in_whitelist': 0,
                    'outside_whitelist': 0, 'outside_tools': Counter(),
                    'whitelist_known': True, 'whitelist_size': None,
                })
                entry['sessions'] += 1
                entry['calls'] += sum(calls.values())
                wl = tools_for(my_line)
                if wl is None:
                    entry['whitelist_known'] = False
                else:
                    wl_set = set(wl)
                    if entry['whitelist_size'] is None:
                        entry['whitelist_size'] = len(wl_set)
                    for tool, n in calls.items():
                        if tool in wl_set:
                            entry['in_whitelist'] += n
                        else:
                            entry['outside_whitelist'] += n
                            entry['outside_tools'][tool] += n
            if my_agent:
                agent_counts[my_agent] += 1
                pinned = agent_pins.get(my_agent, '')
                if pinned:
                    effective = my_line or active_line
                    if effective != pinned:
                        mismatch_sessions.append(d.name)
                        if len(mismatch_examples) < max(0, int(max_mismatch_examples)):
                            mismatch_examples.append({
                                'session_id': d.name, 'agent': my_agent,
                                'agent_line': pinned,
                                'session_line': my_line,
                                'effective_line': effective,
                            })
            if my_line and my_agent:
                both_bound += 1

    line_usage_out: Dict[str, Dict[str, Any]] = {}
    for line, entry in line_usage.items():
        line_usage_out[line] = {
            'sessions': entry['sessions'],
            'calls': entry['calls'],
            'in_whitelist': entry['in_whitelist'],
            'outside_whitelist': entry['outside_whitelist'],
            'outside_tools': dict(sorted(entry['outside_tools'].items(),
                                         key=lambda kv: (-kv[1], kv[0]))),
            'whitelist_known': entry['whitelist_known'],
            'whitelist_size': entry['whitelist_size'],
        }
    return {
        'sessions': total,
        'line_bound_total': sum(line_counts.values()),
        'line_bound': dict(sorted(line_counts.items())),
        'agent_bound_total': sum(agent_counts.values()),
        'agent_bound': dict(sorted(agent_counts.items())),
        'both_bound': both_bound,
        'active_line': active_line,
        'agent_pinned_lines': dict(sorted(agent_pins.items())),
        'pinned_agent_sessions': sum(agent_counts.get(a, 0) for a in agent_pins),
        'agent_line_mismatch_count': len(mismatch_sessions),
        'agent_line_mismatch_sessions': mismatch_sessions[:max(0, int(max_mismatch_examples))],
        'agent_line_mismatch_examples': mismatch_examples,
        'sessions_with_tools': sessions_with_tools,
        'tool_calls_total': sum(tool_calls.values()),
        'tool_calls': dict(sorted(tool_calls.items(),
                                  key=lambda kv: (-kv[1], kv[0]))),
        'line_bound_tool_usage': line_usage_out,
        'sessions_dir': str(sroot),
    }


__all__ = [
    'SESSIONS_DIR', 'SUBAGENTS_DIR', 'TEMPLATES_DIR', 'ACTIVE_LINE_PATH',
    'summarize_session_bindings',
]
