# -*- coding: utf-8 -*-
"""会话交接 schema / 构建 / 版本化存储 / 渲染。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.context import session_handoff as H  # noqa: E402

MSGS = [
    {'role': 'user', 'content': '重构登录模块，记住我用 Vue2，禁止改数据库 schema。' + '请记住接口路径 C:\\work\\login.ts 与 ERR-401。'},
    {'role': 'assistant', 'content': '已读取 C:\\work\\login.ts，修改了 README。'},
    {'role': 'user', 'content': '继续，下一步跑测试'},
]


def test_必须保留扫描():
    keep = H.extract_must_keep(MSGS)
    assert any('记住我用 Vue2' in x for x in keep)
    assert any('C:\\work\\login.ts' in x for x in keep)
    assert len(keep) == len(set(keep))


def test_实体抽取():
    e = H.extract_entities(['改 C:\\work\\login.ts 和 /api/login', '见 ERR-401'])
    assert 'C:\\work\\login.ts' in e['paths']
    assert '/api/login' in e['paths']
    assert 'ERR-401' in e['ids']


def test_构建_校验_渲染_存储(tmp_path):
    doc = H.build_handoff('sess-1', MSGS, goal_state={'goal': '重构登录模块'},
                          todos=[{'content': '跑测试', 'status': 'pending'}], now=1700000000)
    assert H.validate_handoff(doc) == []
    assert doc['goal'] == '重构登录模块'
    assert doc['open_items'] == [{'item': '跑测试', 'blocker': ''}]
    assert any('记住我用 Vue2' in x for x in doc['must_keep'])
    assert 'acceptance' in doc['unknowns']
    text = H.render_handoff_text(doc)
    for sec in ('原始目标', '未完成与阻塞', '关键实体', '下一步首动作'):
        assert sec in text
    # 2027-01-02：空的可选段不再印「（无）」，末尾不再内嵌整份 JSON 机器块
    for sec in ('验收标准', '禁止事项', '已确认事实与来源', '已定决策', '硬约束', 'handoff-json'):
        assert sec not in text
    r1 = H.save_handoff(doc, root=tmp_path)
    assert r1['ok'] and r1['version'] == 1
    r2 = H.save_handoff(doc, root=tmp_path)
    assert r2['ok'] and r2['version'] == 2
    assert [v['version'] for v in H.list_versions('sess-1', root=tmp_path)] == [1, 2]
    assert H.load_handoff('sess-1', root=tmp_path)['session_id'] == 'sess-1'
    assert H.load_handoff('sess-1', version=1, root=tmp_path) is not None
    assert H.load_handoff('missing', root=tmp_path) is None


def test_非法交接被拒():
    bad = {'schema_version': 0, 'session_id': '', 'goal': ''}
    errs = H.validate_handoff(bad)
    assert errs
    out = H.save_handoff(bad, root=Path('/nonexistent-should-not-write'))
    assert out['ok'] is False and out['errors']


def test_无目标时如实标未知():
    doc = H.build_handoff('sess-2', [{'role': 'user', 'content': '你好'}])
    assert doc['goal'] == H.UNKNOWN_TEXT
    assert 'goal' in doc['unknowns']
    assert H.validate_handoff(doc) == []


def test_注入提示不进保留项实体与最近窗口():
    msgs = [
        {'role': 'user', 'content': '实现导出功能，记住不要改数据库'},
        {'role': 'assistant', 'content': '好，开始实现。'},
        {'role': 'user', 'content': '【自动模式 · 续跑】请继续按 todo 清单推进（第 32/32 轮）。\\n无需等待用户确认：按顺序执行剩余任务'},
        {'role': 'user', 'content': '【交接文档 · 续接】\\n\\n# 会话交接（Rollover Handoff）\\n\\n## 用户明确要求记住（必须保留）\\n- （无）'},
    ]
    doc = H.build_handoff('sess-noise', msgs)
    assert doc['must_keep'] == ['实现导出功能，记住不要改数据库']
    assert all('自动模式' not in str(m.get('content')) for m in doc['recent_window'])
    assert all('交接文档' not in str(m.get('content')) for m in doc['recent_window'])


def test_目标未知时用会话标题兜底并剥掉续前缀():
    doc = H.build_handoff('sess-title', [{'role': 'user', 'content': '你好'}],
                          title='续 · 续 · 设计一节 AI 课')
    assert doc['goal'] == '设计一节 AI 课'
    assert 'goal' not in doc['unknowns']
    assert H.build_handoff('sess-2', [{'role': 'user', 'content': '你好'}])['goal'] == H.UNKNOWN_TEXT


def test_路径实体归一并去重():
    e = H.extract_entities(['见 C:\\\\work\\\\a.ts; 与 C:\\work\\a.ts\\',
                            '另一个 C:\\work\\b.ts'])
    assert e['paths'] == ['C:\\work\\a.ts', 'C:\\work\\b.ts']


def test_确定性保留块累积且可解析():
    s1 = H.apply_keep_block('摘要正文', must_keep=['记住我用 Vue2'],
                            entities={'paths': ['C:\\work\\a.ts'], 'ids': []})
    keep1 = H.parse_keep_block(s1)
    assert keep1['must_keep'] == ['记住我用 Vue2']
    assert keep1['entities']['paths'] == ['C:\\work\\a.ts']
    # 再次写入（输入文本已含旧块）时累积去重并替换旧块
    s2 = H.apply_keep_block(s1, must_keep=['记住我用 Vue2', '别改 schema'],
                            entities={'paths': ['C:\\work\\b.ts'], 'ids': ['ERR-401']})
    keep2 = H.parse_keep_block(s2)
    assert keep2['must_keep'] == ['记住我用 Vue2', '别改 schema']
    assert keep2['entities']['paths'] == ['C:\\work\\a.ts', 'C:\\work\\b.ts']
    assert keep2['entities']['ids'] == ['ERR-401']
    assert s2.count('<!-- ctx-keep') == 1, '只应有一个保留块（替换而非追加）'
    assert H.parse_keep_block('没有块')['must_keep'] == []
