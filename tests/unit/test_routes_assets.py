"""资产管理 API 路由单元测试

覆盖 agent/server_routes/routes_assets.py 的全部路由与辅助函数:
  - overview / list / add / delete（8 类资产，文件型 + 非文件型）
  - backup / backup list / backup delete / restore / export
  - _read_json_file / _write_json_file / _get_non_file_items 各分支

设计原则: 用 Flask test_client 真实触发路由, tmp_path + monkeypatch 隔离
ASSETS_DIR / BACKUPS_DIR（不触碰真实 data/ 目录）, state.skills_mgr 用
SimpleNamespace fake 对象, 无需真实子系统。
"""
# pylint: disable=redefined-outer-name,missing-function-docstring,protected-access

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from flask import Flask

from agent.server_routes import routes_assets
from agent.server_routes.routes_assets import (
    ALL_CATEGORIES,
    FILE_BASED_CATEGORIES,
    register_routes,
    _read_json_file,
    _write_json_file,
    _get_non_file_items,
)


def _write_asset(tmp_path, cat, items):
    """向测试用 ASSETS_DIR 写入指定类别的资产 JSON 文件"""
    path = tmp_path / "assets" / f"{cat}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def client(tmp_path, monkeypatch):
    """构建注册了资产路由的 Flask test_client, 数据目录隔离到 tmp_path"""
    monkeypatch.setattr(routes_assets, "ASSETS_DIR", tmp_path / "assets")
    monkeypatch.setattr(routes_assets, "BACKUPS_DIR", tmp_path / "backups")
    skills_mgr = SimpleNamespace(get_all=lambda: [
        {"id": "s1", "name": "技能1", "description": "d1", "enabled": True},
        {"id": "s2", "name": "技能2", "description": "d2", "enabled": False},
    ])
    state = SimpleNamespace(skills_mgr=skills_mgr)
    app = Flask(__name__)
    app.config["TESTING"] = True
    register_routes(app, state)
    return app.test_client()


# ═══════════════════════════════════════════════════════════
#  文件读写辅助函数
# ═══════════════════════════════════════════════════════════

class TestReadJsonFile:
    """_read_json_file 各分支"""

    def test_missing_file_returns_empty(self, tmp_path):
        """文件不存在时应返回空列表"""
        assert _read_json_file(tmp_path / "nope.json") == []

    def test_valid_json(self, tmp_path):
        """合法 JSON 应原样返回"""
        p = tmp_path / "a.json"
        p.write_text('[{"id": 1}]', encoding="utf-8")
        assert _read_json_file(p) == [{"id": 1}]

    def test_invalid_json_returns_empty(self, tmp_path):
        """JSON 解析失败应返回空列表"""
        p = tmp_path / "bad.json"
        p.write_text("{not json", encoding="utf-8")
        assert _read_json_file(p) == []

    def test_oserror_returns_empty(self, tmp_path):
        """读取抛 OSError 应返回空列表"""
        p = MagicMock()
        p.exists.return_value = True
        p.read_text.side_effect = OSError("io error")
        assert _read_json_file(p) == []


class TestWriteJsonFile:
    """_write_json_file"""

    def test_writes_file_with_parents(self, tmp_path):
        """应递归创建父目录并以 UTF-8 写入 JSON"""
        target = tmp_path / "nested" / "dir" / "x.json"
        _write_json_file(target, [{"a": 1}])
        assert json.loads(target.read_text(encoding="utf-8")) == [{"a": 1}]


