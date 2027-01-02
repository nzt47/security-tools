# -*- coding: utf-8 -*-
"""窗口策略：减法阈值 + 多信号决策 + 工具配对校验（docs/context_engineering/02 §6–§8）。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.context import window_policy as WP  # noqa: E402


def test_64k_阈值按减法倒推():
    p = WP.derive_policy(65536, 16384)
    assert p['valid'] is True
    assert p['output_reserve'] == 16384 and p['compress_budget'] == 9830 and p['safety'] == 5243
    assert p['l1'] == 34079 and p['l2'] == 43909 and p['l3'] == 49152 and p['hard'] == 64512


def test_16k_输出预留按窗口收敛():
    p = WP.derive_policy(16384, 16384)
    assert p['output_reserve'] == 4096, '16K 窗口不能被 16K 输出预留挤死'
    assert (p['l1'], p['l2'], p['l3'], p['hard']) == (6144, 10240, 12288, 15360)


def test_各级严格递增且不超过窗口():
    for w in (1024, 4096, 8192, 16384, 32768, 65536, 131072, 1048576):
        p = WP.derive_policy(w, 16384)
        assert p['valid']
        vals = [p['l1'], p['l2'], p['l3'], p['hard']]
        assert vals == sorted(vals), w
        assert all(0 < v <= w for v in vals), (w, vals)
        assert p['l1'] >= 1


def test_无效窗口返回_valid_false():
    p = WP.derive_policy(0)
    assert p['valid'] is False
    assert WP.decide(99999, p)['action'] == 'none'


def test_按阈值决策():
    p = WP.derive_policy(65536, 16384)
    assert WP.decide(p['l1'] - 1, p)['action'] == 'none'
    assert WP.decide(p['l1'], p)['action'] == 'l1_light'
    assert WP.decide(p['l2'], p)['action'] == 'l2_heavy'
    assert WP.decide(p['l3'], p)['action'] == 'l3_rollover'
    assert WP.decide(p['hard'], p)['action'] == 'hard_backstop'


def test_污染与任务边界直接换会话():
    p = WP.derive_policy(65536, 16384)
    # 2027-01-02 成本口径：污染也要窗口占用 ≥ pollution_min_ratio（默认 0.50）才换会话；
    # 低占用（1000/65536=1.5%；19661/65536=30%）只标注 pollution_below_min_ratio，
    # 不把热前缀缓存丢掉；今天两次自动换会话时占用 27.9%/34.9%，都会被这个闸门挡住。
    d_low_pollution = WP.decide(1000, p, pollution=True)
    assert d_low_pollution['action'] != 'l3_rollover'
    assert 'pollution' not in d_low_pollution['reasons']
    assert 'pollution_below_min_ratio' in d_low_pollution['reasons']
    d_30pct = WP.decide(19661, p, pollution=True)
    assert d_30pct['action'] != 'l3_rollover'
    assert 'pollution_below_min_ratio' in d_30pct['reasons']
    d = WP.decide(32768, p, pollution=True)
    assert d['action'] == 'l3_rollover' and 'pollution' in d['reasons']
    # 任务边界默认还要求窗口占用达到 task_boundary_min_ratio（0.30）
    d_low = WP.decide(19660, p, task_boundary=True)
    assert d_low['action'] != 'l3_rollover'
    assert 'task_boundary' not in d_low['reasons']
    d2 = WP.decide(19661, p, task_boundary=True)
    assert d2['action'] == 'l3_rollover' and 'task_boundary' in d2['reasons']
    # 小上下文任务边界不换会话，但仍让位于其它压缩信号
    d_mid = WP.decide(p['l1'], p, task_boundary=True, task_boundary_ratio=0.9)
    assert d_mid['action'] == 'l1_light' and 'task_boundary' not in d_mid['reasons']


def test_任务边界最低上下文比例可配(monkeypatch):
    p = WP.derive_policy(65536, 16384)
    monkeypatch.delenv(WP.TASK_BOUNDARY_MIN_RATIO_ENV, raising=False)
    assert WP.task_boundary_min_ratio() == 0.30
    monkeypatch.setenv(WP.TASK_BOUNDARY_MIN_RATIO_ENV, '0')
    assert WP.decide(1000, p, task_boundary=True)['action'] == 'l3_rollover'
    monkeypatch.setenv(WP.TASK_BOUNDARY_MIN_RATIO_ENV, 'oops')
    assert WP.task_boundary_min_ratio() == 0.30
    monkeypatch.setenv(WP.TASK_BOUNDARY_MIN_RATIO_ENV, '2.5')
    assert WP.task_boundary_min_ratio() == 1.0
    assert WP.decide(65535, p, task_boundary=True)['action'] != 'l3_rollover'
    assert WP.describe(65536, 16384)['task_boundary_min_ratio'] == 1.0


def test_污染最低占比可配(monkeypatch):
    p = WP.derive_policy(65536, 16384)
    monkeypatch.delenv(WP.POLLUTION_MIN_RATIO_ENV, raising=False)
    assert WP.pollution_min_ratio() == 0.50
    monkeypatch.setenv(WP.POLLUTION_MIN_RATIO_ENV, '0')
    assert WP.decide(1000, p, pollution=True)['action'] == 'l3_rollover'
    monkeypatch.setenv(WP.POLLUTION_MIN_RATIO_ENV, 'oops')
    assert WP.pollution_min_ratio() == 0.50
    monkeypatch.setenv(WP.POLLUTION_MIN_RATIO_ENV, '2.5')
    assert WP.pollution_min_ratio() == 1.0
    assert WP.decide(65535, p, pollution=True)['action'] != 'l3_rollover'
    assert WP.describe(65536, 16384)['pollution_min_ratio'] == 1.0
    assert WP.describe(65536, 16384)['pollution_min_tokens'] == 65536


def test_轮次与工具调用信号只抬到_l1():
    p = WP.derive_policy(65536, 16384)
    assert WP.decide(100, p, turns_since=30)['action'] == 'l1_light'
    assert WP.decide(100, p, tool_calls_since=60)['action'] == 'l1_light'
    assert WP.decide(100, p, turns_since=29)['action'] == 'none'


def test_推迟只作用于_l1_l2():
    p = WP.derive_policy(65536, 16384)
    d = WP.decide(p['l2'], p, defer_reasons=['debugging_same_error'])
    assert d['action'] == 'defer'
    assert any(r.startswith('defer:') for r in d['reasons'])
    assert WP.decide(p['l3'], p, defer_reasons=['x'])['action'] == 'l3_rollover'
    assert WP.decide(p['hard'], p, defer_reasons=['x'])['action'] == 'hard_backstop'


def test_工具配对校验():
    good = [
        {'role': 'user', 'content': 'hi'},
        {'role': 'assistant', 'content': '', 'tool_calls': [{'id': 'a1', 'function': {'name': 'x'}}]},
        {'role': 'tool', 'tool_call_id': 'a1', 'content': 'ok'},
        {'role': 'assistant', 'content': 'done'},
    ]
    assert WP.validate_tool_pairs(good) == []
    orphan = [{'role': 'tool', 'tool_call_id': 'zz', 'content': 'x'}]
    assert any('orphan' in s for s in WP.validate_tool_pairs(orphan))
    unanswered = [{'role': 'assistant', 'tool_calls': [{'id': 'a2'}]}]
    assert any('unanswered' in s for s in WP.validate_tool_pairs(unanswered))


def test_开关默认关():
    import os
    old = os.environ.pop(WP.POLICY_ENV, None)
    try:
        assert WP.policy_mode() == 'off'
        os.environ[WP.POLICY_ENV] = 'shadow'
        assert WP.policy_mode() == 'shadow'
        os.environ[WP.POLICY_ENV] = 'typo-value'
        assert WP.policy_mode() == 'off'
    finally:
        if old is not None:
            os.environ[WP.POLICY_ENV] = old
        else:
            os.environ.pop(WP.POLICY_ENV, None)
