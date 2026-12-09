"""A2：分身委派按主线**收窄**（2026-12-10，决策见 docs/handoff/2026-12-10_分身委派治理决策_A-B-C.md）

锁死五件事：

1. 未点名 line_id ⇒ 原样返回（逐字旧行为，不多不少、顺序不变）；
2. 点名一条装配集 ⊇ 默认读集的线（如 dev）⇒ 5 项全保留，且**绝不新增**；
3. 点名一条与默认读集**零交集**的线（digital_life / recon）⇒ 空集（如实失败，不回退成全授）；
4. 未知线 ⇒ LineUnavailable（容器转成 E_SUBAGENT_LINE_UNAVAILABLE，不回退）；
5. 模板 schema 与创建端点：capability.line 合法/未知线 400 / 未传则不带 line_id。

为什么断言"绝不新增"：分身侧没有审批闸门（needs_approval 只是标注），所以"钉一条更宽的线"
若被解释成"换成该线装配集"，等于按一个模板按钮给分身开 shell/写文件。
"""
from __future__ import annotations

import pytest
from flask import Flask

from agent.lines import get_line_registry, load_tool_meta
from agent.server_routes.routes_subagent import register_routes
from agent.subagent.assembly import LineUnavailable, narrow_tools_for_line
from agent.subagent.templates import validate_template
from agent.tools.subagent_tools import _default_subagent_tools


def _defaults() -> tuple:
    return tuple(_default_subagent_tools())


@pytest.fixture(scope="module")
def lines():
    return {}


def _known(line_id: str) -> bool:
    return line_id in get_line_registry().list_ids()


class TestNarrowOnlyShrinks:
    def test_未点名_原样返回(self):
        requested = _defaults()
        kept, dropped, note = narrow_tools_for_line("", requested)
        assert kept == requested, "未点名 line ⇒ 授予集合必须逐字不变（含顺序）"
        assert dropped == ()
        assert note == ""

    def test_点线后绝不新增(self):
        requested = _defaults()
        if not _known("dev"):
            pytest.skip("本机没有 dev 主线")
        kept, dropped, _note = narrow_tools_for_line("dev", requested)
        assert set(kept) <= set(requested), "收窄只能减，不许出现申请之外的工具"
        assert set(kept).isdisjoint(dropped)
        # dev 的装配集覆盖默认读集（数据事实；若主线档案改了，这里会红，由人复核）
        assert set(kept) == set(requested)

    def test_零交集主线_收窄成空且说明如实(self):
        requested = _defaults()
        meta = load_tool_meta()
        empty_lines = []
        for lid in get_line_registry().list_ids():
            kept, _d, _n = narrow_tools_for_line(lid, requested, meta=meta)
            if not kept:
                empty_lines.append(lid)
        if not empty_lines:
            pytest.skip("没有与默认读集零交集的主线")
        lid = empty_lines[0]
        kept, dropped, note = narrow_tools_for_line(lid, requested, meta=meta)
        assert kept == (), "零交集 ⇒ 空集（不回退成全授）"
        assert set(dropped) == set(requested)
        assert "零交集" in note

    def test_未知线_上抛不回退(self):
        with pytest.raises(LineUnavailable):
            narrow_tools_for_line("no-such-line-xyz", _defaults())

    def test_空申请_返回空且不抛(self):
        kept, dropped, note = narrow_tools_for_line("dev" if _known("dev") else "", ())
        assert kept == () and dropped == ()