class TestGetNonFileItems:
    """_get_non_file_items 非文件型资产获取"""

    def test_skills_with_manager(self):
        """skills 且 skills_mgr 存在时返回映射后的技能列表"""
        state = SimpleNamespace(skills_mgr=SimpleNamespace(get_all=lambda: [
            {"id": "s1", "name": "n", "description": "d", "enabled": True},
        ]))
        items = _get_non_file_items("skills", state)
        assert items == [{
            "id": "s1", "title": "n", "name": "n", "description": "d",
            "enabled": True, "category": "skills", "source": "system",
        }]

    def test_skills_without_manager(self):
        """skills 但 skills_mgr 为 None 时应返回空列表"""
        state = SimpleNamespace(skills_mgr=None)
        assert _get_non_file_items("skills", state) == []

    def test_non_skills_category_empty_when_no_source(self, tmp_path, monkeypatch):
        """memory 在无 memory_mgr 且无本地账本时应返回空列表"""
        monkeypatch.setattr(routes_assets, "ASSETS_DIR", tmp_path / "assets")
        state = SimpleNamespace(skills_mgr=SimpleNamespace(get_all=lambda: []), memory_mgr=None)
        assert _get_non_file_items("memory", state) == []

    def test_memory_与记忆管理同源被映射(self, tmp_path, monkeypatch):
        """记忆真源 = MemoryManager._storage（与「记忆管理」同一份），标 source=system"""
        storage = SimpleNamespace(load_recent_messages=lambda limit=50: [
            {"role": "user", "content": "第一行\n第二行", "timestamp": "2026-01-01T00:00:00"},
            {"role": "assistant", "content": "", "timestamp": "2026-01-02T00:00:00"},
        ])
        monkeypatch.setattr(routes_assets, "ASSETS_DIR", tmp_path / "assets")
        state = SimpleNamespace(skills_mgr=None, memory_mgr=SimpleNamespace(_storage=storage))
        items = _get_non_file_items("memory", state)
        assert [i["description"] for i in items] == ["user", "assistant"]
        assert items[0]["title"] == "第一行"
        assert items[0]["source"] == "system"

    def test_本地补录与真实条目合并(self, tmp_path, monkeypatch):
        """本地账本条目（source=local）与真实条目合并返回"""
        monkeypatch.setattr(routes_assets, "ASSETS_DIR", tmp_path / "assets")
        _write_asset(tmp_path, "memory", [{"id": "local1", "title": "本地补录"}])
        items = _get_non_file_items("memory", SimpleNamespace(skills_mgr=None, memory_mgr=None))
        assert [i["id"] for i in items] == ["local1"]
        assert items[0]["source"] == "local"

    def test_manager_raises_returns_empty(self):
        """skills_mgr 抛异常应被捕获并返回空列表"""
        def boom():
            raise RuntimeError("boom")
        state = SimpleNamespace(skills_mgr=SimpleNamespace(get_all=boom))
        assert _get_non_file_items("skills", state) == []


# ═══════════════════════════════════════════════════════════
#  overview / list
# ═══════════════════════════════════════════════════════════

class TestOverview:
    """GET /api/assets/overview"""

    def test_overview_counts(self, client, tmp_path):
        """应统计 8 类资产数量（文件型读 JSON, 非文件型走子系统）"""
        _write_asset(tmp_path, "habits", [{"id": "h1"}, {"id": "h2"}])
        _write_asset(tmp_path, "inspires", [])
        resp = client.get("/api/assets/overview")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["ok"] is True
        ov = data["overview"]
        assert ov["habits"] == 2
        assert ov["inspires"] == 0
        assert ov["skills"] == 2  # 来自 fake skills_mgr
        # total 是各分类数量之和（不含 total 键自身）
        assert ov["total"] == sum(v for k, v in ov.items() if k != "total")

    def test_overview_error(self, client, monkeypatch):
        """统计过程抛异常应返回 500"""
        monkeypatch.setattr(routes_assets, "_read_json_file",
                            MagicMock(side_effect=RuntimeError("boom")))
        resp = client.get("/api/assets/overview")
        assert resp.status_code == 500
        assert resp.get_json()["ok"] is False


