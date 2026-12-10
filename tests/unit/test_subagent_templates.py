# -*- coding: utf-8 -*-
"""分身模板（P1）—— 单测

## 这个文件锁什么

模板是把"配好的分身"变成可复用配方的入口，最容易出的错不是崩溃，而是**假字段**：
页面上多了一个输入框、后端没有消费者 ⇒ 用户填了不生效（本仓称之为 L1 声明型）。
所以除了常规 CRUD，这里钉死三件事：

1. **严格白名单**：出现未声明的键必须报错（不许静默忽略，否则"多填的键"永远没人发现）；
2. **每个可填字段都有消费方**：FIELD_CONSUMERS 覆盖全部可填字段，且指到的文件真实存在；
3. **内置模板只读**：覆盖/删除内置模板必须明确拒绝（不是静默跳过）。
"""
from __future__ import annotations

import os

import pytest

from agent.subagent import templates as T


def _valid(**over):
    payload = {
        "schema_version": 1, "id": "my-review", "version": 1, "title": "我的审查",
        "description": "只读审查",
        "identity": {"role_template": "code_review", "role_mode": "template"},
        "governance": {"permissions": ["read"], "memory_mode": "none"},
        "runtime": {"model_id": "", "ttl_seconds": 0},
    }
    payload.update(over)
    return payload


# ── 结构校验 ────────────────────────────────────────────────

def test_合法模板零问题():
    assert T.validate_template(_valid()) == []


def test_未知顶层字段要报错():
    issues = T.validate_template(_valid(soul={"x": 1}))
    assert any("未知顶层字段" in i and "soul" in i for i in issues)


def test_未接线字段要报错_而不是静默忽略():
    # 【2026-12-10 更新】capability.line 已接线（SubagentConfig.line_id + 委派发车处收窄，
    # 消费方 agent/subagent/assembly.py::narrow_tools_for_line）⇒ 它不再是"未接线字段"。
    # 但 capability 下**别的键**仍然没有消费者（工具/技能/窗口），必须继续报错：
    # 开放一个键不等于开放一整节。
    p = _valid()
    p["capability"] = {"line": "dev", "tools": ["shell_execute"]}
    issues = T.validate_template(p)
    assert any("capability.tools" in i for i in issues), "capability 下只有 line 可填"
    # 未注册的主线同样报错（不是静默接受一条"不存在的线"）
    p2 = _valid()
    p2["capability"] = {"line": "no-such-line-xyz"}
    assert any("capability.line" in i for i in T.validate_template(p2))


def test_未知角色要报错():
    p = _valid()
    p["identity"]["role_template"] = "not-a-role"
    issues = T.validate_template(p)
    assert any("role_template" in i for i in issues)


def test_默认档给自由文本要报错_填了不生效():
    p = _valid()
    p["identity"]["role_text"] = "你是一个海盗"
    issues = T.validate_template(p)
    assert any("role_text" in i for i in issues)
    # 显式开档后同一份文本就合法
    p["identity"]["role_mode"] = "template+text"
    assert T.validate_template(p) == []


def test_非法权限与非法ttl要报错():
    p = _valid()
    p["governance"]["permissions"] = ["read", "root"]
    p["runtime"]["ttl_seconds"] = -1
    issues = T.validate_template(p)
    assert any("permissions" in i for i in issues)
    assert any("ttl_seconds" in i for i in issues)


def test_schema_version必须匹配():
    issues = T.validate_template(_valid(schema_version=99))
    assert any("schema_version" in i for i in issues)


# ── 保存 / 读取 / 删除（落点隔离到 tmp）────────────────────

@pytest.fixture()
def store(tmp_path, monkeypatch):
    builtin = tmp_path / "config" / "subagent_templates"
    user = tmp_path / "data" / "subagent_templates"
    builtin.mkdir(parents=True)
    (builtin / "code-review.yaml").write_text(
        "schema_version: 1\nid: code-review\nversion: 1\ntitle: 内置\n", encoding="utf-8")
    monkeypatch.setattr(T, "BUILTIN_DIR", builtin)
    monkeypatch.setattr(T, "USER_DIR", user)
    return builtin, user


def test_保存后能列出并读回_且不留临时文件(store):
    _, user = store
    rec = T.save_template(_valid())
    assert rec["builtin"] is False and rec["id"] == "my-review"
    assert (user / "my-review.yaml").is_file()
    assert not list(user.glob("*.tmp"))
    ids = [t["id"] for t in T.list_templates()]
    assert "my-review" in ids and "code-review" in ids
    got = T.get_template("my-review")
    assert got and got["governance"]["permissions"] == ["read"] and got["runtime"]["ttl_seconds"] == 0


def test_内置模板只读_覆盖与删除都要拒绝(store):
    with pytest.raises(ValueError) as err:
        T.save_template(_valid(id="code-review"))
    assert "内置模板只读" in str(err.value)
    with pytest.raises(ValueError) as err2:
        T.delete_template("code-review")
    assert "内置模板只读" in str(err2.value)


def test_删除用户模板(store):
    T.save_template(_valid())
    assert T.delete_template("my-review") is True
    assert T.get_template("my-review") is None
    assert T.delete_template("my-review") is False   # 再删一次 = 不存在


def test_校验不过不落盘(store):
    _, user = store
    with pytest.raises(ValueError):
        T.save_template(_valid(governance={"permissions": ["root"]}))
    assert not user.exists() or not list(user.glob("*.yaml"))


# ── 「字段必须有消费者」守卫 ───────────────────────────────

def test_每个可填字段都声明了消费方且文件真实存在():
    allowed = set()
    for section, keys in T._ALLOWED_KEYS.items():
        for key in keys:
            allowed.add(section + "." + key)
    assert set(T.FIELD_CONSUMERS) == allowed, "可填字段与消费方声明必须一一对应"
    for field, rel in T.FIELD_CONSUMERS.items():
        assert os.path.isfile(os.path.join(str(T.ROOT), rel)), (field, rel)


def test_内置模板不含未接线字段():
    """内置模板是示范：它只能用有消费者的字段，否则等于官方教人填假字段。"""
    for tpl in T.list_templates():
        assert T.validate_template(tpl) == [], (tpl["id"], T.validate_template(tpl))


def test_内置模板随包存在且可解析():
    ids = {t["id"] for t in T.list_templates() if t["builtin"]}
    assert {"code-review", "research", "sandboxed-run", "starter-blank"} <= ids


def test_内置模板若钉了主线_那条线必须装得上():
    """钉线的内置模板必须有闸：线不存在/被停用 ⇒ 套用模板会 400，而且是"查不出的坑"

    【为什么加这条】既定口径是"内置模板刻意不钉线"（内置要能装在任何实例上，而某条线
    是否存在/启用是**目标机事实**，见 §11.136.2）。2026-12-10 晚 `network-engineer`
    破了这条 —— 它需要 netops 的技能段与 48K 窗口，所以钉了线。既然钉了，就得让
    "线不在了/被停用"在 CI 先红，而不是让用户点「套用模板」时收到 400。
    """
    from agent.lines import get_line_registry

    reg = get_line_registry()
    for tpl in T.list_templates():
        line = (tpl.get("capability") or {}).get("line") or ""
        if not line:
            continue
        prof = reg.load(line)
        assert prof is not None, f"内置模板 {tpl['id']} 钉了不存在的线 {line}"
        assert prof.enabled, f"内置模板 {tpl['id']} 钉了已停用的线 {line}"
