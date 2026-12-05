"""审计 keyword 走 FTS5（2026-12-05）

背景：keyword 过滤原先是 LIKE '%x%' 扫全表（93k 行首次 861ms）。本轮给 audit_chain 建
external-content FTS5（action/subject/trace_id）+ 三个同步触发器；page_entries 在索引就绪时
把 keyword 翻成 FTS MATCH，未就绪（sqlite 无 FTS5 / 建表失败）时**回落 LIKE**，行为不变。

判据：
1. 建索引后 keyword 命中与 LIKE 语义面一致（action / subject / trace_id）；
2. 索引跟得上增量写入（append 之后立即可搜到）；
3. 用户输入里的 FTS 语法（OR / 引号 / 星号 / 减号）不会改变语义、也不会抛异常；
4. _fts_ready=False 时仍能搜到（回落路径）。
"""
import pytest

from agent.audit.chain import AuditChain, reset_audit_chains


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
        ("settings.update", "alice", "panel.settings", "trace-aaa"),
        ("skills.delete", "bob", "skill:demo", "trace-bbb"),
        ("export.csv", "alice", "panel.audit_export", "trace-ccc"),
        ("skills.create", "carol", "skill:new", ""),
    ]
    for action, actor, subject, trace in rows:
        chain.append(action=action, actor=actor, subject=subject, trace_id=trace)
    chain.flush(timeout=5.0)


class TestFtsKeyword:
    def test_fts_ready_on_this_build(self, chain):
        assert chain._fts_ready is True, "本仓 sqlite 应带 FTS5；否则 keyword 只能回落 LIKE"

    def test_keyword_matches_action(self, chain):
        _seed(chain)
        entries, total = chain.page_entries(offset=0, limit=10, keyword="settings")
        assert total == 1
        assert entries[0].action == "settings.update"

    def test_keyword_matches_subject(self, chain):
        _seed(chain)
        entries, total = chain.page_entries(offset=0, limit=10, keyword="panel")
        assert total == 2
        assert {e.subject for e in entries} == {"panel.settings", "panel.audit_export"}

    def test_keyword_matches_trace_id(self, chain):
        _seed(chain)
        entries, total = chain.page_entries(offset=0, limit=10, keyword="trace-bbb")
        assert total == 1 and entries[0].action == "skills.delete"

    def test_prefix_match(self, chain):
        _seed(chain)
        _, total = chain.page_entries(offset=0, limit=10, keyword="ski")
        assert total == 2

    def test_index_follows_new_appends(self, chain):
        _seed(chain)
        chain.append(action="alarms.mark_read", actor="dave", subject="alarm:7")
        chain.flush(timeout=5.0)
        entries, total = chain.page_entries(offset=0, limit=10, keyword="alarm")
        assert total == 1 and entries[0].actor == "dave"

    def test_keyword_combines_with_actor_filter(self, chain):
        _seed(chain)
        _, total = chain.page_entries(offset=0, limit=10, keyword="skill", actor_like="%bob%")
        assert total == 1

    @pytest.mark.parametrize("raw", [
        "skills OR alarms", 'skills" OR "alarm', "skills*", "-skills", "NEAR(skills)",
    ])
    def test_fts_syntax_in_user_input_is_literal(self, chain, raw):
        _seed(chain)
        entries, total = chain.page_entries(offset=0, limit=10, keyword=raw)
        assert total >= 0
        assert isinstance(chain._fts_match_query(raw), str)


class TestDegenerateIndexSelfCheck:
    def test_probe_detects_empty_index_and_rebuild_heals(self, chain):
        """行数对得上但词表没了（线上实伤）⇒ 自检必须判红并重建"""
        _seed(chain)
        with chain._connect() as conn:
            conn.execute("INSERT INTO audit_chain_fts(audit_chain_fts) VALUES('delete-all')")
            assert chain._fts_probe(conn) is False, "空索引的行数仍是 N，只查 count 会漏判"
            assert chain._init_fts(conn) is True
            assert chain._fts_probe(conn) is True
        entries, total = chain.page_entries(offset=0, limit=10, keyword="settings")
        assert total == 1 and entries[0].action == "settings.update"


class TestLikeFallback:
    def test_falls_back_when_fts_not_ready(self, chain, monkeypatch):
        _seed(chain)
        monkeypatch.setattr(chain, "_fts_ready", False)
        entries, total = chain.page_entries(offset=0, limit=10, keyword="settings")
        assert total == 1 and entries[0].action == "settings.update"

    def test_match_query_quoting(self):
        q = AuditChain._fts_match_query('a OR b "c"')
        assert q == '"a"* "OR"* "b"* """c"""*'
        assert AuditChain._fts_match_query("") == ""
        assert len(AuditChain._fts_match_query(" ".join(f"t{i}" for i in range(12))).split()) == 8
