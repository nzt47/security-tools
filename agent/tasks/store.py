"""会话任务台账的 SQLite 存储层（Phase 0）。

单文件 data/tasks.db：task_events 为唯一事实源，tasks/steps/deps 为同事务投影，
commands 表按 cmd_id 去重重放。全部用标准库 sqlite3；不引入外部依赖。
"""
from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from typing import Any, Dict, List, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
  task_id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL,
  turn_id TEXT NOT NULL,
  parent_task_id TEXT NOT NULL DEFAULT '',
  root_task_id TEXT NOT NULL,
  retry_of TEXT NOT NULL DEFAULT '',
  goal_id TEXT NOT NULL DEFAULT '',
  kind TEXT NOT NULL,
  title TEXT NOT NULL DEFAULT '',
  prompt_preview TEXT NOT NULL DEFAULT '',
  input_hash TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL,
  block_reason TEXT NOT NULL DEFAULT '',
  block_detail TEXT NOT NULL DEFAULT '',
  waiting_on TEXT NOT NULL DEFAULT '[]',
  current_step_id TEXT NOT NULL DEFAULT '',
  version INTEGER NOT NULL DEFAULT 1,
  resume_count INTEGER NOT NULL DEFAULT 0,
  unresolved_failures INTEGER NOT NULL DEFAULT 0,
  warnings INTEGER NOT NULL DEFAULT 0,
  result_summary TEXT NOT NULL DEFAULT '',
  error_code TEXT NOT NULL DEFAULT '',
  error_message TEXT NOT NULL DEFAULT '',
  trace_id TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  started_at TEXT NOT NULL DEFAULT '',
  ended_at TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL,
  heartbeat_at TEXT NOT NULL DEFAULT '',
  deadline_at TEXT NOT NULL DEFAULT '',
  cancel_requested_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status, updated_at);
CREATE INDEX IF NOT EXISTS idx_tasks_session ON tasks(session_id, created_at);
CREATE INDEX IF NOT EXISTS idx_tasks_parent ON tasks(parent_task_id);

CREATE TABLE IF NOT EXISTS steps (
  task_id TEXT NOT NULL,
  step_id TEXT NOT NULL,
  seq INTEGER NOT NULL,
  kind TEXT NOT NULL,
  name TEXT NOT NULL,
  status TEXT NOT NULL,
  attempt INTEGER NOT NULL DEFAULT 1,
  step_key TEXT NOT NULL DEFAULT '',
  input_hash TEXT NOT NULL DEFAULT '',
  output_hash TEXT NOT NULL DEFAULT '',
  input_preview TEXT NOT NULL DEFAULT '',
  output_preview TEXT NOT NULL DEFAULT '',
  error_code TEXT NOT NULL DEFAULT '',
  error_message TEXT NOT NULL DEFAULT '',
  error_class TEXT NOT NULL DEFAULT '',
  trace_id TEXT NOT NULL DEFAULT '',
  parent_step_id TEXT NOT NULL DEFAULT '',
  checkpoint_id TEXT NOT NULL DEFAULT '',
  idempotency_key TEXT NOT NULL DEFAULT '',
  resolved_by TEXT NOT NULL DEFAULT '',
  started_at TEXT NOT NULL DEFAULT '',
  ended_at TEXT NOT NULL DEFAULT '',
  duration_ms INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (task_id, step_id)
);
CREATE INDEX IF NOT EXISTS idx_steps_task ON steps(task_id, seq);
CREATE INDEX IF NOT EXISTS idx_steps_fail ON steps(task_id, status, step_key);

CREATE TABLE IF NOT EXISTS task_events (
  global_seq INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id TEXT NOT NULL,
  seq INTEGER NOT NULL,
  type TEXT NOT NULL,
  at TEXT NOT NULL,
  actor TEXT NOT NULL,
  from_status TEXT NOT NULL DEFAULT '',
  to_status TEXT NOT NULL DEFAULT '',
  payload TEXT NOT NULL DEFAULT '{}',
  UNIQUE(task_id, seq)
);
CREATE INDEX IF NOT EXISTS idx_events_task ON task_events(task_id, seq);