class TestContainerView:
    """容器层：钉线时必须回显"少给了什么"（否则等于填了看不出生效）"""

    def _container(self, line_id: str):
        from types import SimpleNamespace

        from agent.subagent.container import SubagentContainer

        c = SubagentContainer.__new__(SubagentContainer)  # 不跑 __init__（无 IO 副作用）
        # 只补 run_delegation 在"收窄"之前会读到的字段：memory/autonomy 桥在默认档下是空操作
        c.config = SimpleNamespace(line_id=line_id, name="probe",
                                   memory_mode="none", memory_scope=None,
                                   autonomy_level="")
        c._is_destroyed = False
        return c

    def test_未钉线_view为空(self):
        c = self._container("")
        tools, auth, view = c._narrow_tools_by_line(("read_file",), ("read_file",))
        assert tools == ("read_file",) and auth == ("read_file",)
        assert view == {}

    def test_主线不可用_委派前就失败_不回退(self, monkeypatch):
        """线在这期间被删/停用 ⇒ 委派必须失败并带错误码，绝不回退成"照旧全授"."""
        from types import SimpleNamespace

        from agent.subagent import assembly as asm

        def _boom(*_a, **_k):
            raise asm.LineUnavailable("主线已停用: dev")

        c = self._container("dev")

        def _record(ctx, outcome, source):  # 不碰委派历史文件
            c.recorded = outcome

        c._record_delegation = _record
        monkeypatch.setattr(asm, "narrow_tools_for_line", _boom)
        ctx = SimpleNamespace(delegation_id="dlg-probe", goal="g", metadata={})
        outcome = c.run_delegation(ctx, tools=("read_file",), authorized_capabilities=("read_file",))
        assert outcome.ok is False
        assert outcome.error_code == "E_SUBAGENT_LINE_UNAVAILABLE"
        assert "不回退成全授" in outcome.error

    def test_钉线_回显kept与dropped(self):
        if not _known("recon"):
            pytest.skip("本机没有 recon 主线")
        c = self._container("recon")
        tools, auth, view = c._narrow_tools_by_line(("read_file", "grep"), ("read_file", "grep"))
        assert tools == () and auth == ()
        assert view["line"] == "recon"
        assert view["requested"] == ["read_file", "grep"]
        assert view["dropped"] == ["read_file", "grep"]
        assert "零交集" in view["note"]


class TestTemplateCapabilityLine:
    def _payload(self, line: str) -> dict:
        return {"schema_version": 1, "id": "t-line", "version": 1, "title": "带线模板",
                "capability": {"line": line}}

    def test_合法主线_通过(self):
        if not _known("dev"):
            pytest.skip("本机没有 dev 主线")
        assert validate_template(self._payload("dev")) == []

    def test_未知主线_报错(self):
        issues = validate_template(self._payload("no-such-line-xyz"))
        assert any("capability.line" in i for i in issues)

    def test_空线_等于不钉线(self):
        assert validate_template(self._payload("")) == []


class _FakeContainer:
    def __init__(self, config):
        self.config = config

    def get_status(self):
        return {"name": self.config.name}


class _FakeYunshu:
    def __init__(self):
        self.created = None

    def create_subagent(self, config):
        self.created = config
        return _FakeContainer(type("C", (), {"name": config.get("name", "")})())


@pytest.fixture
def make_client():
    def _make():
        fake = _FakeYunshu()
        state = type("S", (), {"Yunshu": fake})()
        app = Flask(__name__)
        app.config.update(TESTING=True)
        register_routes(app, state)
        return app.test_client(), fake

    return _make


class TestCreateRouteLine:
    def test_未知线_400且不建容器(self, make_client):
        client, fake = make_client()
        body = client.post("/api/subagent/create",
                           json={"name": "sa-x", "memory_provider": "default",
                                 "line_id": "no-such-line-xyz"}).get_json()
        assert body["ok"] is False
        assert fake.created is None, "未知线不许落成容器"

    def test_合法线_原样进配置(self, make_client):
        if not _known("dev"):
            pytest.skip("本机没有 dev 主线")
        client, fake = make_client()
        body = client.post("/api/subagent/create",
                           json={"name": "sa-x", "memory_provider": "default",
                                 "line_id": "dev"}).get_json()
        assert body["ok"] is True
        assert fake.created.get("line_id") == "dev"

    def test_未传线_配置里不带该键(self, make_client):
        client, fake = make_client()
        client.post("/api/subagent/create",
                    json={"name": "sa-x", "memory_provider": "default"})
        assert "line_id" not in fake.created, "未传 ≠ 传空串：不替用户表态"