class TestMemoryTruth:
    """记忆数据「两栏真源」（2026-12-12 方案 C）

    Owner 反馈 #53：卡片上的 18 条是**对话缓冲**（摘要压缩后清空重建），不是长期记忆。
    这里钉四件：
      ① 两栏来源不同（buffer=messages.jsonl / long_term=long_term.db + 向量库）；
      ② 取不到时是 None（前端显示「—」），**不折算 0**；
      ③ 旧 JSON 不是数组 / 坏了 ⇒ 也是 None；
      ④ overview["memory"] 口径不变（仍=对话缓冲条数，8 类总数照旧）。
    """

    @staticmethod
    def _make_dbs(tmp_path):
        con = sqlite3.connect(tmp_path / "long_term.db")
        con.execute("CREATE TABLE long_term_memory (id INTEGER PRIMARY KEY, content TEXT)")
        con.executemany("INSERT INTO long_term_memory (content) VALUES (?)",
                        [("a",), ("b",), ("c",)])
        con.commit()
        con.close()
        con = sqlite3.connect(tmp_path / "vec.db")
        con.execute("CREATE TABLE vec_agent_memory_rowids (rowid INTEGER PRIMARY KEY, id TEXT)")
        con.executemany("INSERT INTO vec_agent_memory_rowids (id) VALUES (?)",
                        [("v%d" % i,) for i in range(7)])
        con.commit()
        con.close()

    def test_two_columns_are_different_sources(self, tmp_path, monkeypatch):
        """左栏对话缓冲、右栏长记忆+向量：三个数各来自不同真源"""
        self._make_dbs(tmp_path)
        monkeypatch.setattr(routes_assets, "MEMORY_LONG_TERM_DB", tmp_path / "long_term.db")
        monkeypatch.setattr(routes_assets, "MEMORY_VECTOR_DB", tmp_path / "vec.db")
        monkeypatch.setattr(routes_assets, "MEMORY_LEGACY_JSON", tmp_path / "legacy.json")
        storage = SimpleNamespace(load_recent_messages=lambda limit=0: [{"content": "x"}, {"content": "y"}])
        state = SimpleNamespace(memory_mgr=SimpleNamespace(_storage=storage))

        truth = routes_assets._memory_truth(state)

        assert truth["buffer"]["count"] == 2
        assert truth["long_term"]["count"] == 3
        assert truth["long_term"]["vector_count"] == 7
        assert truth["legacy_json"]["count"] is None       # 旧 JSON 不存在
        # 两栏必须是**不同来源**（同源就等于又退回"一张卡一个数"）
        assert truth["buffer"]["source"] != truth["long_term"]["source"]
        assert "long_term.db" in truth["long_term"]["source"]
        assert "对话缓冲" in truth["buffer"]["basis"]
        assert "长期记忆" in truth["long_term"]["basis"]

    def test_missing_sources_are_none_not_zero(self, tmp_path, monkeypatch):
        """取不到 ⇒ None（页面显示「—」），不折算 0"""
        monkeypatch.setattr(routes_assets, "MEMORY_LONG_TERM_DB", tmp_path / "nope.db")
        monkeypatch.setattr(routes_assets, "MEMORY_VECTOR_DB", tmp_path / "nope2.db")
        monkeypatch.setattr(routes_assets, "MEMORY_LEGACY_JSON", tmp_path / "nope.json")

        truth = routes_assets._memory_truth(SimpleNamespace(memory_mgr=None))

        assert truth["buffer"]["count"] is None
        assert truth["long_term"]["count"] is None
        assert truth["long_term"]["vector_count"] is None
        assert truth["legacy_json"]["count"] is None

    def test_legacy_json_bad_shape_is_none(self, tmp_path, monkeypatch):
        """旧 JSON 坏了 / 不是数组 ⇒ None，不当 0"""
        p = tmp_path / "legacy.json"
        p.write_text("{not-a-list", encoding="utf-8")
        monkeypatch.setattr(routes_assets, "MEMORY_LEGACY_JSON", p)
        monkeypatch.setattr(routes_assets, "MEMORY_LONG_TERM_DB", tmp_path / "n1.db")
        monkeypatch.setattr(routes_assets, "MEMORY_VECTOR_DB", tmp_path / "n2.db")

        truth = routes_assets._memory_truth(SimpleNamespace(memory_mgr=None))

        assert truth["legacy_json"]["count"] is None

    def test_overview_carries_both_columns(self, client, tmp_path, monkeypatch):
        """端点层：memory_truth 随 overview 一起给，且 overview["memory"] 口径不变"""
        self._make_dbs(tmp_path)
        monkeypatch.setattr(routes_assets, "MEMORY_LONG_TERM_DB", tmp_path / "long_term.db")
        monkeypatch.setattr(routes_assets, "MEMORY_VECTOR_DB", tmp_path / "vec.db")
        monkeypatch.setattr(routes_assets, "MEMORY_LEGACY_JSON", tmp_path / "legacy.json")

        resp = client.get("/api/assets/overview")
        data = resp.get_json()

        assert data["ok"] is True
        mt = data["memory_truth"]
        assert set(mt) == {"buffer", "long_term", "legacy_json"}
        assert mt["long_term"]["count"] == 3
        # client fixture 没有 memory_mgr ⇒ 缓冲是「未知」而不是 0
        assert mt["buffer"]["count"] is None
        # 8 类计数的口径不变（memory 仍=对话缓冲，缺省 0，总数照旧）
        assert data["overview"]["memory"] == 0
        assert data["overview"]["total"] == sum(
            v for k, v in data["overview"].items() if k != "total")