CREATE TABLE IF NOT EXISTS commands (
  cmd_id TEXT PRIMARY KEY,
  task_id TEXT NOT NULL,
  result TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS deps (
  task_id TEXT NOT NULL,
  depends_on TEXT NOT NULL,
  on_failure TEXT NOT NULL DEFAULT 'fail_parent',
  PRIMARY KEY (task_id, depends_on)
);
CREATE INDEX IF NOT EXISTS idx_deps_dep ON deps(depends_on);
"""

TABLES = ("tasks", "steps", "task_events", "commands", "deps")


class StoreUnavailable(RuntimeError):
    """任务库不可用（打开失败/损坏/写失败）；调用方按 fail-soft 口径处理。"""


class TaskStore:
    def __init__(self, path: str):
        self.path = str(path)
        self._schema_ready = False

    def _connect(self) -> sqlite3.Connection:
        directory = os.path.dirname(os.path.abspath(self.path))
        try:
            os.makedirs(directory, exist_ok=True)
        except OSError as exc:
            raise StoreUnavailable("任务库目录不可写：%s" % exc) from exc
        try:
            conn = sqlite3.connect(self.path, timeout=5.0, isolation_level=None)
        except sqlite3.Error as exc:
            raise StoreUnavailable("任务库打开失败：%s" % exc) from exc
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute("PRAGMA synchronous=FULL")
        except sqlite3.Error:
            pass
        return conn

    def init_schema(self) -> None:
        if self._schema_ready and os.path.exists(self.path):
            return
        conn = self._connect()
        try:
            try:
                conn.execute("PRAGMA journal_mode=WAL")
            except sqlite3.Error:
                pass
            conn.executescript(SCHEMA)
            self._schema_ready = True
        except sqlite3.Error as exc:
            raise StoreUnavailable("任务库初始化失败：%s" % exc) from exc
        finally:
            conn.close()

    @contextmanager
    def write_tx(self):
        if not self._schema_ready:
            self.init_schema()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except sqlite3.Error as exc:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise StoreUnavailable("任务库写入失败：%s" % exc) from exc
        except BaseException:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()

    @contextmanager
    def read(self):
        if not self._schema_ready:
            self.init_schema()
        conn = self._connect()
        try:
            yield conn
        finally:
            conn.close()

    def integrity_ok(self) -> bool:
        try:
            with self.read() as conn:
                row = conn.execute("PRAGMA integrity_check").fetchone()
                return bool(row) and str(row[0]).lower() == "ok"
        except Exception:  # noqa: BLE001
            return False


def rows_to_dicts(rows) -> List[Dict[str, Any]]:
    return [dict(r) for r in rows]


def fetch_task(conn: sqlite3.Connection, task_id: str) -> Optional[Dict[str, Any]]:
    row = conn.execute("SELECT * FROM tasks WHERE task_id=?", (str(task_id or ""),)).fetchone()
    return dict(row) if row else None


def fetch_steps(conn: sqlite3.Connection, task_id: str) -> List[Dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM steps WHERE task_id=? ORDER BY seq ASC, step_id ASC", (str(task_id or ""),)
    ).fetchall()
    return rows_to_dicts(rows)


def fetch_step(conn: sqlite3.Connection, task_id: str, step_id: str) -> Optional[Dict[str, Any]]:
    row = conn.execute(
        "SELECT * FROM steps WHERE task_id=? AND step_id=?", (str(task_id or ""), str(step_id or ""))
    ).fetchone()
    return dict(row) if row else None


def next_event_seq(conn: sqlite3.Connection, task_id: str) -> int:
    row = conn.execute(
        "SELECT COALESCE(MAX(seq), 0) AS m FROM task_events WHERE task_id=?", (str(task_id or ""),)
    ).fetchone()
    return int(row["m"] if row else 0) + 1


def fetch_events(conn: sqlite3.Connection, task_id: str, after_seq: int = 0, limit: int = 200) -> List[Dict[str, Any]]:
    lim = max(1, min(int(limit or 200), 1000))
    rows = conn.execute(
        "SELECT * FROM task_events WHERE task_id=? AND seq>? ORDER BY seq ASC LIMIT ?",
        (str(task_id or ""), int(after_seq or 0), lim),
    ).fetchall()
    return rows_to_dicts(rows)
