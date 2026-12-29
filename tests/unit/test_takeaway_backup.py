"""带走包每日备份（takeaway_backup）单测（2026-12-06）

判据（fail-closed）：
  · 配置非法要显式失败（时刻/条目），不静默改默认；
  · plan 只读（不建目录、不写文件）；
  · verify 必须回读 tar 逐文件比对：篡改/缺文件 ⇒ ok=False；
  · 保留策略永不删最新，日备/周备各留一份；
  · 与 UI 手动构建互斥（手动在跑 ⇒ 本轮让路，不报失败）；
  · 失败要落 last.json（带 error_code）；成功要落 last+index 并删锁。
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import sqlite3
import sys
import tarfile
import threading
import time
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.subagent import takeaway_backup as B  # noqa: E402


def _env(tmp_path: Path) -> dict:
    return {"CP_TAKEAWAY_BACKUP_DIR": str(tmp_path / "bk"),
            "CP_TAKEAWAY_PACK_DIR": str(tmp_path / "packs")}


@pytest.fixture(autouse=True)
def _reset_async_flag():
    """进程内 _STARTING 是模块级单飞标记：用例互不影响（也防上一个用例的线程残留）"""
    B._STARTING = False
    yield
    B._STARTING = False


def _make_pack(dest: Path, name: str, payloads: dict, *, bad_checksum: bool = False) -> Path:
    """造一个带 manifest 的 tar（模拟构建产物）"""
    pack = dest / name
    checks = {}
    for rel, data in payloads.items():
        path = pack / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        checks[rel] = hashlib.sha256(data).hexdigest()
    if bad_checksum:
        first = sorted(checks)[0]
        checks[first] = "0" * 64
    manifest = {"checksums": checks, "checksums_truncated": False}
    (pack / "pack_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    tar = dest / (name + ".tar.gz")
    with tarfile.open(tar, "w:gz") as tf:
        for rel, data in payloads.items():
            info = tarfile.TarInfo(name + "/" + rel)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
        body = json.dumps(manifest, ensure_ascii=False).encode("utf-8")
        info = tarfile.TarInfo(name + "/pack_manifest.json")
        info.size = len(body)
        tf.addfile(info, io.BytesIO(body))
    return tar


class _Proc:
    pid = 424242

    def __init__(self, rc: int) -> None:
        self.returncode = rc

    def poll(self):
        return self.returncode


# ── 配置 ──────────────────────────────────────────────────
def test_默认配置合法且可改(tmp_path):
    cfg = B.config(_env(tmp_path))
    assert cfg["valid"] and cfg["error"] == ""
    assert cfg["at"] == "03:00" and cfg["hour"] == 3 and cfg["minute"] == 0
    assert cfg["enabled"] is False, "默认关：手动成功一次后再开"
    assert cfg["keep_daily"] == 7 and cfg["keep_weekly"] == 4
    assert cfg["include_env"] is True
    assert cfg["extra_items"] == ["health", "replays", "collab"]
    assert cfg["dir"].endswith("bk")


def test_非法时刻与未知条目显式报错(tmp_path):
    env = _env(tmp_path)
    env.update({"CP_TAKEAWAY_BACKUP_AT": "25:99", "CP_TAKEAWAY_BACKUP_EXTRA_ITEMS": "health,nope"})
    cfg = B.config(env)
    assert cfg["valid"] is False
    assert "HH:MM" in cfg["error"] and "nope" in cfg["error"]


def test_备份条目等于full默认加health_replays与collab(tmp_path):
    items = B.backup_items(B.config(_env(tmp_path)))
    defaults = [i for i, on in B._cat.default_selection("full").items() if on]
    assert set(defaults).issubset(set(items))
    assert {"health", "replays", "collab"}.issubset(set(items))
    assert "lifetrace" not in items, "lifetrace 不进日备"


def test_不带env时条目里没有env(tmp_path):
    env = _env(tmp_path)
    env["CP_TAKEAWAY_BACKUP_INCLUDE_ENV"] = "false"
    assert "env" not in B.backup_items(B.config(env))


# ── plan（只读） ───────────────────────────────────────────
def test_plan只读不建目录(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "data").mkdir(parents=True)
    (repo / "data" / "ui_settings.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(B._cat, "repo_root", lambda: str(repo))
    monkeypatch.setattr(B._cat, "tracked_files", lambda root: [])
    env = _env(tmp_path)
    doc = B.plan(env, now=datetime(2026, 12, 6, 12, 0))
    assert doc["read_only"] is True
    assert not (tmp_path / "bk").exists(), "plan 不许建目录"
    assert doc["item_count"] >= 30
    assert doc["next_at"].startswith("2026-12-07T03:00")


# ── 校验 ──────────────────────────────────────────────────
def test_verify通过(tmp_path):
    tar = _make_pack(tmp_path, "full-20261206-030000", {"app/a.txt": b"hello"})
    doc = B.verify(str(tar))
    assert doc["ok"] is True and doc["checked"] == 1 and doc["mismatch"] == []


def test_verify篡改一个字节必红(tmp_path):
    tar = _make_pack(tmp_path, "full-20261206-030001", {"app/a.txt": b"hello"},
                     bad_checksum=True)
    doc = B.verify(str(tar))
    assert doc["ok"] is False and doc["mismatch_count"] == 1


def test_verify缺文件必红(tmp_path):
    tar = _make_pack(tmp_path, "full-20261206-030002", {"app/a.txt": b"hello"})
    # 去掉 staging 清单以外的真实文件：重写 tar 只留清单
    with tarfile.open(tar, "w:gz") as tf:
        body = json.dumps({"checksums": {"app/a.txt": "x" * 64},
                           "checksums_truncated": False}).encode()
        info = tarfile.TarInfo("full-20261206-030002/pack_manifest.json")
        info.size = len(body)
        tf.addfile(info, io.BytesIO(body))
    import shutil
    shutil.rmtree(tmp_path / "full-20261206-030002")
    doc = B.verify(str(tar))
    assert doc["ok"] is False and doc["missing_count"] == 1


# ── 保留 ──────────────────────────────────────────────────
def test_prune保留日与周且不删最新(tmp_path):
    dest = tmp_path / "bk" / "full"
    dest.mkdir(parents=True)
    for day in range(1, 11):
        name = "full-202612%02d-030000" % day
        (dest / (name + ".tar.gz")).write_bytes(b"x")
        (dest / name).mkdir()
    doc = B.prune(_env(tmp_path), keep_daily=2, keep_weekly=1)
    kept = sorted(doc["kept"])
    assert "full-20261210-030000.tar.gz" in kept, "最新一份永不删"
    assert len(kept) == 2, kept
    assert len(doc["deleted"]) == 8
    assert not (dest / "full-20261201-030000").exists(), "staging 跟着删"


# ── 执行 ──────────────────────────────────────────────────
def _fake_plan(environ=None, now=None):
    return {"items": ["env"], "item_count": 1, "files": 1, "bytes": 1000,
            "free_bytes": 10 ** 12, "required_bytes": 5 * B.GB, "space_ok": True,
            "target": str(B.profile_dir(environ)), "prune_candidates": []}


def test_加密开关fail_closed(tmp_path):
    env = _env(tmp_path)
    env["CP_TAKEAWAY_BACKUP_ENCRYPT"] = "true"
    with pytest.raises(B.BackupError) as exc:
        B.run(environ=env)
    assert exc.value.code == B.E_BACKUP_ENCRYPT_UNSUPPORTED


def test_手动构建在跑则让路不报失败(tmp_path, monkeypatch):
    env = _env(tmp_path)
    monkeypatch.setattr(B._build, "read_status",
                        lambda *a, **k: {"status": "running"})
    entry = B.run(environ=env)
    assert entry["status"] == "skipped"
    assert (tmp_path / "bk" / "last.json").exists()


def test_空间不足落失败并带错误码(tmp_path, monkeypatch):
    env = _env(tmp_path)
    doc = _fake_plan(env)
    doc.update({"space_ok": False, "required_bytes": 100 * B.GB, "free_bytes": B.GB})
    monkeypatch.setattr(B, "plan", lambda environ=None, now=None: doc)
    with pytest.raises(B.BackupError) as exc:
        B.run(environ=env)
    assert exc.value.code == B.E_BACKUP_NO_SPACE
    last = json.loads((tmp_path / "bk" / "last.json").read_text(encoding="utf-8"))
    assert last["status"] == "failed" and last["error_code"] == B.E_BACKUP_NO_SPACE


def test_并发备份被锁拒绝(tmp_path, monkeypatch):
    env = _env(tmp_path)
    root = B.backup_root(env)
    root.mkdir(parents=True)
    (root / "backup.lock").write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")
    with pytest.raises(B.BackupError) as exc:
        B.run(environ=env)
    assert exc.value.code == B.E_BACKUP_RUNNING


def test_成功路径写last与index并删锁(tmp_path, monkeypatch):
    env = _env(tmp_path)
    monkeypatch.setattr(B, "plan", _fake_plan)

    def fake_spawn(argv, log_path):
        dest = Path(argv[argv.index("--dest") + 1])
        name = argv[argv.index("--name") + 1]
        dest.mkdir(parents=True, exist_ok=True)
        _make_pack(dest, name, {"app/a.txt": b"hello"})
        log_path.write_text("[takeaway] 已交付到下载目录\n", encoding="utf-8")
        return _Proc(0)

    monkeypatch.setattr(B, "_spawn", fake_spawn)
    entry = B.run(environ=env, timeout=10, poll=0, sleep=lambda s: None)
    assert entry["status"] == "success"
    assert entry["files"] == 1 and entry["verify"]["ok"] is True
    last = json.loads((tmp_path / "bk" / "last.json").read_text(encoding="utf-8"))
    assert last["status"] == "success" and last["bytes"] > 0
    index = json.loads((tmp_path / "bk" / "index.json").read_text(encoding="utf-8"))
    assert len(index["entries"]) == 1
    assert not (tmp_path / "bk" / "backup.lock").exists(), "锁必须释放"
    st = B.status(env)
    assert st["last"]["status"] == "success" and st["stale"] is False


# ── 异步触发（UI「手动备份」） ─────────────────────────────
def test_start_async首次返回running_重复调用报已在跑(tmp_path, monkeypatch):
    """起线程后立刻返回；线程还没写 lock 的窗口期也要拦住第二次点击（_STARTING）"""
    release = threading.Event()
    entered = threading.Event()
    calls = []

    def fake_run(**kwargs):
        calls.append(kwargs)
        entered.set()
        release.wait(5)
        return {"status": "success"}

    monkeypatch.setattr(B, "run", fake_run)
    env = _env(tmp_path)
    doc = B.start_async(environ=env)
    assert doc["status"] == "running" and doc["profile"] == B.PROFILE
    assert doc["started_at"], "返回体要带 started_at（前端提示已提交用）"
    assert entered.wait(5), "后台线程必须真的开始跑 run()"

    with pytest.raises(B.BackupError) as exc:
        B.start_async(environ=env)
    assert exc.value.code == B.E_BACKUP_RUNNING
    assert len(calls) == 1, "第二次点击不许再起一个 run()"

    release.set()
    for _ in range(200):
        if not B._STARTING:
            break
        time.sleep(0.02)
    assert B._STARTING is False, "线程结束后要清掉进程内标记（否则永远 409）"


def test_start_async锁指向存活进程也算在跑(tmp_path, monkeypatch):
    """backup.lock 指向存活 pid（定时任务/CLI 在跑）时，手动备份同样 409"""
    monkeypatch.setattr(B, "_lock_pid", lambda environ=None: os.getpid())
    with pytest.raises(B.BackupError) as exc:
        B.start_async(environ=_env(tmp_path))
    assert exc.value.code == B.E_BACKUP_RUNNING
    assert B._STARTING is False, "拒绝路径不许留下单飞标记"


def test_start_async配置非法或加密_起线程前就拒绝(tmp_path):
    """fail-closed：这两类必定失败，不该先回 202 再在后台烧 100s 才失败"""
    bad = _env(tmp_path)
    bad["CP_TAKEAWAY_BACKUP_AT"] = "25:99"
    with pytest.raises(B.BackupError) as exc:
        B.start_async(environ=bad)
    assert exc.value.code == B.E_BACKUP_BAD_CONFIG

    enc = _env(tmp_path)
    enc["CP_TAKEAWAY_BACKUP_ENCRYPT"] = "true"
    with pytest.raises(B.BackupError) as exc2:
        B.start_async(environ=enc)
    assert exc2.value.code == B.E_BACKUP_ENCRYPT_UNSUPPORTED
    assert B._STARTING is False


# ── 恢复演练（--drill） ────────────────────────────────────
def _db_bytes(tmp_path: Path) -> bytes:
    p = tmp_path / "_seed.db"
    conn = sqlite3.connect(str(p))
    conn.execute("CREATE TABLE t(x)")
    conn.execute("INSERT INTO t VALUES (1)")
    conn.commit()
    conn.close()
    data = p.read_bytes()
    p.unlink()
    return data


def test_演练通过_逐文件校验与sqlite检查(tmp_path):
    dest = tmp_path / "bk"
    dest.mkdir()
    tar = _make_pack(dest, "full-x", {
        "app/app_server.py": b"print(1)",   # 真实包布局：app/ 下是入口
        "start.ps1": b"# start",
        "data/a.db": _db_bytes(tmp_path),
        "data/note.txt": b"hi",
    })
    env = _env(tmp_path)
    doc = B.drill(str(tar), environ=env)
    assert doc["ok"] is True
    assert doc["checked"] == 4 and doc["mismatch"] == 0 and doc["missing"] == 0
    assert doc["sqlite"] and all(s["ok"] for s in doc["sqlite"]), "sqlite quick_check 应通过"
    assert (dest / "drill.json").is_file(), "演练结果要落盘（status().last_drill）"
    assert B.status(env)["last_drill"]["ok"] is True


def test_演练_校验不一致判失败(tmp_path):
    dest = tmp_path / "bk"
    dest.mkdir()
    tar = _make_pack(dest, "full-x", {
        "app_server.py": b"print(1)", "start.ps1": b"", "data/a.txt": b"hi",
    }, bad_checksum=True)
    doc = B.drill(str(tar), environ=_env(tmp_path))
    assert doc["ok"] is False and doc["mismatch"] >= 1


def test_演练_sqlite坏库判失败(tmp_path):
    dest = tmp_path / "bk"
    dest.mkdir()
    tar = _make_pack(dest, "full-x", {
        "app_server.py": b"print(1)", "start.ps1": b"",
        "data/bad.db": b"not a database",
    })
    doc = B.drill(str(tar), environ=_env(tmp_path))
    assert doc["ok"] is False
    assert doc["sqlite"] and doc["sqlite"][0]["ok"] is False


def test_演练_拒绝路径穿越成员(tmp_path):
    dest = tmp_path / "bk"
    dest.mkdir()
    tar = dest / "evil.tar.gz"
    with tarfile.open(tar, "w:gz") as tf:
        info = tarfile.TarInfo("../evil.txt")
        data = b"x"
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    doc = B.drill(str(tar), environ=_env(tmp_path))
    assert doc["ok"] is False
    assert any("解包失败" in e for e in doc["errors"])


def test_演练_产物不存在与缺入口(tmp_path):
    env = _env(tmp_path)
    doc = B.drill(str(tmp_path / "nope.tar.gz"), environ=env)
    assert doc["ok"] is False and "不存在" in doc["errors"][0]

    dest = tmp_path / "bk"
    dest.mkdir(exist_ok=True)
    tar = _make_pack(dest, "full-x", {"start.ps1": b"", "data/a.txt": b"x"})
    doc2 = B.drill(str(tar), environ=env)
    assert doc2["ok"] is False and "app_server.py" in " ".join(doc2["errors"])


# ── 调度 ──────────────────────────────────────────────────
class _Scheduler:
    def __init__(self):
        self.tasks = []

    def add_cron_task(self, **kw):
        self.tasks.append(kw)


def test_调度默认关闭也注册_触发时跳过(tmp_path):
    """2026-12-07 改口径：关闭时**也注册**（触发时再读开关）。

    否则开关中心把 ENABLED 打开后要等下次重启才生效，而 status 里 enabled 已是 true
    （"说开着，其实没任务"）。关着的那天只写一行日志，零 token。
    """
    sch = _Scheduler()
    doc = B.register_scheduler(sch, environ=_env(tmp_path))
    assert doc["status"] == "scheduled" and doc["enabled"] is False
    assert len(sch.tasks) == 1, "关闭状态也必须留一个任务（打开后当天就能生效）"
    assert sch.tasks[0]["func"]()["status"] == "skipped"


def test_调度关闭后触发也不跑备份(tmp_path, monkeypatch):
    env = _env(tmp_path)
    env.update({"CP_TAKEAWAY_BACKUP_ENABLED": "true", "CP_TAKEAWAY_BACKUP_AT": "04:05"})
    called = []
    monkeypatch.setattr(B, "run", lambda **kw: called.append(1) or {"status": "success"})
    sch = _Scheduler()
    B.register_scheduler(sch, environ=env)
    tick = sch.tasks[0]["func"]
    env["CP_TAKEAWAY_BACKUP_ENABLED"] = "false"
    out = tick()
    assert out["status"] == "skipped"
    assert not called, "关闭后触发不得真的去构建"


def test_调度开启后按配置注册(tmp_path):
    env = _env(tmp_path)
    env.update({"CP_TAKEAWAY_BACKUP_ENABLED": "true", "CP_TAKEAWAY_BACKUP_AT": "04:05"})
    sch = _Scheduler()
    doc = B.register_scheduler(sch, environ=env)
    assert doc["status"] == "scheduled"
    task = sch.tasks[0]
    assert task["hour"] == 4 and task["minute"] == 5
    assert task["zero_token"] is True
    assert task["name"] == B.TASK_NAME


# ── 每月恢复演练（2026-12-07）─────────────────────────────
_FIXED_DRILL_DAY = 15  # 固定“今天”为月中：合法范围 1..28，不能拿真实 29–31 日当演练日


def _drill_env(tmp_path: Path, **kw) -> dict:
    env = _env(tmp_path)
    env.update({"CP_TAKEAWAY_BACKUP_ENABLED": "true"})
    env.update(kw)
    return env


def _today_day(env: dict, monkeypatch, day: int = _FIXED_DRILL_DAY) -> dict:
    """把演练日与“今天”固定为同一天（1..28 内，用例不依赖跑测试的真实日期）"""
    env["CP_TAKEAWAY_BACKUP_DRILL_DAY"] = str(day)
    fixed = datetime.now().astimezone().replace(day=day, hour=4, minute=30, second=0, microsecond=0)
    monkeypatch.setattr(B, "_now", lambda: fixed)
    return env


def test_演练配置默认与非法值(tmp_path):
    cfg = B.config(_env(tmp_path))
    assert cfg["drill_enabled"] is True, "每月演练默认开（只读现网、不启第二个服务）"
    assert cfg["drill_day"] == 1 and cfg["drill_at"] == "04:00"
    assert cfg["drill_hour"] == 4 and cfg["drill_minute"] == 0

    env = _env(tmp_path)
    env.update({"CP_TAKEAWAY_BACKUP_DRILL_DAY": "31",
                "CP_TAKEAWAY_BACKUP_DRILL_AT": "24:00"})
    cfg = B.config(env)
    assert cfg["valid"] is False
    assert "DRILL_DAY" in cfg["error"] and "DRILL_AT" in cfg["error"]


def test_演练默认开启且按配置注册(tmp_path):
    env = _drill_env(tmp_path, CP_TAKEAWAY_BACKUP_DRILL_DAY="5",
                     CP_TAKEAWAY_BACKUP_DRILL_AT="04:30")
    sch = _Scheduler()
    doc = B.register_drill_scheduler(sch, environ=env)
    assert doc["status"] == "scheduled" and doc["day"] == 5
    task = sch.tasks[0]
    assert task["name"] == B.DRILL_TASK_NAME
    assert task["hour"] == 4 and task["minute"] == 30
    assert task["zero_token"] is True


def test_演练关闭时不注册(tmp_path):
    env = _drill_env(tmp_path, CP_TAKEAWAY_BACKUP_DRILL_ENABLED="false")
    sch = _Scheduler()
    assert B.register_drill_scheduler(sch, environ=env)["status"] == "disabled"
    assert sch.tasks == []


def test_演练只在配置日真跑(tmp_path, monkeypatch):
    env = _today_day(_drill_env(tmp_path), monkeypatch)
    dest = B.profile_dir(env)
    dest.mkdir(parents=True)
    _make_pack(dest, "full-20261206-010203",
               {"app_server.py": b"print(1)", "start.ps1": b""})
    calls = []

    def _fake(art, **kw):
        calls.append(art)
        return {"ok": True, "files": 2, "checked": 2, "duration_s": 0.1}

    monkeypatch.setattr(B, "drill", _fake)
    sch = _Scheduler()
    B.register_drill_scheduler(sch, environ=env)
    tick = sch.tasks[0]["func"]
    out = tick()
    assert out["status"] == "success" and calls, "配置日必须真的演练（对最近一次产物）"

    env["CP_TAKEAWAY_BACKUP_DRILL_DAY"] = str(_FIXED_DRILL_DAY % 28 + 1)
    out2 = tick()
    assert out2["status"] == "skipped" and len(calls) == 1, "非配置日不许再演练"


def test_演练没有产物就跳过(tmp_path, monkeypatch):
    env = _today_day(_drill_env(tmp_path), monkeypatch)
    monkeypatch.setattr(B, "drill", lambda *a, **k: pytest.fail("没有产物不该演练"))
    sch = _Scheduler()
    B.register_drill_scheduler(sch, environ=env)
    out = sch.tasks[0]["func"]()
    assert out["status"] == "skipped" and "artifact" in out["reason"]


def test_演练_备份在跑时让路(tmp_path, monkeypatch):
    env = _today_day(_drill_env(tmp_path), monkeypatch)
    dest = B.profile_dir(env)
    dest.mkdir(parents=True)
    _make_pack(dest, "full-20261206-010203", {"app_server.py": b"", "start.ps1": b""})
    B.lock_path(env).write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")
    monkeypatch.setattr(B, "drill", lambda *a, **k: pytest.fail("备份在跑不该演练"))
    sch = _Scheduler()
    B.register_drill_scheduler(sch, environ=env)
    out = sch.tasks[0]["func"]()
    assert out["status"] == "skipped" and out["reason"] == "backup running"


def test_演练失败抛_BackupError(tmp_path, monkeypatch):
    env = _today_day(_drill_env(tmp_path), monkeypatch)
    dest = B.profile_dir(env)
    dest.mkdir(parents=True)
    _make_pack(dest, "full-20261206-010203", {"app_server.py": b"", "start.ps1": b""})
    monkeypatch.setattr(B, "drill", lambda *a, **k: {"ok": False, "errors": ["mismatch=1"]})
    sch = _Scheduler()
    B.register_drill_scheduler(sch, environ=env)
    with pytest.raises(B.BackupError) as exc:
        sch.tasks[0]["func"]()
    assert "恢复演练失败" in str(exc.value)