class TestList:
    """GET /api/assets/<category>"""

    def test_file_based_list_fills_defaults(self, client, tmp_path):
        """文件类资产应补齐 id/title/type/category 默认值"""
        _write_asset(tmp_path, "habits", [
            {"name": "a"},                # 无 id/title → 补 id, title=name
            {"id": "h2", "target": "tg"}, # 无 title → title=target
            {"id": "h3"},                 # 无 title → title=id
            {"id": "h4", "title": "T4"},  # 已具备 → 不覆盖
        ])
        resp = client.get("/api/assets/habits")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["count"] == 4
        items = data["items"]
        assert items[0]["id"] == "habits_0"
        assert items[0]["title"] == "a"
        assert items[0]["type"] == "habits"
        assert items[0]["category"] == "habits"
        assert items[1]["title"] == "tg"
        assert items[2]["title"] == "h3"
        assert items[3]["title"] == "T4"

    def test_non_file_list(self, client):
        """非文件类（skills）应走子系统获取并补默认字段"""
        resp = client.get("/api/assets/skills")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["count"] == 2
        assert data["items"][0]["title"] == "技能1"
        assert data["items"][0]["type"] == "skills"
        assert data["items"][0]["category"] == "skills"

    def test_list_error(self, client, monkeypatch):
        """获取过程抛异常应返回 500"""
        monkeypatch.setattr(routes_assets, "_get_non_file_items",
                            MagicMock(side_effect=RuntimeError("boom")))
        resp = client.get("/api/assets/memory")
        assert resp.status_code == 500
        assert resp.get_json()["ok"] is False


# ═══════════════════════════════════════════════════════════
#  add / delete
# ═══════════════════════════════════════════════════════════

