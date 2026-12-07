"""反馈中心「离线只读快照」（2026-12-08，Owner 反馈 #56）

钉三件：
  ① 云枢没启动也能看：脚本**只读** SQLite + 生成自包含 HTML（无外链、无脚本、无后端）；
  ② 反馈内容必须转义（评论里写 <script> 不能变成可执行页面）；
  ③ 库不存在时如实说"没有库/没有记录"，不抛异常、也不新建空库。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from agent.feedback import FeedbackManager  # noqa: E402
import offline_snapshot  # noqa: E402


def _seed(tmp_path: Path) -> Path:
    manager = FeedbackManager(storage_path=str(tmp_path))
    manager.submit_feedback(trace_id="t1", feedback_type="suggestion", rating=3,
                            comment="第一条：<script>alert(1)</script>", category="usability")
    manager.submit_feedback(trace_id="t2", feedback_type="report", rating=1,
                            comment="第二条 & 带 & 符号", category="accuracy")
    resolved = manager.submit_feedback(trace_id="t3", feedback_type="suggestion",
                                       rating=5, comment="第三条", category="quality")
    manager.resolve_feedback(resolved.feedback_id)
    return Path(tmp_path) / "feedback.db"


class TestOfflineSnapshot:
    def test_生成_HTML_带计数并转义内容(self, tmp_path):
        db = _seed(tmp_path)
        out = tmp_path / "out"
        result = offline_snapshot.build(db, out, limit=50)
        assert result["ok"] is True
        assert result["total"] == 3 and result["shown"] == 3
        page = Path(result["path"]).read_text(encoding="utf-8")
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page, "评论必须转义"
        assert "<script>alert(1)</script>" not in page, "不许把评论原样插进 HTML"
        assert "第二条 &amp; 带 &amp; 符号" in page
        # 计数卡：3 条里 1 条已解决
        assert ">3<" in page
        assert "已解决" in page

    def test_库不存在时如实说没有_不抛也不建库(self, tmp_path):
        missing = tmp_path / "nope" / "feedback.db"
        result = offline_snapshot.build(missing, tmp_path / "out")
        assert result["ok"] is False and "不存在" in result["error"]
        assert not missing.exists(), "只读快照不许造库"
        page = Path(result["path"]).read_text(encoding="utf-8")
        assert "没有反馈记录" in page and "不存在" in page

    def test_输出是自包含页面(self, tmp_path):
        db = _seed(tmp_path)
        page = Path(offline_snapshot.build(db, tmp_path / "out")["path"]).read_text(encoding="utf-8")
        assert page.lstrip().startswith("<!doctype html>")
        assert "<style>" in page and "<script" not in page
        assert "http://" not in page and "https://" not in page, "不许外链（断网也要能看）"
