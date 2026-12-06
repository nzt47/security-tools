# -*- coding: utf-8 -*-
"""看护任务自愈（service_install.ensure_task + deploy 收尾）单测（2026-12-06）

判据：
  · 任务存在且启用 ⇒ 不重建（不碰 schtasks /Create）；
  · 缺失 ⇒ 用 /RU SYSTEM 重建并复查；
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

    def __call__(self, *args):
        self.calls.append([str(a) for a in args])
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


def test_任务缺失_按_system_重建并复查(monkeypatch):
    fake = _FakeSchtasks([_Proc(1), _Proc(0), _Proc(0), _xml(True)])
    monkeypatch.setattr(S, "_schtasks", fake)
    out = S.ensure_task(platform="win32", python_exe="C:\\py.exe")
    assert out["created"] is True and out["ok"] is True and out["exists"] is True
    create = [c for c in fake.calls if "/Create" in c][0]
    assert "/RU" in create and "SYSTEM" in create, "必须按 SYSTEM 注册（跨会话存活）"
    assert any("py.exe" in x for x in create)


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
