"""DSH run_code 对标：编排运行时并行子调用 + 自动 SDK 绑定。

判据：
  1) limits() 的 max_parallel 默认 4、env 夹回 1..10；
  2) Promise.all 的多个 tools.call 真正并发（宿主并发上限默认 4）；
  3) CP_ORCH_MAX_PARALLEL=1 时退化为串行（与改动前同口径）；
  4) 白名单工具在脚本里有 tools.<名>(args) 绑定与 tools.list()；
  5) calls 计数仍逐条计数（被拒/上限路径与串行时代同口径）。
"""
from __future__ import annotations

import shutil
import time

import pytest

from agent.orchestration import runtime


def _node_available() -> bool:
    if shutil.which(runtime.node_binary()) is None:
        return False
    try:
        return bool(runtime.probe_node().get("ok"))
    except Exception:  # noqa: BLE001 探针异常按不可用处理（跳过而不是假红）
        return False


NODE_ONLY = pytest.mark.skipif(
    not _node_available(),
    reason="本机 node 缺失或缺少 --permission/--allow-net（CI 不要求装 node）")


@pytest.fixture(autouse=True)
def _isolate(monkeypatch, tmp_path):
    runtime.reset_probe_cache()
    monkeypatch.setattr(runtime, "RUN_ROOT", tmp_path / "orchestration")
    monkeypatch.setenv(runtime.ENABLED_ENV, "0")
    for key in (runtime.NODE_PATH_ENV, runtime.TIMEOUT_ENV, runtime.MAX_CALLS_ENV,
                runtime.MAX_OUTPUT_ENV, runtime.MAX_MEMORY_ENV, runtime.RESULT_CHARS_ENV,
                runtime.MAX_PARALLEL_ENV, "CP_ORCH_ALLOW_NON_READ"):
        monkeypatch.delenv(key, raising=False)
    yield
    runtime.reset_probe_cache()


@pytest.fixture
def registered_read_tool(monkeypatch):
    from agent.tools.file_tools_reg import register_all as reg_file

    reg_file(None)
    return "read_file"


class TestMaxParallelLimit:
    def test_默认4且夹回区间(self, monkeypatch):
        assert runtime.limits()["max_parallel"] == runtime.DEFAULT_MAX_PARALLEL == 4
        monkeypatch.setenv(runtime.MAX_PARALLEL_ENV, "99")
        assert runtime.limits()["max_parallel"] == runtime.MAX_MAX_PARALLEL == 10
        monkeypatch.setenv(runtime.MAX_PARALLEL_ENV, "0")
        assert runtime.limits()["max_parallel"] == 1
        monkeypatch.setenv(runtime.MAX_PARALLEL_ENV, "abc")
        assert runtime.limits()["max_parallel"] == runtime.DEFAULT_MAX_PARALLEL

    def test_子进程env透传白名单工具名(self, tmp_path):
        env = runtime._child_env(tmp_path, runtime.limits(), ("read_file", "grep"))
        assert env["ORCH_TOOLS"] == "read_file,grep"
        assert "FLASK_API_TOKEN" not in env


class TestParallelCalls:
    def _fake_slow_tool(self, monkeypatch, delay: float = 0.3):
        seen = []

        def fake(name, args, **kwargs):
            seen.append((name, dict(args)))
            time.sleep(delay)
            return True, {"ok": True, "value": {"tool": name, "path": args.get("path", "")}}

        monkeypatch.setattr(runtime, "_call_tool", fake)
        return seen

    @NODE_ONLY
    def test_promise_all_默认并发(self, monkeypatch, registered_read_tool):
        monkeypatch.setenv(runtime.ENABLED_ENV, "1")
        seen = self._fake_slow_tool(monkeypatch, 0.3)
        script = (
            "const t0 = Date.now();"
            "const rs = await Promise.all([tools.call('read_file', {path:'a'}),"
            " tools.call('read_file', {path:'b'}), tools.call('read_file', {path:'c'}),"
            " tools.call('read_file', {path:'d'})]);"
            "return {ms: Date.now() - t0, oks: rs.map(r => r.ok),"
            " paths: rs.map(r => r.value.path)};"
        )
        result = runtime.run(script, timeout_sec=30)
        assert result["ok"] is True, result
        assert result["calls"] == 4 and result["denied"] == 0
        assert result["result"]["oks"] == [True, True, True, True]
        assert result["result"]["paths"] == ["a", "b", "c", "d"]
        assert len(seen) == 4
        # 并行：4 次 × 0.3s 串行要 ≥1.2s；并行应显著小于 1.0s（给 Windows 调度留余量）
        assert result["result"]["ms"] < 1000, result["result"]
        assert result["result"]["ms"] >= 250, result["result"]

    @NODE_ONLY
    def test_max_parallel_为1时串行(self, monkeypatch, registered_read_tool):
        monkeypatch.setenv(runtime.ENABLED_ENV, "1")
        monkeypatch.setenv(runtime.MAX_PARALLEL_ENV, "1")
        self._fake_slow_tool(monkeypatch, 0.25)
        script = (
            "const t0 = Date.now();"
            "const rs = await Promise.all([tools.call('read_file', {path:'a'}),"
            " tools.call('read_file', {path:'b'})]);"
            "return {ms: Date.now() - t0, oks: rs.map(r => r.ok)};"
        )
        result = runtime.run(script, timeout_sec=30)
        assert result["ok"] is True, result
        assert result["calls"] == 2
        assert result["result"]["ms"] >= 420, result["result"]

    @NODE_ONLY
    def test_promise_all_仍逐条计入调用上限(self, monkeypatch, registered_read_tool):
        monkeypatch.setenv(runtime.ENABLED_ENV, "1")
        self._fake_slow_tool(monkeypatch, 0.05)
        script = (
            "const rs = await Promise.all(["
            " tools.call('read_file', {path:'a'}),"
            " tools.call('read_file', {path:'b'}),"
            " tools.call('read_file', {path:'c'})]);"
            "return rs.map(r => r.ok);"
        )
        result = runtime.run(script, timeout_sec=30, max_calls=2)
        assert result["code"] == "cap_calls"
        assert result["calls"] == 3

    @NODE_ONLY
    def test_L3工具仍被白名单拒(self, monkeypatch, registered_read_tool):
        monkeypatch.setenv(runtime.ENABLED_ENV, "1")
        script = "const r = await tools.call('shell_execute', {command:'echo hi'}); return r;"
        result = runtime.run(script, allow_tools=["shell_execute"], timeout_sec=30)
        assert result["ok"] is True
        assert result["result"]["code"] == "denied_tool"
        assert result["denied"] == 1