class TestAdd:
    """POST /api/assets/<category>"""

    def test_add_non_file_category_writes_local_ledger(self, client, tmp_path):
        """非文件类（skills）也能添加：写入本地补录账本，不动真实子系统"""
        resp = client.post("/api/assets/skills", json={"name": "x"})
        assert resp.status_code == 200
        assert resp.get_json()["item"]["source"] == "local"
        saved = json.loads((tmp_path / "assets" / "skills.json").read_text(encoding="utf-8"))
        assert saved[0]["name"] == "x"

    def test_add_unknown_category_rejected(self, client):
        """未知类别应返回 400"""
        resp = client.post("/api/assets/nope", json={"name": "x"})
        assert resp.status_code == 400
        assert "未知类别" in resp.get_json()["error"]

    def test_add_success(self, client, tmp_path):
        """文件类添加成功应返回新项并落盘"""
        resp = client.post("/api/assets/habits", json={"name": "晨跑", "score": 3})
        assert resp.status_code == 200
        data = resp.get_json()
        item = data["item"]
        assert item["id"].startswith("habits_")
        assert item["created_at"]
        assert item["name"] == "晨跑"
        saved = json.loads((tmp_path / "assets" / "habits.json").read_text(encoding="utf-8"))
        assert len(saved) == 1
        assert saved[0]["id"] == item["id"]

    def test_add_error(self, client, monkeypatch):
        """写入失败应返回 500"""
        monkeypatch.setattr(routes_assets, "_write_json_file",
                            MagicMock(side_effect=OSError("disk full")))
        resp = client.post("/api/assets/habits", json={"name": "x"})
        assert resp.status_code == 500
        assert resp.get_json()["ok"] is False


class TestDelete:
    """DELETE /api/assets/<category>/<item_id>"""

    def test_delete_real_subsystem_item_not_in_ledger(self, client):
        """真实子系统条目不在本地账本 ⇒ 404（提示去对应页面）"""
        resp = client.delete("/api/assets/skills/s1")
        assert resp.status_code == 404
        assert "本地账本" in resp.get_json()["error"]

    def test_delete_local_ledger_item(self, client, tmp_path):
        """本地补录条目可删除"""
        client.post("/api/assets/skills", json={"name": "x"})
        item_id = json.loads((tmp_path / "assets" / "skills.json").read_text(encoding="utf-8"))[0]["id"]
        resp = client.delete(f"/api/assets/skills/{item_id}")
        assert resp.status_code == 200
        assert json.loads((tmp_path / "assets" / "skills.json").read_text(encoding="utf-8")) == []

    def test_delete_not_found(self, client, tmp_path):
        """删除不存在的项应返回 404"""
        _write_asset(tmp_path, "habits", [{"id": "h1"}])
        resp = client.delete("/api/assets/habits/nope")
        assert resp.status_code == 404
        assert resp.get_json()["ok"] is False

    def test_delete_by_id(self, client, tmp_path):
        """按 id 删除成功应返回 200 并更新文件"""
        _write_asset(tmp_path, "habits", [{"id": "h1"}, {"id": "h2"}])
        resp = client.delete("/api/assets/habits/h1")
        assert resp.status_code == 200
        assert resp.get_json()["ok"] is True
        saved = json.loads((tmp_path / "assets" / "habits.json").read_text(encoding="utf-8"))
        assert [i["id"] for i in saved] == ["h2"]

    def test_delete_by_name_or_title(self, client, tmp_path):
        """无 id 的项可按 name / title 匹配删除"""
        _write_asset(tmp_path, "habits", [{"name": "n1"}, {"title": "t1"}])
        resp = client.delete("/api/assets/habits/n1")
        assert resp.status_code == 200
        resp = client.delete("/api/assets/habits/t1")
        assert resp.status_code == 200
        saved = json.loads((tmp_path / "assets" / "habits.json").read_text(encoding="utf-8"))
        assert saved == []

    def test_delete_error(self, client, monkeypatch):
        """读取失败应返回 500"""
        monkeypatch.setattr(routes_assets, "_read_json_file",
                            MagicMock(side_effect=RuntimeError("boom")))
        resp = client.delete("/api/assets/habits/h1")
        assert resp.status_code == 500


