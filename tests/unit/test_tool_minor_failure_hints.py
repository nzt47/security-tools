# -*- coding: utf-8 -*-
"""次要工具失败修复：Windows shell 输出解码回退 + 不存在路径提示 + edit 读前置提示 + present 错误指引。"""
from __future__ import annotations

from pathlib import Path

from agent.subagent import sandbox as SB
from agent.tools import ask_tools
from agent.tools import file_tools as FT
from agent.tools import search_tools as ST
from agent.tools import shell_tools as SH
from agent.sandbox import win_token as WT


def test_decode_proc_output_utf8_and_gbk():
    assert SB._decode_proc_output('中文'.encode('utf-8'), 'gbk') == '中文'
    assert SB._decode_proc_output('中文'.encode('gbk'), 'gbk') == '中文'
    assert SB._decode_proc_output('plain'.encode('gbk'), 'gbk') == 'plain'
    assert SB._decode_proc_output(b'', 'gbk') == ''


def test_fallback_encoding_for_shell_commands():
    # Windows cmd/powershell 用本机代码页回退；bash 仍按 UTF-8
    assert SB._fallback_output_encoding(['/usr/bin/bash']) == 'utf-8'
    enc = SB._fallback_output_encoding(['powershell'])
    assert isinstance(enc, str) and enc


def test_legacy_shell_decode_gbk(monkeypatch):
    assert SH._decode_shell_output('中文报错'.encode('gbk')) == '中文报错'
    assert SH._decode_shell_output('中文'.encode('utf-8')) == '中文'


def test_win_token_read_capture_fallback_gbk(tmp_path):
    p = tmp_path / 'out.err'
    p.write_bytes('所在位置 行:1 字符: 1'.encode('gbk'))
    assert WT._read_capture(p, max_bytes=0, fallback='gbk') == '所在位置 行:1 字符: 1'
    # fallback 传 utf-8 也没关系：解码器会在 UTF-8 失败后继续试 OEM/GBK
    assert WT._read_capture(p, max_bytes=0, fallback='utf-8') == '所在位置 行:1 字符: 1'


def test_path_not_found_hint_lists_sibling_dirs(tmp_path):
    (tmp_path / 'shots').mkdir()
    hint = FT.path_not_found_hint(str(tmp_path / 'nope'))
    assert str(tmp_path) in hint and 'shots' in hint
    deep = FT.path_not_found_hint(str(tmp_path / 'nope' / 'deep'))
    assert str(tmp_path) in deep and 'shots' in deep


def test_grep_missing_path_includes_hint(tmp_path):
    (tmp_path / 'art').mkdir()
    r = ST.grep_content('x', path=str(tmp_path / 'art' / 'missing'))
    assert r['ok'] is False and '搜索路径不存在' in r['error']
    assert 'art' in r['error']


def test_edit_read_required_has_actionable_code(tmp_path):
    p = tmp_path / 'x.py'
    p.write_text('a = 1\n', encoding='utf-8')
    r = ST.edit_content(str(p), 'a = 1', 'a = 2')
    assert r['ok'] is False and r['blocked'] is True
    assert r['error_code'] == 'READ_REQUIRED'
    assert '编辑前必须先读取该文件' in r['error']
    assert 'read_file' in r['hint'] and str(p) in r['hint']


def test_present_errors_guide_external_files():
    r = ask_tools.run_present('sess-x', ['../外部文件.md'])
    assert r['ok'] is False and r['code'] == 'invalid_files'
    assert '工作区外' in r['error'] and '回复正文' in r['error']
    r2 = ask_tools.run_present('sess-x', ['C:/外部/文件.md'])
    assert r2['ok'] is False and '工作区外' in r2['error']