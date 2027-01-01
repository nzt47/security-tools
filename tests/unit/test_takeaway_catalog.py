"""带走包「内容目录」单测（2026-12-05）

为什么要测（这一层新引入的三类风险）：

1. 目录漏项：把 5 组白名单常量收成一张表时，只要有一个跟踪文件没被任何条目认领，
   它就会静默消失（包看起来正常、装完少东西）。判据是「归属并集 == 代码/文档池」。
2. 默认漂移：条目化之后 full / clone 的默认勾选必须与升级前的产物逐项一致，
   否则"内容目录"这个新功能顺手改了带走范围（用户没点任何东西）。
3. 必选项被取消：代码骨架/前端产物是必须项，前后端都不可取消；后端必须报错
   （不是静默忽略，也不是悄悄塞回去）。

体积一条单独钉：缺项必须是 None / pending，不许当 0（那会把"没量"说成"没内容"）。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.subagent import takeaway as T  # noqa: E402
from agent.subagent import takeaway_catalog as C  # noqa: E402

#: full 的白名单并集（逐项锁定；改这一行 = 明确改带走范围）
#:
#: 2026-12-06 Owner 勾选「完整备份补齐」：四个强烈建议（prompt_persona / governance /
#: scheduled_tasks / session_index）+ 建议三组（event_sourcing / subagent_ledger / learning）
#: + 可选四组（uploads / extensions / ui_layout / knowledge_reports）全部加进 full 默认。
#: 离线两条（offline_wheelhouse / offline_runtime）**不进默认**（体积大且取决于目标平台）。
FULL_DEFAULT = {
    "code_backend", "code_entry", "code_scripts", "code_ui_src", "static",
    "code_other", "docs_ui", "docs_handoff", "docs_all",
    "settings_ui", "settings_runtime", "tool_definitions", "skills_repo", "bundle",
    "sessions", "memory", "knowledge", "digestion", "feedback", "audit",
    "prompt_persona", "governance", "scheduled_tasks", "ui_layout", "extensions",
    "session_index", "learning", "uploads", "knowledge_reports",
    "event_sourcing", "subagent_ledger",
    # 2026-12-06：full = 「装完即用」口径 ⇒ 默认带 .env + 离线依赖 + CPython 运行时
    "env", "offline_wheelhouse", "offline_runtime",
    # 2026-12-06：data/ 兜底（未列出的运行期状态自动带走；新增状态不用再改目录）
    "data_rest",
    # 2026-12-07 逐条归类：原来靠 data_rest 静默兜底的六组运行期状态，现在有显式条目
    # （**文件集合不变**——它们本来就被 data_rest 带走；改的是"归属可见"与"新名字先点名"）
    "runtime_state", "tool_learning", "experiment_state", "skill_ledgers",
    "handoff_state", "media_outputs",
    # 2026-12-10 Owner 定：用户保存的分身模板随包带走（原在 DATA_NEVER，属"以为没人要"）
    "subagent_templates",
    # 2026-12-10：todo_write 的会话计划清单（data/todos.json）归 history —— 运行期曾把它写进
    # 「基线」白名单（违反基线为空），改为显式条目：full 带、clone 不带
    "work_todos",
}
#: clone 默认集（2026-12-09 口径修正：离线依赖 + 运行时**也默认带**）
#: 原来 clone 不带离线包，理由是"分身与母体同机/同环境"；但端口固定 5678 ⇒ 两者不能同机同时跑，
#: 分身的正常用法是拿到另一台机器独立跑 —— 不带离线包就是"装完还得联网 pip"。
CLONE_DEFAULT = {
    "code_backend", "code_entry", "code_scripts", "code_ui_src", "static",
    "code_other", "docs_ui", "docs_handoff",
    "settings_ui", "tool_definitions", "bundle", "env",
    "offline_wheelhouse", "offline_runtime",
    # 2026-12-10 Owner 定：分身模板跟着分身走（否则新机器「我保存的模板」为空）
    "subagent_templates",
}

FILES = {
    "app_server.py": "print('server')\n",
    "config.yaml": "app: yunshu\n",
    "AGENTS.md": "# agents\n",
    "agent/core.py": "VALUE = 1\n",
    "plugins/demo.py": "NAME = 'demo'\n",
    "scripts/tool.py": "print('t')\n",
    "yunshu-ui/src/App.tsx": "export default 1\n",
    "workspace/notes.txt": "w\n",
    "deploy/run.ps1": "echo hi\n",
    "tests/test_x.py": "def test_x(): pass\n",
    "docs/ui/a.md": "# a\n",
    "docs/handoff/h.md": "# h\n",
    "docs/zh/b.md": "# b\n",
    "static/index.html": "<html></html>\n",
    "static/assets/app.js": "console.log(1)\n",
    ".env.example": "FLASK_API_TOKEN=\n",
    "data/ui_settings.json": "{}",
    "data/tools_config.json": "{}",
    "data/llm_gate_config.json": "{}",
    "data/scheduler_overrides.json": "{}",
    "data/alarms_sources.json": "{}",
    "data/descriptors.json": "{}",
    "data/skills_mgmt.json": "{}",
    "data/capability_manifest.json": "{}",
    "data/tool_definitions/x.yaml": "name: x\n",
    "data/skills_repo/demo/skill.md": "---\nname: demo\n---\n",
    "bundle.json": '{"name": "demo"}',
    "data/messages.jsonl": '{"m": 1}\n',
    "data/session_events/e1.jsonl": '{"e": 1}\n',
    "data/memory/m.json": "{}",
    "memory_data/md.json": "{}",
    "data/skill_vectors/v.json": "{}",
    "data/rag/r.json": "{}",
    "knowledge/k.md": "# k\n",
    "data/digestion/d.json": "{}",
    "data/ingestion/i.json": "{}",
    "data/experience/x.json": "{}",
    "data/policies/p.json": "{}",
    "data/feedback/f.json": "{}",
    "data/alarms/a.json": "{}",
    "data/ci/status.json": "{}",
    "data/audit/audit_chain.db": "sqlite",
    "data/audit/audit_signing_key.pem": "PRIVATE KEY\n",
    "data/lifetrace/t.jsonl": '{"t": 1}\n',
    "data/health/h.json": "{}",
    "data/replays/r.json": "{}",
    "data/logs/x.log": "noise\n",
    "data/exports/out.txt": "noise\n",
    "data/_shots/s.png": "png",
    "data/newfeature/state.json": '{"new": 1}\n',
}


def _make_repo(tmp: Path) -> Path:
    for rel, text in FILES.items():
        p = tmp / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    (tmp / ".env").write_text("FLASK_API_TOKEN=old\nMODEL_API_KEY=keep-me\n", encoding="utf-8")
    return tmp


#: .env 是未跟踪的（现实中 gitignore），所以不进 tracked 清单
TRACKED = sorted(FILES)


def _sizes(repo: Path):
    return C.measure_items(str(repo), tracked=TRACKED)


class TestCatalogShape:
    def test_条目字段齐全且_id_唯一(self):
        ids = [i.id for i in C.ITEMS]
        assert len(ids) == len(set(ids)) == len(C.ITEM_IDS)
        for item in C.ITEMS:
            assert item.label and item.group in C.GROUP_LABELS
            assert item.source in (C.SOURCE_TRACKED, C.SOURCE_FS, C.SOURCE_ENV,
                                   C.SOURCE_OFFLINE)
            assert item.globs, item.id
            if item.required:
                assert item.default_full and item.default_clone, "必须项默认必须带"

    def test_只有代码骨架与前端产物是必须项(self):
        assert set(C.REQUIRED_IDS) == {
            "code_backend", "code_entry", "code_scripts", "code_ui_src", "static",
            "code_other",
        }

    def test_默认集与升级前逐项一致(self):
        assert {k for k, v in C.default_selection("full").items() if v} == FULL_DEFAULT
        assert {k for k, v in C.default_selection("clone").items() if v} == CLONE_DEFAULT

    def test_条目里没有_never_名单(self):
        for item in C.ITEMS:
            for glob in item.globs:
                assert not C._is_excluded(glob, C.DATA_NEVER), (item.id, glob)

    def test_离线两条_两种包都默认带(self):
        """2026-12-09 口径修正：分身默认也带离线依赖与运行时。

        理由：端口固定 5678 ⇒ 母体与分身不能同机同时跑，分身就是"拿到另一台机器独立跑"，
        那台机器没有母体的 Python 环境；不带离线包 = 装完还得联网 pip，违背"装完能独立干活"。
        """
        for iid in ("offline_wheelhouse", "offline_runtime"):
            item = C.ITEM_BY_ID[iid]
            assert item.source == C.SOURCE_OFFLINE
            assert item.default_full is True and item.default_clone is True
            assert iid in FULL_DEFAULT and iid in CLONE_DEFAULT

    def test_env_两种包都默认带(self):
        item = C.ITEM_BY_ID["env"]
        assert item.default_full is True and item.default_clone is True
        assert "env" in FULL_DEFAULT and "env" in CLONE_DEFAULT

    def test_data_兜底收未列出的状态_但不收可选条目的文件(self, tmp_path):
        repo = _make_repo(tmp_path)
        rest = C.data_rest_files(str(repo))
        assert "data/newfeature/state.json" in rest, "新增状态必须被兜底"
        assert "data/lifetrace/t.jsonl" not in rest, "未勾选的可选条目文件不许被兜底顺手带走"
        assert not any(p.startswith("data/logs/") for p in rest), "噪声不进兜底"
        sel = T.takeaway_resolve_selection(str(repo), "full", tracked=TRACKED)
        assert "data/newfeature/state.json" in sel.data
        assert "data_rest" in sel.items
        measured = C.measure_items(str(repo), tracked=TRACKED)
        assert measured["data_rest"]["files"] == len(rest)
        # 取消兜底 ⇒ 未列出的状态就不带了（行为可预期）
        off = T.takeaway_resolve_selection(str(repo), "full", exclude=["data_rest"],
                                           tracked=TRACKED)
        assert "data/newfeature/state.json" not in off.data

    def test_通配路径能展开(self, tmp_path):
        # 会话摘要/进化台账/工具路由文件名带后缀，只能靠 * 匹配（漏了会静默不带）
        for rel in ("data/summary_abc.txt", "data/summary_versions/v1.json",
                    "data/evolution_2026.jsonl", "data/tool_router_x.json"):
            p = tmp_path / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("x", encoding="utf-8")
        assert C._expand(str(tmp_path), "data/summary*.txt") == ["data/summary_abc.txt"]
        assert C._expand(str(tmp_path), "data/evolution*.jsonl") == ["data/evolution_2026.jsonl"]
        assert C._expand(str(tmp_path), "data/tool_router*.json") == ["data/tool_router_x.json"]
        assert C._exists(str(tmp_path), "data/summary*.txt") is True
        assert C._exists(str(tmp_path), "data/nope*.txt") is False


class TestCoverage:
    def test_代码与文档池全部被条目认领且不重复(self, tmp_path):
        repo = _make_repo(tmp_path)
        sel = T.takeaway_resolve_selection(str(repo), "full", tracked=TRACKED)
        code_assign = C.assign_tracked(TRACKED, section="code")
        docs_assign = C.assign_tracked(TRACKED, section="docs")
        code_items = [i.id for i in C.ITEMS
                      if i.source == C.SOURCE_TRACKED and i.group in ("code", "frontend")]
        docs_items = [i.id for i in C.ITEMS
                      if i.source == C.SOURCE_TRACKED and i.group == "docs"]
        code_union = [f for iid in code_items for f in code_assign[iid]]
        docs_union = [f for iid in docs_items for f in docs_assign[iid]]
        assert sorted(code_union) == sorted(sel.code), "代码归属必须与选区逐字一致"
        assert sorted(docs_union) == sorted(sel.docs), "文档归属必须与选区逐字一致"
        assert len(code_union) == len(set(code_union)), "同一文件不能落进两个条目"
        # 全量覆盖：池里的每个跟踪文件都有条目（没有孤儿）
        assert set(code_union) == set(C.tracked_pool(TRACKED, section="code"))
        assert set(docs_union) == set(C.tracked_pool(TRACKED, section="docs"))

    def test_真实仓库的代码与文档条目都能匹配到文件(self):
        tracked = C.tracked_files(str(ROOT))
        assert tracked, "拿不到 git 跟踪清单（用例前提）"
        code_assign = C.assign_tracked(tracked, section="code")
        docs_assign = C.assign_tracked(tracked, section="docs")
        for iid in ("code_backend", "code_entry", "code_scripts", "code_ui_src"):
            assert code_assign[iid], "条目死链（glob 匹配不到任何文件）：%s" % iid
        for iid in ("docs_ui", "docs_handoff"):
            assert docs_assign[iid], "条目死链（glob 匹配不到任何文件）：%s" % iid
        # 真实仓库也不许有孤儿
        assert set(f for iid in code_assign for f in code_assign[iid]) == \
            set(C.tracked_pool(tracked, section="code"))

    def test_密钥文件不会漏进代码(self, tmp_path):
        repo = _make_repo(tmp_path)
        sel = T.takeaway_resolve_selection(str(repo), "full", tracked=TRACKED)
        assert ".env" not in sel.code, "密钥文件绝不能当代码带走"
        assert ".env.example" in sel.code, ".env.example 不是密钥，要随代码带走"
        # 2026-12-06：full 默认带 env（装完即用）；显式取消后才落进 excluded
        sel_off = T.takeaway_resolve_selection(str(repo), "full", exclude=["env"],
                                               tracked=TRACKED)
        assert ".env" in sel_off.excluded


class TestSelection:
    def test_必选项不能被_exclude_排除(self, tmp_path):
        repo = _make_repo(tmp_path)
        with pytest.raises(C.SelectionError) as ei:
            T.takeaway_resolve_selection(str(repo), "full", exclude=["code_backend"],
                                         tracked=TRACKED)
        assert ei.value.code == "E_TAKEAWAY_REQUIRED"

    def test_必选项也不能被_items_关掉(self, tmp_path):
        repo = _make_repo(tmp_path)
        with pytest.raises(C.SelectionError) as ei:
            T.takeaway_resolve_selection(str(repo), "full",
                                         items={"static": False}, tracked=TRACKED)
        assert ei.value.code == "E_TAKEAWAY_REQUIRED"

    def test_未知条目报稳定错误码(self, tmp_path):
        repo = _make_repo(tmp_path)
        with pytest.raises(C.SelectionError) as ei:
            T.takeaway_resolve_selection(str(repo), "full", items={"nope": True},
                                         tracked=TRACKED)
        assert ei.value.code == "E_TAKEAWAY_BAD_ITEM"

    def test_取消一个可选条目_路径与体积都降(self, tmp_path):
        repo = _make_repo(tmp_path)
        before = T.takeaway_resolve_selection(str(repo), "full", tracked=TRACKED)
        after = T.takeaway_resolve_selection(str(repo), "full", exclude=["sessions"],
                                             tracked=TRACKED)
        assert "data/messages.jsonl" in before.data
        assert "data/messages.jsonl" not in after.data
        assert after.total_bytes < before.total_bytes
        assert after.excluded_items["sessions"].startswith("未勾选")
        assert "sessions" not in after.items

    def test_items_列表是完整选择(self, tmp_path):
        repo = _make_repo(tmp_path)
        sel = T.takeaway_resolve_selection(str(repo), "full", items=["sessions"],
                                           tracked=TRACKED)
        # 必须项仍被强制带上；未列出的可选条目一律不带
        assert set(C.REQUIRED_IDS) <= set(sel.selection)
        assert "sessions" in sel.selection and "audit" not in sel.selection
        assert "data/audit" not in sel.data

    def test_env_两种包默认都带_full_原样_clone_轮换(self, tmp_path):
        repo = _make_repo(tmp_path)
        full = T.takeaway_resolve_selection(str(repo), "full", tracked=TRACKED)
        clone = T.takeaway_resolve_selection(str(repo), "clone", tracked=TRACKED)
        assert full.env_action == "copy", "full 默认带 .env（装完即用，含密钥）"
        assert clone.env_action == "rotate_token"
        assert "env" in clone.items and "env" in full.items
        # 取消 env ⇒ 目标机自配
        off = T.takeaway_resolve_selection(str(repo), "full", exclude=["env"], tracked=TRACKED)
        assert off.env_action == "skip"
        doc = T.takeaway_manifest(full, root=str(repo))
        assert doc["secrets"]["contains_secrets"] is True


class TestCatalogPayload:
    def test_目录下发含全部条目与实测体积(self, tmp_path):
        repo = _make_repo(tmp_path)
        payload = C.catalog_payload(str(repo), sizes=_sizes(repo), measure=False)
        assert payload["format"] == C.CATALOG_FORMAT
        assert [i["id"] for i in payload["items"]] == list(C.ITEM_IDS)
        assert payload["complete"] is True
        by_id = {i["id"]: i for i in payload["items"]}
        assert by_id["env"]["secret"] is True and by_id["env"]["default_clone"] is True
        assert by_id["audit"]["secret"] is True, "审计链含签名私钥，必须标含密钥"
        assert by_id["lifetrace"]["large"] is True
        assert by_id["static"]["required"] is True
        assert by_id["code_backend"]["bytes"] > 0

    def test_profile_合计等于默认条目之和(self, tmp_path):
        repo = _make_repo(tmp_path)
        payload = C.catalog_payload(str(repo), sizes=_sizes(repo), measure=False)
        by_id = {i["id"]: i for i in payload["items"]}
        for prof, expected in (("full", FULL_DEFAULT), ("clone", CLONE_DEFAULT)):
            meta = payload["profiles"][prof]
            assert set(meta["items"]) == expected
            assert meta["total_bytes"] == sum(by_id[i]["bytes"] for i in expected)
            assert meta["has_secret"] is True

    def test_目录体积与解析结果对得上(self, tmp_path):
        repo = _make_repo(tmp_path)
        payload = C.catalog_payload(str(repo), sizes=_sizes(repo), measure=False)
        by_id = {i["id"]: i for i in payload["items"]}
        for prof in C.PROFILES:
            sel = T.takeaway_resolve_selection(str(repo), prof, tracked=TRACKED)
            for iid in sel.selection:
                if C.ITEM_BY_ID[iid].source == C.SOURCE_OFFLINE:
                    continue  # 离线条目由构建时从离线包复制，resolve 阶段没有文件
                assert sel.items[iid]["bytes"] == by_id[iid]["bytes"], (prof, iid)
                assert sel.items[iid]["files"] == by_id[iid]["files"], (prof, iid)

    def test_离线条目从最近离线包的根目录量体积(self, tmp_path):
        # 构建工作区 <name>/pack 就是离线包根：wheelhouse / requirements.lock 直接在这层
        pack = tmp_path / "data" / "exports" / "_offline_build" / "alice" / "pack"
        (pack / "wheelhouse").mkdir(parents=True)
        (pack / "wheelhouse" / "a.whl").write_bytes(b"x" * 10)
        (pack / "requirements.lock").write_bytes(b"a==1\n")  # 按字节写：Windows 文本模式会变 CRLF
        measured = C.measure_items(str(tmp_path), items=[
            C.ITEM_BY_ID["offline_wheelhouse"], C.ITEM_BY_ID["offline_runtime"]])
        assert measured["offline_wheelhouse"]["files"] == 2
        assert measured["offline_wheelhouse"]["bytes"] == 15
        assert measured["offline_runtime"]["files"] == 0, "没勾运行时就是 0，不许把整包算进去"

    def test_离线包比缓存新时按未量处理(self, tmp_path):
        import time  # noqa: PLC0415

        pack = tmp_path / "data" / "exports" / "_offline_build" / "alice" / "pack"
        (pack / "wheelhouse").mkdir(parents=True)
        (pack / "wheelhouse" / "a.whl").write_bytes(b"x" * 10)
        (pack / "requirements.lock").write_bytes(b"a==1\n")
        stale = {iid: {"files": 0, "bytes": 0, "measured_epoch": time.time() - 3600}
                 for iid in C.ITEM_IDS}
        payload = C.catalog_payload(str(tmp_path), sizes=stale, measure=False)
        by_id = {i["id"]: i for i in payload["items"]}
        assert by_id["offline_wheelhouse"]["bytes"] is None
        assert by_id["offline_wheelhouse"]["size_state"] == "pending", \
            "包比缓存新时不许把旧值（0 B）当实测"
        assert by_id["offline_runtime"]["bytes"] is None
        # 非离线条目不受影响
        assert by_id["code_backend"]["bytes"] == 0

    def test_没量过不许当_0(self, tmp_path):
        repo = _make_repo(tmp_path)
        payload = C.catalog_payload(str(repo), sizes={}, measure=False)
        assert payload["complete"] is False
        assert all(i["bytes"] is None and i["size_state"] == "pending"
                   for i in payload["items"])
        assert payload["profiles"]["full"]["total_text"] == "—"

    def test_分组按固定顺序(self, tmp_path):
        repo = _make_repo(tmp_path)
        payload = C.catalog_payload(str(repo), sizes=_sizes(repo), measure=False)
        assert [g["id"] for g in payload["groups"]] == [gid for gid, _ in C.GROUPS]
        for item in payload["items"]:
            assert item["group_label"] == C.GROUP_LABELS[item["group"]]


class TestDataNeverGlob:
    """DATA_NEVER 的通配语义（2026-12-07 逐条归类引入）。

    反例（本轮修）：`data/llm_monitor_last` 是**目录前缀**写法，永远匹配不到
    `data/llm_monitor_last.json` ⇒ 条目形同虚设、噪声照进包。
    """

    @pytest.mark.parametrize("rel,expected", [
        ("data/test_batch/test_batch.json", True),     # 目录通配要覆盖里面的文件
        ("data/test_batch", True),
        ("data/testimony.json", False),                # 不许误伤 test 开头的非夹具名
        ("data/skills_mgmt.json.bak.20261030-225318", True),
        ("data/scheduled_tasks.json.bak_20260901_215540", True),
        ("data/skill_usage_events.jsonl.lock", True),
        ("data/llm_monitor_last.json", True),
        ("data/data_rest.json", False),                # 普通文件不受通配影响
    ])
    def test_通配排除(self, rel, expected):
        assert C._is_excluded(rel, C.DATA_NEVER) is expected

    def test_字面前缀语义不变(self):
        assert C._is_excluded("data/logs/x.log", ("data/logs",)) is True
        assert C._is_excluded("data/logs_extra/x.log", ("data/logs",)) is False
        assert C._is_excluded("data/_probe.py", ("data/_",)) is True


class TestCollabLedgerBackupOnly:
    """2026-12-16 Owner 拍板：协作台账只进每日备份，不随普通带走包默认带走。"""

    def test_协作台账条目存在且不在两种默认集(self):
        item = C.ITEM_BY_ID["collab"]
        assert item.globs == ("data/collab",)
        assert item.source == C.SOURCE_FS
        assert item.default_full is False and item.default_clone is False
        assert "collab" not in FULL_DEFAULT and "collab" not in CLONE_DEFAULT
        assert "collab" not in {k for k, v in C.default_selection("full").items() if v}
        assert "collab" not in {k for k, v in C.default_selection("clone").items() if v}

    def test_协作台账被条目认领_默认不进_data_rest_兜底(self, tmp_path):
        repo = _make_repo(tmp_path)
        p = repo / "data" / "collab" / "ledger.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{}" + chr(10), encoding="utf-8")
        assert "collab" not in C.data_top_level_unclaimed(str(repo))
        assert "data/collab/ledger.jsonl" not in C.data_rest_files(str(repo))
        sel = T.takeaway_resolve_selection(str(repo), "full", tracked=TRACKED)
        assert "data/collab/ledger.jsonl" not in sel.data, "full 默认不带协作台账"
        # 显式勾选（每日备份的额外条目走这条）才带
        chosen = dict(C.default_selection("full"))
        chosen["collab"] = True
        sel2 = T.takeaway_resolve_selection(str(repo), "full", items=chosen, tracked=TRACKED)
        assert "data/collab/ledger.jsonl" in sel2.data


class TestClassificationComplete:
    """逐条归类（2026-12-07）：**没有名字再留给 data_rest 静默兜底**。

    基线文件是"允许 data_rest 兜底"的白名单；本机实测 174 个名字全部有了归宿
    （显式条目或 DATA_NEVER）⇒ 基线必须为空。以后真出现"就该兜底"的名字，
    要么加条目/进 DATA_NEVER，要么同时改基线与本用例（写明原因）——不许静默。
    """

    #: 2026-12-09 起「一键归类并重建」把规则能判的"就该兜底"名字直接写进基线（Owner
    #: 点按钮即确认）；它们不是"没归类"，而是**显式确认交给 data_rest**。新增名字要
    #: 逐个写进这里并注明是什么 —— 不许静默长出来。
    ACCEPTED_BASELINE = {
        "agent_prompt_tasks.json",   # 工作台提示词任务
        "session_handoffs",          # 会话交接状态
        "session_inbox",             # 会话收件箱
        "trae_import_batches",       # Trae 导入批次
        "workflow_runs",             # 工作流运行记录
        "tasks.db",                  # 会话任务台账（2027-01-01 Phase 0-3）
    }

    def test_基线只含已确认的兜底名(self):
        base = C.load_data_top_level_baseline(str(ROOT))
        assert base["error"] == ""
        assert set(base["names"]) <= self.ACCEPTED_BASELINE, (
            "基线出现未确认的兜底名：先归类，或写进 ACCEPTED_BASELINE 并注明原因")

    def test_归类后的名字都能被认领(self, tmp_path):
        """显式条目覆盖的家族（含按日期滚动的台账）不再算"未归类"。"""
        data = tmp_path / "data"
        for rel in ("skill_usage_events-2026-12-07.jsonl",
                    "skills_assessment_events-2026-12-07.jsonl",
                    "learned_workflows.json", "auto_tuning/auto_tuning.db",
                    "tool_fewshot.db", "handoff_next.json", "audio/a.wav",
                    "test_batch/x.json", "quality/defects.json"):
            p = data / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("{}", encoding="utf-8")
        assert C.data_top_level_unclaimed(str(tmp_path)) == []