class TestUpdate:
    """PUT /api/assets/<category>/<item_id>（编辑本地账本条目）"""

    def test_update_local_item(self, client, tmp_path):
        """改 title/description 后落盘，并写入 updated_at"""
        _write_asset(tmp_path, "habits", [{"id": "h1", "title": "旧", "source": "local"}])
        resp = client.put("/api/assets/habits/h1", json={"title": "新", "description": "说明"})
        assert resp.status_code == 200
        assert resp.get_json()["item"]["title"] == "新"
        saved = json.loads((tmp_path / "assets" / "habits.json").read_text(encoding="utf-8"))
        assert saved[0]["title"] == "新"
        assert saved[0]["description"] == "说明"
        assert saved[0]["updated_at"], "编辑必须留 updated_at（与 created_at 区分）"

    def test_update_only_whitelisted_fields(self, client, tmp_path):
        """source / id / created_at 不可被编辑（否则本地条目能伪装成子系统条目）"""
        _write_asset(tmp_path, "habits", [{"id": "h1", "title": "旧", "source": "local"}])
        resp = client.put("/api/assets/habits/h1",
                          json={"title": "新", "source": "system", "id": "hacked"})
        assert resp.status_code == 200
        saved = json.loads((tmp_path / "assets" / "habits.json").read_text(encoding="utf-8"))
        assert saved[0]["source"] == "local" and saved[0]["id"] == "h1"

    def test_update_requires_a_field(self, client, tmp_path):
        """空 body / 只有未知字段 ⇒ 400，不去动账本"""
        _write_asset(tmp_path, "habits", [{"id": "h1", "title": "旧"}])
        assert client.put("/api/assets/habits/h1", json={}).status_code == 400
        assert client.put("/api/assets/habits/h1", json={"source": "system"}).status_code == 400

    def test_update_not_found(self, client, tmp_path):
        """子系统条目 / 不存在的 id ⇒ 404（只读，去对应页面改）"""
        _write_asset(tmp_path, "habits", [{"id": "h1"}])
        resp = client.put("/api/assets/habits/nope", json={"title": "x"})
        assert resp.status_code == 404
        assert "只读" in resp.get_json()["error"]

    def test_update_unknown_category(self, client):
        """未知类别 ⇒ 400"""
        assert client.put("/api/assets/nope/x", json={"title": "x"}).status_code == 400


# ═══════════════════════════════════════════════════════════
#  backup / restore / export
# ═══════════════════════════════════════════════════════════

class TestBackup:
    """POST /api/assets/backup"""

    def test_backup_all_file_categories(self, client, tmp_path):
        """未指定类别时应备份全部文件类资产"""
        _write_asset(tmp_path, "habits", [{"id": "h1"}])
        resp = client.post("/api/assets/backup", json={})
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["ok"] is True
        backup_id = data["backup_id"]
        assert backup_id.startswith("assets_backup_")
        backup_file = tmp_path / "backups" / f"{backup_id}.json"
        assert backup_file.exists()
        content = json.loads(backup_file.read_text(encoding="utf-8"))
        assert set(content.keys()) == set(ALL_CATEGORIES)
        assert content["habits"] == [{"id": "h1"}]

    def test_backup_selected_categories(self, client, tmp_path):
        """指定类别备份时只含所选类别（现含非文件类的本地账本）"""
        _write_asset(tmp_path, "habits", [{"id": "h1"}])
        resp = client.post("/api/assets/backup", json={"categories": ["habits", "skills"]})
        assert resp.status_code == 200
        backup_file = tmp_path / "backups" / f"{resp.get_json()['backup_id']}.json"
        content = json.loads(backup_file.read_text(encoding="utf-8"))
        assert set(content.keys()) == {"habits", "skills"}

    def test_backup_error(self, client, monkeypatch):
        """读取资产失败应返回 500"""
        monkeypatch.setattr(routes_assets, "_read_json_file",
                            MagicMock(side_effect=RuntimeError("boom")))
        resp = client.post("/api/assets/backup", json={})
        assert resp.status_code == 500


