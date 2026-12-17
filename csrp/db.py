"""SQLite storage. One file (data/csrp.db), no extra packages: queries run in a worker thread."""
from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from pathlib import Path
from typing import Any, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS economy (
    user_id INTEGER PRIMARY KEY, wallet INTEGER NOT NULL DEFAULT 0, bank INTEGER NOT NULL DEFAULT 0,
    last_daily REAL DEFAULT 0, last_work REAL DEFAULT 0, last_crime REAL DEFAULT 0, last_rob REAL DEFAULT 0,
    last_weekly REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS crypto_prices (symbol TEXT PRIMARY KEY, price REAL NOT NULL, updated_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS crypto_history (symbol TEXT NOT NULL, ts REAL NOT NULL, price REAL NOT NULL);
CREATE INDEX IF NOT EXISTS ix_crypto_history ON crypto_history(symbol, ts);
CREATE TABLE IF NOT EXISTS holdings (user_id INTEGER NOT NULL, symbol TEXT NOT NULL, amount REAL NOT NULL DEFAULT 0,
    spent INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (user_id, symbol));

CREATE TABLE IF NOT EXISTS levels (user_id INTEGER PRIMARY KEY, xp INTEGER NOT NULL DEFAULT 0, level INTEGER NOT NULL DEFAULT 0,
    messages INTEGER NOT NULL DEFAULT 0, last_xp_at REAL DEFAULT 0);

CREATE TABLE IF NOT EXISTS challenge (user_id INTEGER PRIMARY KEY, count INTEGER NOT NULL DEFAULT 0,
    prize_index INTEGER NOT NULL DEFAULT 0, last_at REAL DEFAULT 0, last_text TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS challenge_msgs (message_id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS challenge_winners (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, prize TEXT, at REAL);

CREATE TABLE IF NOT EXISTS tickets (id INTEGER PRIMARY KEY AUTOINCREMENT, channel_id INTEGER, user_id INTEGER, category TEXT,
    status TEXT DEFAULT 'open', claimed_by INTEGER, created_at REAL, closed_at REAL, closed_by INTEGER, reason TEXT);

CREATE TABLE IF NOT EXISTS applications (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, form TEXT, answers TEXT,
    status TEXT DEFAULT 'pending', reviewer_id INTEGER, reason TEXT, created_at REAL, reviewed_at REAL,
    message_id INTEGER, channel_id INTEGER);

CREATE TABLE IF NOT EXISTS verifications (user_id INTEGER PRIMARY KEY, roblox_id INTEGER, roblox_name TEXT, verified_at REAL);

CREATE TABLE IF NOT EXISTS sessions_log (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, by_id INTEGER, at REAL, note TEXT);

CREATE TABLE IF NOT EXISTS incidents (id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT, nature TEXT, category TEXT,
    location TEXT, description TEXT, caller TEXT, caller_id INTEGER, priority TEXT, kinds TEXT, status TEXT DEFAULT 'pending',
    erlc_key TEXT UNIQUE, message_id INTEGER, created_by INTEGER, created_at REAL, closed_at REAL, closed_by INTEGER,
    notes TEXT DEFAULT '[]');
CREATE TABLE IF NOT EXISTS units (user_id INTEGER PRIMARY KEY, callsign TEXT, department TEXT, status TEXT DEFAULT '10-7',
    incident_id INTEGER, updated_at REAL);
CREATE TABLE IF NOT EXISTS bolos (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, subject TEXT, reason TEXT, plate TEXT,
    by_id INTEGER, active INTEGER DEFAULT 1, created_at REAL, message_id INTEGER);

CREATE TABLE IF NOT EXISTS warnings (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, mod_id INTEGER, reason TEXT, at REAL);
CREATE TABLE IF NOT EXISTS records (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, player TEXT, details TEXT, amount INTEGER,
    officer_id INTEGER, at REAL, paid INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS ix_records_player ON records(player COLLATE NOCASE);
CREATE TABLE IF NOT EXISTS vehicles (plate TEXT PRIMARY KEY COLLATE NOCASE, owner_id INTEGER, model TEXT, color TEXT,
    stolen INTEGER DEFAULT 0, registered_at REAL);
CREATE TABLE IF NOT EXISTS infractions (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, kind TEXT, reason TEXT, by_id INTEGER,
    at REAL, active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS staff_changes (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, kind TEXT, role_id INTEGER,
    reason TEXT, by_id INTEGER, at REAL);
CREATE TABLE IF NOT EXISTS loa (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, start REAL, end REAL, reason TEXT,
    status TEXT DEFAULT 'pending', reviewer_id INTEGER, message_id INTEGER, channel_id INTEGER);
CREATE TABLE IF NOT EXISTS giveaways (id INTEGER PRIMARY KEY AUTOINCREMENT, prize TEXT, winners INTEGER, ends_at REAL, host_id INTEGER,
    channel_id INTEGER, message_id INTEGER, entrants TEXT DEFAULT '[]', ended INTEGER DEFAULT 0, winner_ids TEXT DEFAULT '[]',
    requirement_role INTEGER);
CREATE TABLE IF NOT EXISTS suggestions (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, text TEXT, up TEXT DEFAULT '[]',
    down TEXT DEFAULT '[]', status TEXT DEFAULT 'open', reviewer_id INTEGER, reason TEXT, channel_id INTEGER, message_id INTEGER,
    at REAL);

CREATE TABLE IF NOT EXISTS shifts (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, start REAL, end REAL,
    break_s REAL DEFAULT 0, break_start REAL);
"""


# Columns added after the first release: (table, column, type). Added automatically to older databases.
MIGRATIONS = [
    ("tickets", "urgency", "TEXT DEFAULT 'normal'"),
    ("tickets", "subject", "TEXT"),
    ("tickets", "fields", "TEXT DEFAULT '{}'"),
    ("tickets", "rating", "INTEGER"),
    ("tickets", "message_id", "INTEGER"),
    ("tickets", "close_requested_by", "INTEGER"),
]
EXTRA_TABLES = """
CREATE TABLE IF NOT EXISTS inventory (user_id INTEGER NOT NULL, item TEXT NOT NULL, qty INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, item));
CREATE TABLE IF NOT EXISTS life (user_id INTEGER PRIMARY KEY, job TEXT, shifts INTEGER DEFAULT 0, energy INTEGER DEFAULT 100,
    energy_at REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS crews (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE COLLATE NOCASE, tag TEXT, owner_id INTEGER,
    bank INTEGER NOT NULL DEFAULT 0, wins INTEGER NOT NULL DEFAULT 0, heists INTEGER NOT NULL DEFAULT 0, created_at REAL);
CREATE TABLE IF NOT EXISTS crew_members (user_id INTEGER PRIMARY KEY, crew_id INTEGER NOT NULL, joined_at REAL);
CREATE TABLE IF NOT EXISTS market_listings (id INTEGER PRIMARY KEY AUTOINCREMENT, seller_id INTEGER NOT NULL, item TEXT NOT NULL,
    qty INTEGER NOT NULL, price INTEGER NOT NULL, created_at REAL);
CREATE TABLE IF NOT EXISTS mod_cases (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, mod_id INTEGER, action TEXT,
    reason TEXT, duration INTEGER, at REAL);
CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, description TEXT, location TEXT,
    host_id INTEGER, starts REAL, channel_id INTEGER, message_id INTEGER, status TEXT DEFAULT 'scheduled', reminded INTEGER DEFAULT 0,
    discord_event_id INTEGER, image_url TEXT, created REAL);
CREATE TABLE IF NOT EXISTS event_rsvps (event_id INTEGER, user_id INTEGER, status TEXT, PRIMARY KEY (event_id, user_id));
CREATE TABLE IF NOT EXISTS appeals (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, case_id INTEGER, answers TEXT,
    status TEXT DEFAULT 'pending', reviewer_id INTEGER, note TEXT, created REAL, decided REAL, message_id INTEGER);
CREATE TABLE IF NOT EXISTS trainings (id INTEGER PRIMARY KEY AUTOINCREMENT, department TEXT, title TEXT, starts REAL,
    host_id INTEGER, channel_id INTEGER, message_id INTEGER, status TEXT DEFAULT 'scheduled', reminded INTEGER DEFAULT 0, notes TEXT);
CREATE TABLE IF NOT EXISTS training_signups (training_id INTEGER, user_id INTEGER, PRIMARY KEY (training_id, user_id));
CREATE TABLE IF NOT EXISTS training_results (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, department TEXT,
    passed INTEGER, by_id INTEGER, note TEXT, at REAL);
CREATE TABLE IF NOT EXISTS birthdays (user_id INTEGER PRIMARY KEY, month INTEGER, day INTEGER, last_wished INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS strikes (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, by_id INTEGER, reason TEXT, at REAL,
    active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS activity (hour INTEGER PRIMARY KEY, messages INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS detections (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, player TEXT, roblox_id INTEGER,
    details TEXT, at REAL, handled_by INTEGER);
CREATE TABLE IF NOT EXISTS session_schedule (id INTEGER PRIMARY KEY AUTOINCREMENT, starts REAL, host_id INTEGER, note TEXT,
    status TEXT DEFAULT 'scheduled', reminded INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS schedule_rsvps (schedule_id INTEGER, user_id INTEGER, PRIMARY KEY (schedule_id, user_id));
CREATE TABLE IF NOT EXISTS invites (user_id INTEGER PRIMARY KEY, inviter_id INTEGER, code TEXT, at REAL, left_at REAL);
CREATE TABLE IF NOT EXISTS id_cards (user_id INTEGER PRIMARY KEY, first TEXT, last TEXT, dob TEXT, sex TEXT, height TEXT,
    address TEXT, license TEXT, number TEXT, created REAL);
CREATE TABLE IF NOT EXISTS warrants (id INTEGER PRIMARY KEY AUTOINCREMENT, suspect TEXT, charges TEXT, details TEXT, issued_by INTEGER,
    status TEXT DEFAULT 'active', at REAL, closed_by INTEGER, closed_at REAL);
CREATE TABLE IF NOT EXISTS court_cases (id INTEGER PRIMARY KEY AUTOINCREMENT, defendant TEXT, defendant_id INTEGER, charges TEXT,
    filed_by INTEGER, judge_id INTEGER, status TEXT DEFAULT 'open', verdict TEXT, sentence TEXT, hearing REAL, created REAL,
    closed REAL, message_id INTEGER);
CREATE TABLE IF NOT EXISTS businesses (id INTEGER PRIMARY KEY AUTOINCREMENT, owner_id INTEGER, name TEXT, kind TEXT, description TEXT,
    employees TEXT DEFAULT '[]', created REAL, last_payout REAL DEFAULT 0, earned INTEGER DEFAULT 0, level INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS callsigns (callsign TEXT PRIMARY KEY COLLATE NOCASE, user_id INTEGER, department TEXT, at REAL);
CREATE TABLE IF NOT EXISTS partnerships (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, server_name TEXT, invite TEXT,
    members INTEGER, description TEXT, extra TEXT, status TEXT DEFAULT 'pending', reviewer_id INTEGER, note TEXT,
    created REAL, decided REAL, review_message_id INTEGER);
"""


class Database:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        self.conn.executescript(EXTRA_TABLES)
        for table, column, kind in MIGRATIONS:
            have = {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}
            if column not in have:
                self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
        self._lock = asyncio.Lock()

    # ---------------------------------------------------------------- raw
    def _run(self, sql: str, params: tuple, mode: str):
        cur = self.conn.execute(sql, params)
        if mode == "one":
            row = cur.fetchone()
            return dict(row) if row else None
        if mode == "all":
            return [dict(r) for r in cur.fetchall()]
        return cur.lastrowid

    async def _go(self, sql: str, params: tuple, mode: str):
        async with self._lock:
            return await asyncio.to_thread(self._run, sql, params, mode)

    async def execute(self, sql: str, params: tuple = ()) -> int:
        return await self._go(sql, params, "exec")

    async def one(self, sql: str, params: tuple = ()) -> Optional[dict]:
        return await self._go(sql, params, "one")

    async def all(self, sql: str, params: tuple = ()) -> list[dict]:
        return await self._go(sql, params, "all")

    async def transaction(self, fn):
        """Run fn(conn) atomically in the worker thread (used for money moves)."""
        def work():
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                out = fn(self.conn)
                self.conn.execute("COMMIT")
                return out
            except Exception:
                self.conn.execute("ROLLBACK")
                raise
        async with self._lock:
            return await asyncio.to_thread(work)

    # ---------------------------------------------------------------- key/value (channels, roles, panel ids...)
    async def get(self, key: str, default: Any = None) -> Any:
        row = await self.one("SELECT value FROM kv WHERE key = ?", (key,))
        return json.loads(row["value"]) if row else default

    async def set(self, key: str, value: Any) -> None:
        await self.execute("INSERT INTO kv(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                           (key, json.dumps(value)))

    async def delete(self, key: str) -> None:
        await self.execute("DELETE FROM kv WHERE key = ?", (key,))


def now() -> float:
    return time.time()
