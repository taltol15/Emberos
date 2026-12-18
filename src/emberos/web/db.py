"""SQLite storage for the management service (admin credential, sessions, settings, audit).

All writes are small and infrequent; WAL with synchronous=FULL keeps them
durable across power loss.
"""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
MAX_AUDIT_ROWS = 500

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS admin (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    password_hash TEXT NOT NULL,
    created REAL NOT NULL,
    updated REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    csrf TEXT NOT NULL,
    created REAL NOT NULL,
    last_seen REAL NOT NULL,
    expires REAL NOT NULL,
    user_agent TEXT
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    t REAL NOT NULL,
    event TEXT NOT NULL,
    detail TEXT
);
"""


class Database:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.conn = sqlite3.connect(str(path), isolation_level=None, check_same_thread=False, timeout=10)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=FULL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.executescript(_SCHEMA)
        row = self.conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
        if row is None:
            self.conn.execute("INSERT INTO meta VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
        elif int(row["value"]) > SCHEMA_VERSION:
            raise RuntimeError(f"database schema {row['value']} is newer than this release ({SCHEMA_VERSION})")

    def close(self) -> None:
        self.conn.close()

    # -- admin -------------------------------------------------------------

    def admin_hash(self) -> str | None:
        row = self.conn.execute("SELECT password_hash FROM admin WHERE id=1").fetchone()
        return str(row["password_hash"]) if row else None

    def set_admin_hash(self, password_hash: str) -> None:
        now = time.time()
        self.conn.execute(
            "INSERT INTO admin (id, password_hash, created, updated) VALUES (1, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET password_hash=excluded.password_hash, updated=excluded.updated",
            (password_hash, now, now),
        )

    def delete_admin(self) -> None:
        with self.conn:
            self.conn.execute("BEGIN")
            self.conn.execute("DELETE FROM admin")
            self.conn.execute("DELETE FROM sessions")

    # -- sessions ----------------------------------------------------------

    def create_session(self, token_hash: str, csrf: str, now: float, expires: float, user_agent: str | None) -> None:
        self.conn.execute(
            "INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?)",
            (token_hash, csrf, now, now, expires, (user_agent or "")[:200]),
        )

    def get_session(self, token_hash: str, now: float) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM sessions WHERE token_hash=? AND expires>?", (token_hash, now)).fetchone()
        return dict(row) if row else None

    def touch_session(self, token_hash: str, now: float, expires: float) -> None:
        self.conn.execute("UPDATE sessions SET last_seen=?, expires=? WHERE token_hash=?", (now, expires, token_hash))

    def delete_session(self, token_hash: str) -> None:
        self.conn.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash,))

    def delete_other_sessions(self, keep_token_hash: str | None) -> None:
        self.conn.execute("DELETE FROM sessions WHERE token_hash IS NOT ?", (keep_token_hash,))

    def purge_sessions(self, now: float) -> None:
        self.conn.execute("DELETE FROM sessions WHERE expires<=?", (now,))

    def session_count(self, now: float) -> int:
        return int(self.conn.execute("SELECT COUNT(*) FROM sessions WHERE expires>?", (now,)).fetchone()[0])

    # -- settings ----------------------------------------------------------

    def get_setting(self, key: str, default: Any = None) -> Any:
        row = self.conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        if row is None:
            return default
        try:
            return json.loads(row["value"])
        except ValueError:
            return default

    def set_setting(self, key: str, value: Any) -> None:
        self.conn.execute(
            "INSERT INTO settings VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value, ensure_ascii=False)),
        )

    # -- audit -------------------------------------------------------------

    def audit(self, event: str, detail: str | None = None) -> None:
        self.conn.execute("INSERT INTO audit (t, event, detail) VALUES (?, ?, ?)", (time.time(), event, detail))
        self.conn.execute(
            "DELETE FROM audit WHERE id <= (SELECT MAX(id) FROM audit) - ?",
            (MAX_AUDIT_ROWS,),
        )

    def audit_log(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT t, event, detail FROM audit ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