class TestBackupList:
    """GET /api/assets/backup/list"""

    def test_empty_backups(self, client):
        """无备份时应返回空列表"""
        resp = client.get("/api/assets/backup/list")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["ok"] is True
        assert data["backups"] == []

    def test_list_with_backups(self, client, tmp_path):
        """有备份时应列出类别、文件数与大小（含静态路由优先匹配验证）"""
        _write_asset(tmp_path, "habits", [{"id": "h1"}, {"id": "h2"}])
        client.post("/api/assets/backup", json={})
        resp = client.get("/api/assets/backup/list")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["count"] == 1
        b = data["backups"][0]
        assert b["backup_id"].startswith("assets_backup_")
        assert set(b["categories"]) == set(ALL_CATEGORIES)
        assert b["file_count"] == 2  # habits 2 条, 其余空
        assert b["size_bytes"] > 0

    def test_non_dict_backup_file(self, client, tmp_path):
        """备份文件内容非 dict（损坏/旧格式）时 categories/file_count 兜底为空"""
        backups = tmp_path / "backups"
        backups.mkdir(parents=True, exist_ok=True)
        (backups / "assets_backup_x.json").write_text("[]", encoding="utf-8")
        resp = client.get("/api/assets/backup/list")
        assert resp.status_code == 200
        b = resp.get_json()["backups"][0]
        assert b["categories"] == []
        assert b["file_count"] == 0

    def test_list_error(self, client, tmp_path, monkeypatch):
        """备份目录不可用（指向已存在文件）时应返回 500"""
        blocker = tmp_path / "blocker"
        blocker.write_text("x", encoding="utf-8")
        monkeypatch.setattr(routes_assets, "BACKUPS_DIR", blocker)
        resp = client.get("/api/assets/backup/list")
        assert resp.status_code == 500
        assert resp.get_json()["ok"] is False


class TestBackupDelete:
    """DELETE /api/assets/backup/<backup_id>"""

    def test_delete_missing(self, client):
        """删除不存在的备份应返回 404"""
        resp = client.delete("/api/assets/backup/nope")
        assert resp.status_code == 404

    def test_delete_success(self, client, tmp_path):
        """删除成功应返回 200 并移除文件"""
        client.post("/api/assets/backup", json={})
        backup_file = next((tmp_path / "backups").glob("assets_backup_*.json"))
        resp = client.delete(f"/api/assets/backup/{backup_file.stem}")
        assert resp.status_code == 200
        assert resp.get_json()["ok"] is True
        assert not backup_file.exists()

    def test_delete_error(self, client, tmp_path, monkeypatch):
        """文件删除抛异常应返回 500"""
        backups = tmp_path / "backups"
        backups.mkdir(parents=True, exist_ok=True)
        (backups / "assets_backup_x.json").write_text("{}", encoding="utf-8")
        monkeypatch.setattr(Path, "unlink", MagicMock(side_effect=OSError("denied")))
        resp = client.delete("/api/assets/backup/assets_backup_x")
        assert resp.status_code == 500


class TestRestore:
    """POST /api/assets/restore"""

    def test_missing_backup_id(self, client):
        """缺少 backup_id 应返回 400"""
        resp = client.post("/api/assets/restore", json={})
        assert resp.status_code == 400

    def test_backup_not_found(self, client):
        """备份不存在应返回 404"""
        resp = client.post("/api/assets/restore", json={"backup_id": "nope"})
        assert resp.status_code == 404

    def test_restore_writes_all_categories(self, client, tmp_path):
        """恢复成功应写回所有类别的本地账本（含 memory 等非文件类的本地条目）"""
        backups = tmp_path / "backups"
        backups.mkdir(parents=True, exist_ok=True)
        (backups / "assets_backup_b1.json").write_text(json.dumps({
            "habits": [{"id": "h1"}],
            "memory": [{"id": "m1"}],  # 非文件类别 → 写回其本地账本
        }, ensure_ascii=False), encoding="utf-8")
        _write_asset(tmp_path, "habits", [{"id": "old"}])  # 制造被改坏的资产
        resp = client.post("/api/assets/restore", json={"backup_id": "assets_backup_b1"})
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["ok"] is True
        assert data["result"]["restored_files"] == ["habits", "memory"]
        assert data["result"]["restored_count"] == 2
        saved = json.loads((tmp_path / "assets" / "habits.json").read_text(encoding="utf-8"))
        assert saved == [{"id": "h1"}]
        assert json.loads((tmp_path / "assets" / "memory.json").read_text(encoding="utf-8")) == [{"id": "m1"}]

    def test_restore_corrupt_backup(self, client, tmp_path):
        """备份文件损坏（非法 JSON）应返回 500"""
        backups = tmp_path / "backups"
        backups.mkdir(parents=True, exist_ok=True)
        (backups / "assets_backup_bad.json").write_text("{corrupt", encoding="utf-8")
        resp = client.post("/api/assets/restore", json={"backup_id": "assets_backup_bad"})
        assert resp.status_code == 500


