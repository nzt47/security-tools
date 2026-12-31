"""PostToolUse 工具钩子（2027-01-01 P2）：默认关闭、argv-only、超时与审计合同测试。"""
from __future__ import annotations

import json
import sys

from agent import tool_hooks


def _write_cfg(tmp_path, hooks, enabled=True):
    p = tmp_path / 'tool_hooks.json'
    p.write_text(json.dumps({'enabled': enabled, 'hooks': hooks}), encoding='utf-8')
    return p


def test_missing_or_disabled_config_never_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(tool_hooks.subprocess, 'run', lambda *a, **k: (_ for _ in ()).throw(AssertionError('must not run')))
    assert tool_hooks.run_post_tool_use('write_file', {}, {'ok': True}, ok=True,
                                        config_path=tmp_path / 'missing.json') == []
    cfg = _write_cfg(tmp_path, [{'id': 'h1', 'event': 'post_tool_use', 'tools': ['write_file'],
                                 'command': [sys.executable, '-c', 'print(1)']}], enabled=False)
    assert tool_hooks.run_post_tool_use('write_file', {}, {'ok': True}, ok=True, config_path=cfg) == []


def test_matching_hook_receives_json_payload(tmp_path):
    out_file = tmp_path / 'seen.json'
    script = 'import sys,pathlib; pathlib.Path(sys.argv[1]).write_text(sys.stdin.read(), encoding="utf-8")'
    cfg = _write_cfg(tmp_path, [{'id': 'h1', 'event': 'post_tool_use', 'tools': ['write_*'],
                                 'command': [sys.executable, '-c', script, str(out_file)],
                                 'timeout_sec': 10}])
    res = tool_hooks.run_post_tool_use('write_file', {'path': 'a.txt'}, {'ok': True, 'n': 1},
                                       ok=True, duration_ms=12.5, config_path=cfg)
    assert len(res) == 1 and res[0]['ok'] is True and res[0]['returncode'] == 0
    payload = json.loads(out_file.read_text(encoding='utf-8'))
    assert payload['tool'] == 'write_file' and payload['ok'] is True
    assert payload['params'] == {'path': 'a.txt'} and payload['duration_ms'] == 12.5
    assert 'result_preview' in payload


def test_non_matching_tool_skipped(tmp_path, monkeypatch):
    monkeypatch.setattr(tool_hooks.subprocess, 'run', lambda *a, **k: (_ for _ in ()).throw(AssertionError('must not run')))
    cfg = _write_cfg(tmp_path, [{'id': 'h1', 'event': 'post_tool_use', 'tools': ['write_file'],
                                 'command': [sys.executable, '-c', 'print(1)']}])
    assert tool_hooks.run_post_tool_use('read_file', {}, {'ok': True}, ok=True, config_path=cfg) == []


def test_hook_timeout_is_reported_not_raised(tmp_path):
    cfg = _write_cfg(tmp_path, [{'id': 'slow', 'event': 'post_tool_use', 'tools': ['x'],
                                 'command': [sys.executable, '-c', 'import time; time.sleep(5)'],
                                 'timeout_sec': 1}])
    res = tool_hooks.run_post_tool_use('x', {}, {'ok': True}, ok=True, config_path=cfg)
    assert len(res) == 1 and res[0]['timed_out'] is True and res[0]['ok'] is False


def test_invalid_command_shape_skipped(tmp_path, monkeypatch):
    monkeypatch.setattr(tool_hooks.subprocess, 'run', lambda *a, **k: (_ for _ in ()).throw(AssertionError('must not run')))
    cfg = _write_cfg(tmp_path, [{'id': 'bad', 'event': 'post_tool_use', 'tools': ['x'],
                                 'command': 'echo hi > pwned'}])
    assert tool_hooks.run_post_tool_use('x', {}, {'ok': True}, ok=True, config_path=cfg) == []


def test_nonzero_exit_reported_and_audited(tmp_path, monkeypatch):
    calls = []
    from agent.audit.facade import audit as audit_obj
    monkeypatch.setattr(audit_obj, 'record', lambda *a, **k: calls.append((a, k)))
    cfg = _write_cfg(tmp_path, [{'id': 'fail', 'event': 'post_tool_use', 'tools': ['x'],
                                 'command': [sys.executable, '-c', 'import sys; sys.exit(3)']}])
    res = tool_hooks.run_post_tool_use('x', {}, {'ok': False}, ok=False, config_path=cfg)
    assert res[0]['ok'] is False and res[0]['returncode'] == 3
    assert calls and calls[0][0][0] == 'tool_hook.post_tool_use'
    assert calls[0][1]['subject'] == 'tool_hook:fail'
