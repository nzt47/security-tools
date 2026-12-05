"""守护「列表 total = 真总数」的读面口径（2026-12-05，口径 §21）。

背景（不报错、只安静地少给数据的一类缺陷）：
  `/api/feedback/list` 与 `/api/feedback/quality-cases` 过去把 `len(本页)` 当
  `total` —— 前端「反馈中心」因此恒显示「共 50 条（最多显示 50）」，无论库里
  有多少；`offset` 分页也拿不到可用总数。修法按 §21：`total` 走 `COUNT(*)`，
  且**与列表共用同一份 WHERE**（`_feedback_filter_sql` / `_quality_case_filter_sql`）。

本测试同时钉住两件事：
  ① 管理器层 `count_*` 与 `list_*` 的筛选口径一致（换一套条件会当场红）；
  ② 路由层回报的 `total` 是**全量**条数，不是本页条数。
"""
from __future__ import annotations

import pytest
from flask import Flask

import agent.feedback as feedback_mod
from agent.feedback import FeedbackManager, QualityCase
from agent.server_routes.routes_feedback import register_routes


@pytest.fixture()
def manager(tmp_path):
    return FeedbackManager(storage_path=str(tmp_path))


@pytest.fixture()
def client(manager, monkeypatch):
    """把路由里的 get_feedback_manager 指向 tmp 库（不碰 data/feedback.db）。"""
    monkeypatch.setattr(feedback_mod, "get_feedback_manager", lambda: manager)
    app = Flask(__name__)
    register_routes(app, {})
    app.config["TESTING"] = True
    return app.test_client()


def _seed_feedback(manager: FeedbackManager) -> None:
    """4 条 report + 3 条 suggestion。

    刻意不用 like/dislike：那两种会触发自动分析/优质案例归档（写别的台账），
    本测试只关心"列表 total 是不是真总数"。
    """
    for i in range(4):
        manager.submit_feedback(trace_id=f"t-report-{i}", feedback_type="report",
                                rating=1, comment=f"report {i}", category="accuracy")
    for i in range(3):
        manager.submit_feedback(trace_id=f"t-suggest-{i}", feedback_type="suggestion",
                                rating=3, comment=f"suggest {i}", category="quality")


class TestCountFeedback:
    def test_count_matches_filters(self, manager):
        _seed_feedback(manager)
        assert manager.count_feedback() == 7
        assert manager.count_feedback(feedback_type="report") == 4
        assert manager.count_feedback(category="quality") == 3
        assert manager.count_feedback(feedback_type="report", category="quality") == 0
        # 列表与计数同条件 ⇒ 条数必须相等
        assert len(manager.list_feedback(feedback_type="report", limit=50)) == 4

    def test_count_is_not_page_length(self, manager):
        _seed_feedback(manager)
        page = manager.list_feedback(limit=2)
        assert len(page) == 2
        assert manager.count_feedback() == 7


class TestFeedbackListRoute:
    def test_total_is_full_count(self, client, manager):
        _seed_feedback(manager)
        r = client.get("/api/feedback/list?limit=2&offset=0")
        assert r.status_code == 200
        body = r.get_json()
        assert body["success"] is True
        assert len(body["data"]) == 2
        assert body["total"] == 7

    def test_total_respects_filters(self, client, manager):
        _seed_feedback(manager)
        r = client.get("/api/feedback/list?limit=50&feedback_type=report")
        assert r.status_code == 200
        body = r.get_json()
        assert body["total"] == 4
        assert len(body["data"]) == 4

    def test_offset_beyond_total_keeps_true_total(self, client, manager):
        _seed_feedback(manager)
        r = client.get("/api/feedback/list?limit=5&offset=100")
        assert r.status_code == 200
        body = r.get_json()
        assert body["data"] == []
        assert body["total"] == 7


class TestQualityCaseTotal:
    def test_route_quality_cases_total(self, client, manager):
        manager.initialize()
        for i in range(3):
            manager._save_quality_case(QualityCase(
                case_id=f"case-{i}", trace_id=f"t-{i}", title=f"t{i}",
                tags=["positive_feedback"], quality_score=4.0 + i * 0.1))
        assert manager.count_quality_cases(tags=["positive_feedback"]) == 3
        r = client.get("/api/feedback/quality-cases?limit=1")
        assert r.status_code == 200
        body = r.get_json()
        assert len(body["data"]) == 1
        assert body["total"] == 3