class TestExport:
    """GET /api/assets/export"""

    def test_export_success(self, client, tmp_path):
        """导出应返回全部文件类资产并生成导出文件"""
        _write_asset(tmp_path, "habits", [{"id": "h1"}])
        resp = client.get("/api/assets/export")
        assert resp.status_code == 200
        exported = json.loads(resp.data.decode("utf-8"))
        assert set(exported.keys()) == set(ALL_CATEGORIES)
        assert exported["habits"] == [{"id": "h1"}]
        export_files = list((tmp_path / "backups").glob("assets_export_*.json"))
        assert len(export_files) == 1

    def test_export_error(self, client, tmp_path, monkeypatch):
        """备份目录不可写（指向已存在文件）应返回 500"""
        blocker = tmp_path / "blocker"
        blocker.write_text("x", encoding="utf-8")
        monkeypatch.setattr(routes_assets, "BACKUPS_DIR", blocker)
        resp = client.get("/api/assets/export")
        assert resp.status_code == 500
        assert resp.get_json()["ok"] is False

    def test_export_requires_token(self, client, monkeypatch):
        """【2026-12-05】导出是受保护路由：无令牌 401，带令牌 200

        回归背景：修下载 401 时发现资产/健康度两处导出**没挂** @require_token
        （无令牌也 200），与 network-config 导出不一致。此处用**真配令牌**的环境钉住，
        防止"以为受保护、其实裸奔"再次发生。
        """
        token = "export-token-" + "z" * 40
        monkeypatch.setenv("FLASK_API_TOKEN", token)
        assert client.get("/api/assets/export").status_code == 401
        ok = client.get("/api/assets/export",
                        headers={"Authorization": "Bearer " + token})
        assert ok.status_code == 200
        # 标记必须留在 Flask 最终持有的视图函数上（静态鉴权守卫靠它判"受保护"）
        from agent.server_auth import REQUIRES_TOKEN_ATTR
        view = client.application.view_functions["api_assets_export"]
        assert getattr(view, REQUIRES_TOKEN_ATTR, False) is True


class TestWriteRoutesProtected:
    """写路由：`@require_token` 必须在 `@trace_route` **外层**（口径 §21）

    `trace_route` 的 wrapper 不用 `functools.wraps`（只手工拷 `__name__/__doc__`）⇒ 放内层会把
    `REQUIRES_TOKEN_ATTR` 丢掉：运行期仍拦得住，但 `find_shadowed_exemptions` 对这条路由**静默失明**。
    2026-12-08 加 PUT 时发现本模块 6 条写路由里 5 条是反的，一并修正并用例钉住。
    """

    def test_所有写路由都带_REQUIRES_TOKEN_ATTR(self, client):
        from agent.server_auth import REQUIRES_TOKEN_ATTR

        app = client.application
        writes = [r for r in app.url_map.iter_rules()
                  if r.rule.startswith("/api/assets") and (r.methods & {"POST", "PUT", "DELETE"})]
        assert writes, "至少要覆盖 add / update / delete"
        missing = [r.endpoint for r in writes
                   if not getattr(app.view_functions[r.endpoint], REQUIRES_TOKEN_ATTR, False)]
        assert missing == [], f"这些写路由的 require_token 放错层：{missing}"
