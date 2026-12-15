# -*- coding: utf-8 -*-
"""看护任务自愈（service_install.ensure_task + deploy 收尾）单测（2026-12-06）

判据：
  · 任务存在且启用 ⇒ 不重建（不碰 schtasks /Create）；
  · 缺失 ⇒ 用当前用户 S4U / Highest（XML 注册）重建并复查（不再 /RU SYSTEM）；
  · 重建失败 ⇒ ok=False 且**不抛**（部署不因自愈失败而失败）；
  · 存在但被禁用 ⇒ /Change /ENABLE，repaired=True；
  · 非 Windows ⇒ skipped，不调用 schtasks。

【为什么要有】YunshuWorkbench 当天两次自行消失（任务文件被删）；任务在=进程挂了 5 分钟内
会被拉起，任务没了就没人管。部署是唯一保证有人执行的时点，收尾必须检查一次。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import service_install as S  # noqa: E402


class _Proc:
    def __init__(self, rc: int = 0, out: str = "", err: str = "") -> None:
        self.returncode = rc
        self.stdout = out
        self.stderr = err


class _FakeSchtasks:
    """按顺序回放结果，并记录每次调用的参数"""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.xmls = []

    def __call__(self, *args):
        call = [str(a) for a in args]
        self.calls.append(call)
        if "/Create" in call and "/XML" in call and call.index("/XML") + 1 < len(call):
            try:
                raw = Path(call[call.index("/XML") + 1]).read_bytes()
                self.xmls.append(raw.decode("utf-16", "replace"))
            except OSError:
                self.xmls.append("")
        if not self.responses:
            return _Proc(1)
        return self.responses.pop(0)


def _xml(enabled: bool) -> _Proc:
    return _Proc(0, "<Task><Settings><Enabled>%s</Enabled></Settings></Task>"
                 % ("true" if enabled else "false"))


def test_任务存在且启用_不重建(monkeypatch):
    fake = _FakeSchtasks([_Proc(0), _xml(True)])
    monkeypatch.setattr(S, "_schtasks", fake)
    out = S.ensure_task(platform="win32", python_exe="py.exe")
    assert out["ok"] is True and out["exists"] is True and out["created"] is False
    assert out["enabled"] is True
    assert not any("/Create" in c for c in fake.calls), "已有任务不许重建"


def test_任务缺失_按S4U重建并复查(monkeypatch):
    fake = _FakeSchtasks([_Proc(1), _Proc(0), _Proc(0), _xml(True)])
    monkeypatch.setattr(S, "_schtasks", fake)
    out = S.ensure_task(platform="win32", python_exe="C:\\py.exe",
                        subject="DESKTOP-CN00D5I\\AdminWT")
    assert out["created"] is True and out["ok"] is True and out["exists"] is True
    create = [c for c in fake.calls if "/Create" in c][0]
    assert "/XML" in create, "S4U 必须走 XML 注册（schtasks /RU 不能设 S4U）"
    assert "SYSTEM" not in create and "/RU" not in create, "不得再回落 SYSTEM"
    xml = fake.xmls[-1]
    assert "<LogonType>S4U</LogonType>" in xml
    assert "<RunLevel>HighestAvailable</RunLevel>" in xml
    assert "DESKTOP-CN00D5I\\AdminWT" in xml
    assert "<Interval>PT5M</Interval>" in xml
    assert "C:\\py.exe" in xml and "service_run.py" in xml
    assert out["subject"] == "DESKTOP-CN00D5I\\AdminWT"


def test_重建失败_不抛且落_error(monkeypatch):
    fake = _FakeSchtasks([_Proc(1), _Proc(2, err="拒绝访问")])
    monkeypatch.setattr(S, "_schtasks", fake)
    out = S.ensure_task(platform="win32", python_exe="py.exe")
    assert out["ok"] is False and out["created"] is False
    assert "Create" in out["error"]


def test_存在但被禁用_重新启用(monkeypatch):
    fake = _FakeSchtasks([_Proc(0), _xml(False), _Proc(0), _xml(True)])
    monkeypatch.setattr(S, "_schtasks", fake)
    out = S.ensure_task(platform="win32", python_exe="py.exe")
    assert out["repaired"] is True and out["ok"] is True and out["enabled"] is True
    assert any("/Change" in c and "/ENABLE" in c for c in fake.calls)


def test_非_windows_跳过(monkeypatch):
    fake = _FakeSchtasks([])
    monkeypatch.setattr(S, "_schtasks", fake)
    out = S.ensure_task(platform="linux")
    assert out["skipped"] == "not-windows" and out["ok"] is True
    assert fake.calls == []


# ── 每日自检（2026-12-07 P1 复发：任务在服务运行期间被删）──
class _Sched:
    def __init__(self):
        self.tasks = []

    def add_cron_task(self, **kw):
        self.tasks.append(kw)


def test_每日自检注册_零token与时刻():
    sch = _Sched()
    out = S.register_daily_check(sch, hour=7, minute=40)
    assert out["status"] == "scheduled"
    task = sch.tasks[0]
    assert task["name"] == S.DAILY_CHECK_NAME
    assert task["hour"] == 7 and task["minute"] == 40
    assert task["zero_token"] is True, "自检只跑 schtasks，不调 LLM"


def test_每日自检_健康时_ok(monkeypatch):
    sch = _Sched()
    S.register_daily_check(sch)
    monkeypatch.setattr(
        S, "ensure_task",
        lambda **kw: {"ok": True, "exists": True, "created": False, "repaired": False},
    )
    out = sch.tasks[0]["func"]()
    assert out["status"] == "ok" and out["created"] is False


def test_每日自检_缺失会重建(monkeypatch):
    sch = _Sched()
    S.register_daily_check(sch)
    monkeypatch.setattr(
        S, "ensure_task",
        lambda **kw: {"ok": True, "exists": True, "created": True, "repaired": False},
    )
    assert sch.tasks[0]["func"]()["created"] is True


def test_每日自检_身份是服务账号就抛_不再静默(monkeypatch):
    """2026-12-10 实伤：后端运行期被看护换成 SYSTEM，三处读数仍一致、只有 GetOwner 看得出。

    自检不自愈（它自己就跑到那个 SYSTEM 进程里，没有用户凭据），但必须**天天点名**。
    """
    sch = _Sched()
    S.register_daily_check(sch)
    monkeypatch.setattr(
        S, "ensure_task",
        lambda **kw: {"ok": True, "exists": True, "created": False, "repaired": False})
    monkeypatch.setattr(
        S, "identity_problem",
        lambda: "后端运行身份是服务账号 SYSTEM：gh / git push 等依赖用户凭据的能力会静默退化")
    try:
        sch.tasks[0]["func"]()
    except RuntimeError as exc:
        assert "服务账号" in str(exc) and "静默退化" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("身份错了必须抛（调度器才会记 task.failed 进消息中心）")


def test_每日自检_身份正常时_ok(monkeypatch):
    sch = _Sched()
    S.register_daily_check(sch)
    monkeypatch.setattr(
        S, "ensure_task",
        lambda **kw: {"ok": True, "exists": True, "created": False, "repaired": False})
    monkeypatch.setattr(S, "identity_problem", lambda: "")
    out = sch.tasks[0]["func"]()
    assert out["status"] == "ok" and out["identity"] == "interactive"


def test_身份判定_服务账号名单与交互用户(monkeypatch):
    """纯函数口径：名单里的账号才算服务账号（不按"看起来像"猜）。"""
    from agent.build_info import identity_from_username

    for name in (r"NT AUTHORITY\SYSTEM", "SYSTEM", r"NT AUTHORITY\NETWORK SERVICE"):
        assert identity_from_username(name)["service_account"] is True, name
    for name in (r"DESKTOP-CN00D5I\AdminWT", "Administrator", ""):
        assert identity_from_username(name)["service_account"] is False, name


def test_每日自检_修不好就抛_进消息中心(monkeypatch):
    sch = _Sched()
    S.register_daily_check(sch)
    monkeypatch.setattr(S, "ensure_task", lambda **kw: {"ok": False, "error": "access denied"})
    try:
        sch.tasks[0]["func"]()
    except RuntimeError as exc:
        assert "看护任务自检失败" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("自检失败必须抛（调度器才会记 task.failed）")