class TestGeneratedSdk:
    @NODE_ONLY
    def test_tools点工具名与list(self, monkeypatch, registered_read_tool):
        monkeypatch.setenv(runtime.ENABLED_ENV, "1")
        script = (
            "const names = await tools.list();"
            "const r = await tools.read_file({path: 'README.md', range: '1-1'});"
            "return {names, ok: r.ok, fn: typeof tools.read_file, listFn: typeof tools.list,"
            " callFn: typeof tools.call, denied: typeof tools.shell_execute};"
        )
        result = runtime.run(script, timeout_sec=30)
        assert result["ok"] is True, result
        res = result["result"]
        assert "read_file" in res["names"]
        assert res["names"] == result["whitelist"]
        assert res["ok"] is True and res["fn"] == "function"
        assert res["listFn"] == "function" and res["callFn"] == "function"
        assert res["denied"] == "undefined"  # 白名单外的工具不会变成绑定
        assert result["calls"] == 1

    @NODE_ONLY
    def test_白名单为空时绑定为空(self, monkeypatch, registered_read_tool):
        monkeypatch.setenv(runtime.ENABLED_ENV, "1")
        from agent.orchestration import whitelist as _wl

        monkeypatch.setattr(_wl, "resolve", lambda **_kw: {"ok": True, "tools": (), "line": ""})
        script = (
            "const names = await tools.list();"
            "return {names, rf: typeof tools.read_file, callFn: typeof tools.call};"
        )
        result = runtime.run(script, timeout_sec=30)
        assert result["ok"] is True, result
        assert result["result"] == {"names": [], "rf": "undefined", "callFn": "function"}


class TestToolSurfaceParity:
    def test_工具描述含SDK与并行(self):
        from agent import tools as _tools
        from agent.tools.orchestration_tools import register_all

        register_all(None)
        desc = _tools._registry["run_orchestration_script"]["description"]
        assert "Promise.all" in desc
        assert "tools.list()" in desc
        assert "CP_ORCH_MAX_PARALLEL" in desc


class TestWidenedToolsInScript:
    @NODE_ONLY
    def test_写与网络工具获得SDK绑定并交宿主执行(self, monkeypatch, registered_read_tool):
        """Owner 2026-12-30：写/网络 L0–L2 进脚本白名单后，tools.<名> 绑定照样可用"""
        monkeypatch.setenv(runtime.ENABLED_ENV, "1")
        from agent.orchestration import whitelist as _wl

        monkeypatch.setattr(_wl, "resolve", lambda **_kw: {
            "ok": True, "tools": ("write_file", "web_get"), "line": ""})
        seen = []

        def fake(name, args, **kwargs):
            seen.append(name)
            return True, {"ok": True, "value": {"tool": name}}

        monkeypatch.setattr(runtime, "_call_tool", fake)
        script = (
            "const names = await tools.list();"
            "const a = await tools.write_file({path:'x', content:'y'});"
            "const b = await tools.web_get({url:'https://example.invalid'});"
            "return {names, a: a.ok, b: b.ok, wf: typeof tools.write_file};"
        )
        result = runtime.run(script, timeout_sec=30)
        assert result["ok"] is True, result
        assert seen == ["write_file", "web_get"]
        assert result["result"] == {"names": ["write_file", "web_get"],
                                     "a": True, "b": True, "wf": "function"}
        assert result["calls"] == 2
