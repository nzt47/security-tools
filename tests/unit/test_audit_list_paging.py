"""审计列表：链式台账分页 + 过滤 + 计数（2026-12-05）

背景（实伤）：/api/audit/logs 原先只读旧 JSONL 轨（AuditLogger.query()），而生产审计面
早已迁到链式台账（audit_chain.db；本机 93k 行），旧轨只剩历史残留的几十行 ⇒
「操作审计」页只看得到一小撮旧记录；且 total=len(本页) 永远等于一页条数。

本文件钉住三件事：
1. AuditChain.page_entries()：LIMIT/OFFSET 下推、COUNT(*) 与取行共用同一份 WHERE；
2. 三种模糊过滤（action_like / actor_like / keyword）与计数自洽；
3. 链式条目 → 管理后台表格契约的映射（ip 如实为空、detail 保留 action 原文）。
"""
import pytest

from agent.audit.chain import AuditChain, reset_audit_chains
from plugins.admin import _audit_action_of, _audit_item_from_entry


@pytest.fixture(scope="session")
def shared_key(tmp_path_factory):
    return str(tmp_path_factory.mktemp("audit_keys") / "audit_signing_key.pem")


@pytest.fixture
def chain(tmp_path, shared_key):
    reset_audit_chains()
    c = AuditChain(str(tmp_path / "audit_chain.db"),
                   roots_path=str(tmp_path / "daily_roots.jsonl"),
                   signing_key_path=shared_key, auto_seal=False)
    yield c
    try:
        c.close(timeout=2.0)
    except Exception:  # noqa: BLE001
        pass
    reset_audit_chains()


def _seed(chain):
    rows = [
        ("settings.update", "alice", "panel.settings", {"result": "success"}),
        ("skills.delete", "bob", "skill:demo", {"result": "success"}),
        ("export.csv", "alice", "panel.audit_export", {"result": "success"}),
        ("login.attempt", "carol", "auth:local", {"result": "fail"}),
        ("skills.create", "bob", "skill:new", {}),
    ]
    for action, actor, subject, payload in rows:
        chain.append(action=action, actor=actor, subject=subject, payload=payload)
    chain.flush(timeout=5.0)


class TestPageEntries:
    def test_first_page_is_newest_and_ascending(self, chain):
        _seed(chain)
        entries, total = chain.page_entries(offset=0, limit=2)
        assert total == 5
        assert [e.action for e in entries] == ["login.attempt", "skills.create"]  # seq 升序

    def test_total_independent_of_limit(self, chain):
        _seed(chain)
        _, total_small = chain.page_entries(offset=0, limit=1)
        _, total_big = chain.page_entries(offset=0, limit=5)
        assert total_small == total_big == 5

    def test_offset_walks_backwards(self, chain):
        _seed(chain)
        page1, _ = chain.page_entries(offset=0, limit=2)
        page2, _ = chain.page_entries(offset=2, limit=2)
        page3, _ = chain.page_entries(offset=4, limit=2)
        seen = [e.seq for e in page1] + [e.seq for e in page2] + [e.seq for e in page3]
        assert len(seen) == 5 and len(set(seen)) == 5  # 不重不漏

    def test_zero_limit_still_reports_total(self, chain):
        _seed(chain)
        entries, total = chain.page_entries(offset=0, limit=0)
        assert entries == [] and total == 5

    def test_actor_like_filter(self, chain):
        _seed(chain)
        entries, total = chain.page_entries(offset=0, limit=10, actor_like="%ali%")
        assert total == 2
        assert {e.actor for e in entries} == {"alice"}

    def test_action_like_filter(self, chain):
        _seed(chain)
        entries, total = chain.page_entries(offset=0, limit=10, action_like="%skills.%")
        assert total == 2
        assert all(e.action.startswith("skills.") for e in entries)

    def test_keyword_matches_action_subject_or_trace(self, chain):
        _seed(chain)
        entries, total = chain.page_entries(offset=0, limit=10, keyword="panel")
        assert total == 2
        assert all("panel" in e.subject for e in entries)

    def test_filters_and_paging_agree_on_total(self, chain):
        _seed(chain)
        _, total = chain.page_entries(offset=0, limit=1, actor_like="%bob%")
        assert total == 2


class _FakeEntry:
    def __init__(self, seq, action, actor, subject, ts, payload=None):
        self.seq = seq
        self.id = seq
        self.action = action
        self.actor = actor
        self.subject = subject
        self.ts = ts
        self.trace_id = ""
        self.source = "ui"
        self.payload = payload or {}


