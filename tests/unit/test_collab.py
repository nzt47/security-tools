# -*- coding: utf-8 -*-
"""DSH ↔ 云枢 协作层单测：台账 / git 快照 / 提示块 / 工具 / 插件接口。
"""
from __future__ import annotations

import json

import pytest
from flask import Flask

import agent.collab.git_activity as ga
import agent.collab.ledger as ledger
from agent.collab import context_block
from agent.tools import collab_tools


@pytest.fixture()
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(ledger, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(ga, "REPO_ROOT", tmp_path)
    return tmp_path


class TestLedger:
    def test_双方互写_未读与回执(self, root):
        m1 = ledger.append_message("交接已完成", "第 19 份提示词已写好", author="dsh",
                                   to="yunshu", kind="handoff", root=root)
        assert m1["id"] and m1["author"] == "dsh" and m1["kind"] == "handoff"
        assert len(ledger.unread_for("yunshu", root=root)) == 1
        assert ledger.unread_for("dsh", root=root) == []
        # 云枢回复：自动给原消息回执
        m2 = ledger.append_message("收到", "我去看", author="yunshu", to="dsh",
                                   kind="answer", reply_to=m1["id"], root=root)
        assert m2["reply_to"] == m1["id"]
        assert ledger.unread_for("yunshu", root=root) == []
        assert len(ledger.unread_for("dsh", root=root)) == 1
        msgs = ledger.all_messages(root=root)
        assert msgs[0]["read_by"] == ["yunshu"]
        # dsh 读云枢回复
        assert ledger.ack_messages("dsh", [m2["id"]], root=root) == 1
        assert ledger.unread_for("dsh", root=root) == []
        assert ledger.ack_messages("dsh", [m2["id"]], root=root) == 0

    def test_按侧过滤与限制条数(self, root):
        for i in range(4):
            ledger.append_message("t%d" % i, "b", author="dsh", to="yunshu", root=root)
        rows = ledger.read_messages(side="yunshu", limit=2, root=root)
        assert [r["title"] for r in rows] == ["t2", "t3"]
        assert len(ledger.read_messages(side="owner", limit=10, root=root)) == 0

    def test_参数校验与坏行跳过(self, root):
        with pytest.raises(ValueError):
            ledger.append_message("t", "b", author="nobody", root=root)
        with pytest.raises(ValueError):
            ledger.append_message("t", "b", to="bad", root=root)
        with pytest.raises(ValueError):
            ledger.append_message("", "", root=root)
        p = ledger.ledger_path(root)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{bad json\n", encoding="utf-8")
        ledger.append_message("ok", "body", root=root)
        assert len(ledger.all_messages(root=root)) == 1


class TestGitActivity:
    def _fake_git(self, monkeypatch):
        replies = {
            ("rev-parse", "--short", "HEAD"): (0, "abc1234"),
            ("rev-parse", "HEAD"): (0, "abc1234" + "0" * 33),
            ("rev-parse", "--abbrev-ref", "HEAD"): (0, "master"),
            ("log", "-1", "--pretty=%cI%x09%s"): (0, "2026-12-15T20:00:00+08:00\tfeat: x"),
            ("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}"): (0, "origin/master"),
            ("rev-list", "--left-right", "--count", "@{upstream}...HEAD"): (0, "2\t1"),
            ("status", "--porcelain"): (0, " M a.py\n?? b.txt"),
            ("log", "-3", "--pretty=%h%x09%cI%x09%s"): (
                0, "abc1234\t2026-12-15T20:00:00+08:00\tfeat: x\ndef5678\t2026-12-15T19:00:00+08:00\tdocs: y"),
        }

        def _fake(base, args, *, timeout=5.0):
            return replies.get(tuple(args), (1, ""))

        monkeypatch.setattr(ga, "_run_git", _fake)

    def test_git_快照解析(self, root, monkeypatch):
        self._fake_git(monkeypatch)
        snap = ga.git_snapshot(root, recent=3)
        assert snap["branch"] == "master" and snap["head"] == "abc1234"
        assert snap["ahead"] == 1 and snap["behind"] == 2
        assert snap["tracked_dirty"] == 1 and snap["untracked"] == 1
        assert len(snap["commits"]) == 2 and snap["commits"][0]["hash"] == "abc1234"

    def test_ci_快照与渲染主流程(self, root, monkeypatch):
        self._fake_git(monkeypatch)
        (root / "data" / "ci").mkdir(parents=True)
        (root / "data" / "ci" / "status.json").write_text(json.dumps({
            "synced_at": "2026-12-15T20:00:00+08:00", "source": "gh run list",
            "repo": "o/r",
            "runs": [
                {"workflow": "CodeQL", "status": "completed", "conclusion": "success",
                 "title": "x", "database_id": 1},
                {"workflow": ga.MAIN_CI_WORKFLOW, "status": "completed",
                 "conclusion": "success", "title": "feat", "database_id": 2,
                 "branch": "master"},
            ]}, ensure_ascii=False), encoding="utf-8")
        snap = ga.snapshot(root, cache_ttl=0)
        assert snap["ci"]["main"]["id"] == 2
        text = ga.render_text(snap)
        assert "仓库：master @ abc1234" in text
        assert "未提交 tracked 1 项" in text
        assert "相对 origin/master：领先 1 / 落后 2" in text
        assert "CI 主流程：run 2 success" in text
        assert "仓库：" in text

    def test_ci_主流程只认_master_分支(self, root, monkeypatch):
        """2026-12-17：dependabot PR 分支的主流程 run 不得冒充主流程。"""
        self._fake_git(monkeypatch)
        (root / "data" / "ci").mkdir(parents=True)
        (root / "data" / "ci" / "status.json").write_text(json.dumps({
            "synced_at": "2026-12-17T12:00:00+08:00", "source": "gh run list",
            "repo": "o/r",
            "runs": [
                {"workflow": ga.MAIN_CI_WORKFLOW, "status": "completed",
                 "conclusion": "success", "title": "bump vite", "database_id": 3,
                 "branch": "dependabot/npm_and_yarn/yunshu-ui/ab4088e3aa"},
                {"workflow": ga.MAIN_CI_WORKFLOW, "status": "completed",
                 "conclusion": "success", "title": "feat: prod", "database_id": 2,
                 "branch": "master"},
            ]}, ensure_ascii=False), encoding="utf-8")
        snap = ga.snapshot(root, cache_ttl=0)
        assert snap["ci"]["main"]["id"] == 2
        assert snap["ci"]["main"]["branch"] == "master"

    def test_ci_主流程只有PR分支时如实未见(self, root, monkeypatch):
        self._fake_git(monkeypatch)
        (root / "data" / "ci").mkdir(parents=True)
        (root / "data" / "ci" / "status.json").write_text(json.dumps({
            "synced_at": "2026-12-17T12:00:00+08:00", "source": "gh run list",
            "repo": "o/r",
            "runs": [
                {"workflow": ga.MAIN_CI_WORKFLOW, "status": "completed",
                 "conclusion": "success", "title": "bump vite", "database_id": 3,
                 "branch": "dependabot/npm_and_yarn/yunshu-ui/ab4088e3aa"},
            ]}, ensure_ascii=False), encoding="utf-8")
        snap = ga.snapshot(root, cache_ttl=0)
        assert snap["ci"]["main"] is None
        assert "未见主流程" in ga.render_text(snap)

    def test_ci_优先用同步侧写入的_main_run(self, root, monkeypatch):
        """同步侧单独取的 main_run 即使不在最近 runs 窗口内也生效。"""
        self._fake_git(monkeypatch)
        (root / "data" / "ci").mkdir(parents=True)
        (root / "data" / "ci" / "status.json").write_text(json.dumps({
            "synced_at": "2026-12-17T12:00:00+08:00", "source": "gh run list",
            "repo": "o/r",
            "runs": [
                {"workflow": ga.MAIN_CI_WORKFLOW, "status": "completed",
                 "conclusion": "success", "title": "bump vite", "database_id": 3,
                 "branch": "dependabot/npm_and_yarn/yunshu-ui/ab4088e3aa"},
            ],
            "main_run": {"workflow": ga.MAIN_CI_WORKFLOW, "status": "completed",
                         "conclusion": "success", "title": "feat: prod",
                         "database_id": 9, "branch": "master"},
        }, ensure_ascii=False), encoding="utf-8")
        snap = ga.snapshot(root, cache_ttl=0)
        assert snap["ci"]["main"]["id"] == 9
        assert "CI 主流程：run 9 success" in ga.render_text(snap)

    def test_非git目录不抛(self, tmp_path):
        snap = ga.git_snapshot(tmp_path)
        assert snap["error"] == "not_a_git_repo"
        assert "git 状态不可用" in ga.render_text({"git": snap, "ci": None})


class TestContextBlock:
    def test_提示块含_仓库_台账_未读_回复方式(self, root, monkeypatch):
        monkeypatch.setattr(ga, "snapshot", lambda root=None, **kw: {
            "git": {"branch": "master", "head": "abc1234", "head_subject": "feat",
                    "tracked_dirty": 0, "untracked": 0, "upstream": "origin/master",
                    "ahead": 0, "behind": 0, "commits": []},
            "ci": None,
        })
        ledger.append_message("来对一下", "第 19 份交接", author="dsh", to="yunshu", root=root)
        block = context_block.build_prompt_block(side="yunshu", root=root)
        assert "## 与 DSH 协作" in block
        assert "master @ abc1234" in block
        assert "未读 1" in block and "来对一下" in block
        assert "collab_write" in block and "reply_to" in block

    def test_无消息时也能生成(self, root, monkeypatch):
        monkeypatch.setattr(ga, "snapshot", lambda root=None, **kw: {"git": {"error": "not_a_git_repo"}, "ci": None})
        block = context_block.build_prompt_block(side="yunshu", root=root)
        assert "暂无留言（未读 0）" in block


class TestCollabTool:
    def test_run_write_写入以_yunshu_作者(self, root):
        res = collab_tools.run_write(to="dsh", kind="answer", title="答复", body="好的",
                                     reply_to="", refs=["abc"])
        assert res["ok"]
        rows = ledger.all_messages(root=root)
        assert rows[-1]["author"] == "yunshu" and rows[-1]["refs"] == ["abc"]

    def test_run_write_非法_to_返回错误不抛(self, root):
        res = collab_tools.run_write(to="bad", body="x")
        assert res["ok"] is False and "to" in res["error"]


class TestPlugin:
    @pytest.fixture()
    def client(self, root, monkeypatch):
        import agent.server_auth as sa
        import plugins.collab as pc
        monkeypatch.setenv("FLASK_API_TOKEN", "test-token")
        monkeypatch.setattr(sa, "_API_TOKEN_ENABLED", True)
        app = Flask(__name__)
        app.register_blueprint(pc.bp)
        return app.test_client()

    AUTH = {"Authorization": "Bearer test-token"}

    def test_写接口鉴权(self, client):
        r = client.post("/api/collab/messages", json={"title": "t", "body": "b"})
        assert r.status_code == 401
        assert client.get("/api/collab/status").status_code == 200

    def test_写入_列表_回执_状态(self, client, root):
        r = client.post("/api/collab/messages",
                        json={"author": "dsh", "to": "yunshu", "kind": "handoff",
                              "title": "交接", "body": "看这里"}, headers=self.AUTH)
        j = r.get_json()
        assert r.status_code == 200 and j["ok"]
        mid = j["message"]["id"]
        rows = client.get("/api/collab/messages?side=yunshu").get_json()
        assert rows["count"] == 1 and rows["messages"][0]["id"] == mid
        unread = client.get("/api/collab/messages?side=yunshu&unread=1").get_json()
        assert unread["count"] == 1
        ack = client.post("/api/collab/messages/%s/ack" % mid, json={"side": "yunshu"},
                          headers=self.AUTH)
        assert ack.status_code == 200 and ack.get_json()["added"] == 1
        assert client.get("/api/collab/messages?side=yunshu&unread=1").get_json()["count"] == 0
        st = client.get("/api/collab/status?side=yunshu").get_json()
        assert st["ok"] and "git_text" in st and st["unread"] == 0

    def test_参数错误返回_400(self, client):
        r = client.post("/api/collab/messages", json={"title": "t", "body": "b", "to": "bad"},
                        headers=self.AUTH)
        assert r.status_code == 400
