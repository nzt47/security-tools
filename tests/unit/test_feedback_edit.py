"""反馈「未解决可再编辑」——管理器 + 路由（2026-12-08）

Owner 反馈 #56 的一半：「对未标记已解决的能否进行再编辑？」

口径：
  · 只有**未解决**的反馈可改（comment / category / rating）；已解决 ⇒ 409（要补充请新提一条）；
  · 三个字段是白名单；status / resolved_at / analysis_result 不许经此改（结论不能被事后改写）；
  · 并发：UPDATE 语句自带 `status != 'resolved'` 条件，rowcount=0 视作 409（不是静默成功）。
"""
from __future__ import annotations

import time

import pytest
from flask import Flask

import agent.feedback as feedback_mod
from agent.feedback import (
    FeedbackAlreadyResolved,
    FeedbackManager,
    FeedbackNotFound,
)
from agent.server_routes.routes_feedback import register_routes


@pytest.fixture()
def manager(tmp_path):
    return FeedbackManager(storage_path=str(tmp_path))


@pytest.fixture()
def client(manager, monkeypatch):
    monkeypatch.setattr(feedback_mod, "get_feedback_manager", lambda: manager)
    app = Flask(__name__)
    register_routes(app, {})
    app.config["TESTING"] = True
    return app.test_client()


def _seed(manager: FeedbackManager) -> str:
    rec = manager.submit_feedback(trace_id="t-edit-1", feedback_type="suggestion",
                                  rating=3, comment="原始内容", category="usability")
    return rec.feedback_id


class TestUpdateFeedbackManager:
    def test_改三个字段并记_updated_at(self, manager):
        fid = _seed(manager)
        before = manager.get_feedback(fid)
        time.sleep(0.01)
        rec = manager.update_feedback(fid, comment="改后内容", category="quality", rating=5)
        assert rec.comment == "改后内容"
        assert rec.category == "quality"
        assert rec.rating == 5
        assert rec.status == before.status == "pending", "编辑不该改状态"
        assert rec.updated_at > before.updated_at
        assert rec.created_at == before.created_at

    def test_只传一个字段时其余不动(self, manager):
        fid = _seed(manager)
        rec = manager.update_feedback(fid, comment="只改评论")
        assert rec.comment == "只改评论"
        assert rec.category == "usability" and rec.rating == 3

    def test_已解决不可编辑(self, manager):
        fid = _seed(manager)
        manager.resolve_feedback(fid, resolution="done")
        with pytest.raises(FeedbackAlreadyResolved):
            manager.update_feedback(fid, comment="偷改")

    def test_不存在(self, manager):
        with pytest.raises(FeedbackNotFound):
            manager.update_feedback("nope", comment="x")

    def test_没有可更新字段(self, manager):
        fid = _seed(manager)
        with pytest.raises(ValueError):
            manager.update_feedback(fid)

    def test_rating_越界或非整数都要报错(self, manager):
        fid = _seed(manager)
        with pytest.raises(ValueError):
            manager.update_feedback(fid, rating=9)
        with pytest.raises(ValueError):
            manager.update_feedback(fid, rating="abc")


class TestUpdateFeedbackRoute:
    def test_200_并落库(self, client, manager):
        fid = _seed(manager)
        resp = client.put("/api/feedback/%s" % fid, json={"comment": "路由改的", "rating": 4})
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["success"] is True and body["data"]["comment"] == "路由改的"
        assert manager.get_feedback(fid).rating == 4

    def test_白名单_不许改_status(self, client, manager):
        fid = _seed(manager)
        resp = client.put("/api/feedback/%s" % fid,
                          json={"comment": "x", "status": "resolved", "resolved_at": 1})
        assert resp.status_code == 200
        rec = manager.get_feedback(fid)
        assert rec.status == "pending" and rec.resolved_at is None

    def test_已解决_409(self, client, manager):
        fid = _seed(manager)
        manager.resolve_feedback(fid)
        resp = client.put("/api/feedback/%s" % fid, json={"comment": "x"})
        assert resp.status_code == 409
        assert resp.get_json()["code"] == "ALREADY_RESOLVED"

    def test_不存在_404(self, client):
        resp = client.put("/api/feedback/nope", json={"comment": "x"})
        assert resp.status_code == 404
        assert resp.get_json()["code"] == "NOT_FOUND"

    def test_空字段_400(self, client, manager):
        fid = _seed(manager)
        resp = client.put("/api/feedback/%s" % fid, json={})
        assert resp.status_code == 400
        assert resp.get_json()["code"] == "NO_FIELDS"