class _FakeChain:
    def __init__(self, entries):
        self._entries = entries
        self.calls = []

    def page_entries(self, *, offset=0, limit=50, order_desc=True, **filters):
        self.calls.append({"offset": offset, "limit": limit, "filters": filters})
        return list(self._entries), len(self._entries)


class _FakeLogger:
    def __init__(self, chain):
        self.chain = chain

    def query(self, **kwargs):
        return [{"action": "legacy.row", "trace_id": "t1"}]


class TestAuditLogsRoute:
    def _client(self, logger):
        from flask import Flask
        import plugins.admin as admin_mod
        from agent.audit import logger as logger_mod

        app = Flask(__name__)
        app.config["TESTING"] = True
        app.register_blueprint(admin_mod.bp)
        self._orig = logger_mod.audit_logger
        logger_mod.audit_logger = logger
        return app.test_client()

    def teardown_method(self):
        if getattr(self, "_orig", None) is not None:
            from agent.audit import logger as logger_mod
            logger_mod.audit_logger = self._orig

    def test_uses_chain_with_offset_and_filters(self):
        entries = [_FakeEntry(7, "settings.update", "alice", "panel.settings", "2026-12-05T01:00:00+00:00")]
        chain = _FakeChain(entries)
        client = self._client(_FakeLogger(chain))
        body = client.get("/api/audit/logs?page=2&pageSize=2&operator=ali&keyword=panel").get_json()
        assert body["data"]["total"] == 1
        assert body["source"] == "audit_chain"
        call = chain.calls[-1]
        assert call["offset"] == 2 and call["limit"] == 2
        assert call["filters"]["actor_like"] == "%ali%"
        assert call["filters"]["keyword"] == "panel"
        assert body["data"]["list"][0]["operator"] == "alice"
        assert body["data"]["list"][0]["action"] == "update"

    def test_falls_back_to_legacy_when_chain_raises(self):
        class _BoomChain:
            def page_entries(self, **kwargs):
                raise RuntimeError("chain down")

        client = self._client(_FakeLogger(_BoomChain()))
        body = client.get("/api/audit/logs?limit=5").get_json()
        assert body["ok"] is True
        assert body["data"]["list"][0]["action"] == "legacy.row"
class TestEntryMapping:
    def test_maps_to_admin_contract(self, chain):
        _seed(chain)
        entries, _ = chain.page_entries(offset=0, limit=1)
        item = _audit_item_from_entry(entries[-1])
        assert item["operator"] == "bob"
        assert item["action"] == "create"
        assert item["target"] == "skill:new"
        assert item["ip"] == ""                      # 链上没记 IP：如实留空
        assert item["detail"].startswith("skills.create")
        assert item["createdAt"] and item["traceId"] == ""

    def test_status_code_and_masked_ip_are_used(self, chain):
        """UI 写路由记的是 HTTP 码 + 脱敏 IP：401 ⇒ 失败，ip 取 actor_ip_masked"""
        entry = _FakeEntry(9, "ui.chat.post", "ui:127.0.0.1", "ui:/api/x",
                           "2026-12-05T00:49:35+00:00",
                           {"status": "rejected", "status_code": 401,
                            "actor_ip_masked": "127.0.xxx.xxx"})
        item = _audit_item_from_entry(entry)
        assert item["result"] == "fail"
        assert item["ip"] == "127.0.xxx.xxx"
        ok_item = _audit_item_from_entry(_FakeEntry(10, "ui.chat.post", "a", "b", "t",
                                                   {"status_code": 200, "actor_ip_masked": "1.2.3.xxx"}))
        assert ok_item["result"] == "success"

    def test_failed_payload_maps_to_fail(self, chain):
        _seed(chain)
        entries, total = chain.page_entries(offset=0, limit=10, keyword="login")
        assert total == 1
        login = [e for e in entries if e.action == "login.attempt"]
        assert login and _audit_item_from_entry(login[0])["result"] == "fail"

    @pytest.mark.parametrize("raw,expected", [
        ("settings.update", "update"),
        ("skills.delete", "delete"),
        ("export.csv", "export"),
        ("login.attempt", "login"),
        ("skills.create", "create"),
        ("skills.register", "create"),
        ("tool.enable", "update"),
        ("weird.event", "other"),
        ("", "other"),
    ])
    def test_action_enum_mapping(self, raw, expected):
        assert _audit_action_of(raw) == expected
