"""云枢「离线只读快照」（2026-12-08，Owner 反馈 #56）

钉四件：
  ① 不启动后端也能看：脚本**只读** SQLite / JSON，生成自包含 HTML（无外链、无脚本）；
  ② 反馈内容必须转义（评论里写 <script> 不能变成可执行页面）；
  ③ 库不存在时如实说"没有库/没有记录"，不抛异常、也不新建空库；
  ④ 资产只读**本地账本**（data/assets/*.json），缺目录如实写进页面。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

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


def _assets(tmp_path: Path) -> Path:
    d = tmp_path / "assets"
    d.mkdir(parents=True, exist_ok=True)
    (d / "habits.json").write_text(json.dumps(
        [{"id": "h1", "title": "晨跑", "description": "<b>每天</b> 3 公里", "created_at": "2026-12-01"}],
        ensure_ascii=False), encoding="utf-8")
    return d


class TestOfflineSnapshot:
    def test_生成_HTML_带计数并转义内容(self, tmp_path):
        db = _seed(tmp_path)
        out = tmp_path / "out"
        result = offline_snapshot.build(db, out, limit=50, sections=("feedback",))
        assert result["ok"] is True
        assert result["feedback_total"] == 3 and result["feedback_shown"] == 3
        page = Path(result["path"]).read_text(encoding="utf-8")
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page, "评论必须转义"
        assert "<script>alert(1)</script>" not in page, "不许把评论原样插进 HTML"
        assert "第二条 &amp; 带 &amp; 符号" in page
        assert "已解决" in page

    def test_库不存在时如实说没有_不抛也不建库(self, tmp_path):
        missing = tmp_path / "nope" / "feedback.db"
        result = offline_snapshot.build(missing, tmp_path / "out", sections=("feedback",))
        assert result["ok"] is False and "不存在" in result["error"]
        assert not missing.exists(), "只读快照不许造库"
        page = Path(result["path"]).read_text(encoding="utf-8")
        assert "没有反馈记录" in page and "不存在" in page

    def test_输出是自包含页面(self, tmp_path):
        db = _seed(tmp_path)
        page = Path(offline_snapshot.build(
            db, tmp_path / "out", sections=("feedback",))["path"]).read_text(encoding="utf-8")
        assert page.lstrip().startswith("<!doctype html>")
        assert "<style>" in page and "<script" not in page
        assert "http://" not in page and "https://" not in page, "不许外链（断网也要能看）"


class TestAssetsSection:
    def test_本地账本读出来且转义(self, tmp_path):
        page = Path(offline_snapshot.build(
            tmp_path / "none.db", tmp_path / "out",
            sections=("assets",), assets_dir=_assets(tmp_path))["path"]).read_text(encoding="utf-8")
        assert "用户习惯 · habits" in page
        assert "晨跑" in page
        assert "&lt;b&gt;每天&lt;/b&gt; 3 公里" in page, "资产说明同样要转义"
        assert "<b>每天</b>" not in page

    def test_缺资产目录时如实说明(self, tmp_path):
        result = offline_snapshot.build(
            tmp_path / "none.db", tmp_path / "out",
            sections=("assets",), assets_dir=tmp_path / "no-assets")
        assert result["ok"] is False and "不存在" in result["error"]
        page = Path(result["path"]).read_text(encoding="utf-8")
        assert "没有本地补录条目" in page
        assert not (tmp_path / "no-assets").exists(), "只读快照不许造目录"
