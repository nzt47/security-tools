"""日志查询：服务端排序参数化 + 真总数 + level/关键字过滤（2026-12-05）

背景（P3 表格后续的第一片）：
- UI 查询 Tab 一直发 `level` 与 `q`，但后端只读 `search` ⇒ 两个筛选**静默失效**；
- `total` 原先是 `len(results)`（= 本页条数，最多 500）⇒「共 N 条」永远只等于一页；
- 排序列 `order_by` 直接拼进 SQL ⇒ 任何调用方传进来的字符串都是注入点。

本轮的判据：
1. 排序列**只认** `storage.ORDERABLE_COLUMNS`，其余回落 `timestamp`（不报错、不拼进 SQL）；
2. `count_operations()` 与列表共用同一份 WHERE，但**不受 limit/offset 影响**；
3. 路由接受 `level` / `q`（`search` 保留兼容）与 `sort` / `order`，并在响应里回显生效值；
4. 排序带 `id` 兜底 ⇒ 同值行分页不会重复/漏行。
"""
import os
import tempfile

import pytest
from flask import Flask

from agent.log_system import dashboard as dash
from agent.log_system.models import LogCategory, LogEntry, LogLevel, LogQuery
from agent.log_system.storage import ORDERABLE_COLUMNS, LogStorage


@pytest.fixture
def storage():
    tmp = tempfile.mkdtemp()
    s = LogStorage(db_path=os.path.join(tmp, "t.db"), raw_log_dir=os.path.join(tmp, "raw"))
    s.initialize()
    yield s
    s.close()


def _seed(storage):
    base = 1_700_000_000.0
    rows = [
        ("alpha", LogLevel.INFO, "app", base + 1, 10.0),
        ("beta", LogLevel.ERROR, "app", base + 2, 30.0),
        ("gamma", LogLevel.WARNING, "worker", base + 3, 20.0),
    ]
    for msg, level, source, ts, dur in rows:
        storage.write_entry(LogEntry(category=LogCategory.OPERATION, level=level,
                                     message=msg, source=source,
                                     timestamp=ts, duration_ms=dur))


def _messages(rows):
    return [r["message"] for r in rows]


class TestStorageSort:
    def test_default_is_timestamp_desc(self, storage):
        _seed(storage)
        assert _messages(storage.query_operations(LogQuery(limit=10))) == ["gamma", "beta", "alpha"]

    def test_sort_by_duration_asc_and_desc(self, storage):
        _seed(storage)
        asc = storage.query_operations(LogQuery(limit=10, order_by="duration_ms", order_desc=False))
        desc = storage.query_operations(LogQuery(limit=10, order_by="duration_ms", order_desc=True))
        assert _messages(asc) == ["alpha", "gamma", "beta"]
        assert _messages(desc) == ["beta", "gamma", "alpha"]

    def test_sort_by_level(self, storage):
        _seed(storage)
        rows = storage.query_operations(LogQuery(limit=10, order_by="level", order_desc=False))
        assert _messages(rows) == ["beta", "alpha", "gamma"]  # error < info < warning

    def test_unknown_sort_falls_back_without_touching_sql(self, storage):
        _seed(storage)
        evil = "id; DROP TABLE logs_operation --"
        rows = storage.query_operations(LogQuery(limit=10, order_by=evil))
        assert _messages(rows) == ["gamma", "beta", "alpha"]   # 回落 timestamp DESC
        assert storage.count_operations(LogQuery(limit=10)) == 3  # 表还在

    def test_order_column_helper(self, storage):
        assert storage._order_column(LogQuery(order_by="duration_ms")) == "duration_ms"
        assert storage._order_column(LogQuery(order_by="nope")) == "timestamp"
        assert "id" in ORDERABLE_COLUMNS


class TestCountAndFilters:
    def test_count_ignores_limit_and_offset(self, storage):
        _seed(storage)
        assert storage.count_operations(LogQuery(limit=1)) == 3
        assert storage.count_operations(LogQuery(limit=1, offset=2)) == 3

    def test_level_filter(self, storage):
        _seed(storage)
        q = LogQuery(limit=10, level="error")
        assert _messages(storage.query_operations(q)) == ["beta"]
        assert storage.count_operations(q) == 1

    def test_text_search_and_level_combine(self, storage):
        _seed(storage)
        q = LogQuery(limit=10, text_search="a", level="warning")
        assert _messages(storage.query_operations(q)) == ["gamma"]


class TestQueryRoute:
    def _client(self, storage):
        app = Flask(__name__)
        app.config["TESTING"] = True
        app.register_blueprint(dash.log_system_bp)
        original = dash.get_storage
        dash.get_storage = lambda: storage
        self._restore = lambda: setattr(dash, "get_storage", original)
        return app.test_client()

    def teardown_method(self):
        restore = getattr(self, "_restore", None)
        if restore:
            restore()

    def test_level_and_q_are_honoured(self, storage):
        _seed(storage)
        client = self._client(storage)
        body = client.get("/logs/api/query?level=error&q=beta&sort=duration_ms&order=asc").get_json()
        assert body["total"] == 1
        assert [r["message"] for r in body["results"]] == ["beta"]
        assert body["sort"] == "duration_ms" and body["order"] == "asc"

    def test_total_is_real_count_not_page_size(self, storage):
        _seed(storage)
        client = self._client(storage)
        body = client.get("/logs/api/query?limit=1").get_json()
        assert body["total"] == 3
        assert len(body["results"]) == 1

    def test_unknown_sort_echoes_timestamp(self, storage):
        _seed(storage)
        client = self._client(storage)
        body = client.get("/logs/api/query?sort=nope&order=asc").get_json()
        assert body["sort"] == "timestamp" and body["order"] == "asc"
        assert [r["message"] for r in body["results"]] == ["alpha", "beta", "gamma"]

    def test_search_alias_still_works(self, storage):
        _seed(storage)
        client = self._client(storage)
        body = client.get("/logs/api/query?search=gamma").get_json()
        assert body["total"] == 1
