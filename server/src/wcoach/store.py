"""SQLite persistence. One connection guarded by a lock; schema created on start-up.

Times are stored as UTC ISO-8601 strings. Essay text lives here only, never in logs.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS topics (
    id TEXT PRIMARY KEY, genre TEXT NOT NULL, title TEXT NOT NULL, prompt TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'bank', active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE TABLE IF NOT EXISTS essays (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    topic_id TEXT NOT NULL, genre TEXT NOT NULL, title TEXT NOT NULL, prompt TEXT NOT NULL,
    local_date TEXT NOT NULL, week_start TEXT NOT NULL,
    timer_min INTEGER NOT NULL, started_at TEXT NOT NULL, deadline_at TEXT NOT NULL,
    submitted_at TEXT, submit_kind TEXT,
    status TEXT NOT NULL,
    draft_text TEXT NOT NULL DEFAULT '', draft_rev INTEGER NOT NULL DEFAULT 0,
    revision_text TEXT, revision_rev INTEGER NOT NULL DEFAULT 0, revision_submitted_at TEXT,
    error TEXT
);
CREATE INDEX IF NOT EXISTS essays_week ON essays(week_start);
CREATE TABLE IF NOT EXISTS essay_minutes (
    essay_id INTEGER NOT NULL, phase TEXT NOT NULL, minute INTEGER NOT NULL,
    words INTEGER NOT NULL, paste_attempts INTEGER NOT NULL, paste_chars INTEGER NOT NULL,
    PRIMARY KEY (essay_id, phase, minute)
);
CREATE TABLE IF NOT EXISTS assessments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    essay_id INTEGER NOT NULL, version TEXT NOT NULL,
    model TEXT NOT NULL, prompt_version TEXT NOT NULL, rubric_version TEXT NOT NULL,
    result_json TEXT NOT NULL, score INTEGER, max_assessed INTEGER, max_full INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (essay_id, version)
);
CREATE TABLE IF NOT EXISTS exercises (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    essay_id INTEGER NOT NULL, seq INTEGER NOT NULL,
    skill TEXT NOT NULL, kind TEXT NOT NULL, quote TEXT NOT NULL, why TEXT NOT NULL,
    status TEXT NOT NULL, hint_level INTEGER NOT NULL DEFAULT 0,
    attempts INTEGER NOT NULL DEFAULT 0, last_prompt TEXT NOT NULL DEFAULT '',
    UNIQUE (essay_id, seq)
);
CREATE TABLE IF NOT EXISTS attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    exercise_id INTEGER NOT NULL, n INTEGER NOT NULL, text TEXT NOT NULL,
    verdict TEXT NOT NULL, feedback TEXT NOT NULL, hint_level INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (exercise_id, n)
);
CREATE TABLE IF NOT EXISTS devices (
    id INTEGER PRIMARY KEY AUTOINCREMENT, token_hash TEXT NOT NULL UNIQUE,
    paired_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pair_codes (
    code TEXT PRIMARY KEY, expires_at TEXT NOT NULL, used INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS llm_usage (day TEXT PRIMARY KEY, calls INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS error_scans (
    essay_id INTEGER PRIMARY KEY, words INTEGER NOT NULL, has_speech INTEGER NOT NULL,
    model TEXT NOT NULL, prompt_version TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS essay_errors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    essay_id INTEGER NOT NULL, habit TEXT NOT NULL, quote TEXT NOT NULL, fix TEXT NOT NULL,
    start INTEGER NOT NULL, end INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS essay_errors_essay ON essay_errors(essay_id);
CREATE TABLE IF NOT EXISTS self_checks (
    essay_id INTEGER PRIMARY KEY, opened_at TEXT NOT NULL, text_before TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS essay_plans (
    essay_id INTEGER PRIMARY KEY, fields TEXT NOT NULL, saved_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS stars (
    id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, ref TEXT NOT NULL,
    n INTEGER NOT NULL, note TEXT NOT NULL, created_at TEXT NOT NULL,
    UNIQUE (kind, ref)
);
CREATE TABLE IF NOT EXISTS reward_cards (
    id INTEGER PRIMARY KEY AUTOINCREMENT, stars_at INTEGER NOT NULL, reward TEXT NOT NULL,
    created_at TEXT NOT NULL, sent_at TEXT
);
CREATE TABLE IF NOT EXISTS word_practice (
    word TEXT PRIMARY KEY, streak INTEGER NOT NULL DEFAULT 0, last_day TEXT,
    mastered_at TEXT
);
CREATE TABLE IF NOT EXISTS reader_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT, essay_id INTEGER, quote TEXT NOT NULL,
    comment TEXT NOT NULL, created_at TEXT NOT NULL, seen_at TEXT
);
"""

# Columns added after the first release; CREATE TABLE IF NOT EXISTS never alters a table.
ADDED_COLUMNS = {
    "essays": {
        # The longest text saved in each phase, in case the writing gets wiped.
        "draft_kept": "TEXT", "revision_kept": "TEXT",
    },
    "exercises": {
        "habit": "TEXT NOT NULL DEFAULT ''",
        "span_start": "INTEGER", "span_end": "INTEGER",  # place in essays.revision_text
        "targets": "TEXT NOT NULL DEFAULT '[]'",
        "passage": "TEXT NOT NULL DEFAULT ''",           # the child's words before editing
    },
    "self_checks": {"caught": "INTEGER"},  # slips the child fixed alone; NULL = not counted
}


class Store:
    def __init__(self, path: Path | str) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.path = str(path)
        self._db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys = ON")
        if self.path != ":memory:":
            self._db.execute("PRAGMA journal_mode = WAL")
        self._lock = threading.RLock()
        self._db.executescript(SCHEMA)
        for table, columns in ADDED_COLUMNS.items():
            have = {r["name"] for r in self._db.execute(f"PRAGMA table_info({table})")}
            for name, kind in columns.items():
                if name not in have:
                    self._db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")

    # ---- primitives -------------------------------------------------------------------

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        """A write transaction; nested calls join the outer one."""
        with self._lock:
            if self._db.in_transaction:
                yield self._db
                return
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield self._db
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    def one(self, sql: str, args: tuple = ()) -> sqlite3.Row | None:
        with self._lock:
            return self._db.execute(sql, args).fetchone()

    def all(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    def exec(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._db.execute(sql, args)

    @property
    def connection(self) -> sqlite3.Connection:
        return self._db

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ---- settings (JSON values) ---------------------------------------------------------

    def get_setting(self, key: str, default: Any = None) -> Any:
        row = self.one("SELECT value FROM settings WHERE key = ?", (key,))
        return default if row is None else json.loads(row["value"])

    def set_setting(self, key: str, value: Any) -> None:
        self.exec("INSERT INTO settings(key, value) VALUES(?, ?) "
                  "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                  (key, json.dumps(value, ensure_ascii=False)))
