# -*- coding: utf-8 -*-
"""摘要落盘原子性（Storage.save_summary → tmp + os.replace）。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from memory import storage as ST  # noqa: E402


def test_正常保存并往返(tmp_path):
    st = ST.Storage(data_dir=str(tmp_path))
    st.save_summary('摘要正文', 3, session_id='sess-1')
    got = st.load_summary('sess-1')
    assert got == ('摘要正文', 3)
    leftovers = [p.name for p in tmp_path.glob('*.tmp')]
    assert leftovers == [], '原子写不应留下 .tmp'


def test_replace_失败时抛错且清理_tmp(tmp_path, monkeypatch):
    st = ST.Storage(data_dir=str(tmp_path))

    def boom(src, dst):
        raise OSError('disk full')

    monkeypatch.setattr(ST.os, 'replace', boom)
    try:
        st.save_summary('新摘要', 1, session_id='sess-2')
        raise AssertionError('应该抛 StorageError')
    except ST.StorageError:
        pass
    assert [p.name for p in tmp_path.glob('*.tmp')] == []
