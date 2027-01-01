"""SQLite storage (WAL). One small file, easy to back up; no separate database server needed."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS secrets(k TEXT PRIMARY KEY, v BLOB NOT NULL, updated REAL);
CREATE TABLE IF NOT EXISTS devices(id INTEGER PRIMARY KEY, name TEXT, token_hash TEXT UNIQUE, created REAL, last_seen REAL,
  revoked INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS trades(
  id INTEGER PRIMARY KEY, client_id TEXT UNIQUE NOT NULL, venue TEXT NOT NULL, broker_id TEXT, symbol TEXT, tf TEXT,
  strategy TEXT, side TEXT, status TEXT NOT NULL,         -- sending | open | closed | rejected
  init_volume REAL, volume REAL, signal_price REAL, entry REAL, init_sl REAL, sl REAL, tp REAL, exit REAL,
  risk_money REAL, pnl REAL, commission REAL DEFAULT 0, swap REAL DEFAULT 0, r REAL,
  be_done INTEGER DEFAULT 0, partial_done INTEGER DEFAULT 0, strength INTEGER, regime TEXT, reasons TEXT,
  exit_reason TEXT, created REAL, open_ts REAL, close_ts REAL, error TEXT);
CREATE INDEX IF NOT EXISTS trades_status ON trades(venue, status);
CREATE TABLE IF NOT EXISTS signals(
  id INTEGER PRIMARY KEY, ts REAL, venue TEXT, symbol TEXT, tf TEXT, strategy TEXT, side TEXT, strength INTEGER,
  price REAL, sl REAL, tp REAL, atr REAL, bar_ts INTEGER, regime TEXT, reasons TEXT,
  status TEXT,                                            -- pending | taken | skipped | rejected | expired
  note_ar TEXT DEFAULT '', note_en TEXT DEFAULT '', expires REAL,
  UNIQUE(venue, symbol, tf, strategy, side, bar_ts));
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, ts REAL, level TEXT, kind TEXT, ar TEXT, en TEXT,
  body_ar TEXT, body_en TEXT, data TEXT);
CREATE TABLE IF NOT EXISTS equity(ts REAL, venue TEXT, balance REAL, equity REAL);
CREATE INDEX IF NOT EXISTS equity_i ON equity(venue, ts);
CREATE TABLE IF NOT EXISTS backtests(id INTEGER PRIMARY KEY, ts REAL, status TEXT, symbol TEXT, tf TEXT, strategy TEXT,
  params TEXT, feed TEXT, passed INTEGER DEFAULT 0, result TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS proposals(id INTEGER PRIMARY KEY, ts REAL, key TEXT, strategy TEXT, ar TEXT, en TEXT, patch TEXT,
  status TEXT DEFAULT 'open');
"""


class DB:
    def __init__(self, path: str | Path):
        self._c = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._c.row_factory = sqlite3.Row
        self._l = threading.RLock()
        self._c.execute("PRAGMA journal_mode=WAL")
        self._c.execute("PRAGMA synchronous=FULL")   # orders must survive a power cut
        self._c.executescript(SCHEMA)

    def run(self, sql: str, *a) -> sqlite3.Cursor:
        with self._l:
            return self._c.execute(sql, a)

    def all(self, sql: str, *a) -> list[dict]:
        with self._l:
            return [dict(r) for r in self._c.execute(sql, a).fetchall()]

    def one(self, sql: str, *a) -> dict | None:
        r = self.all(sql, *a)
        return r[0] if r else None

    def insert(self, table: str, **kw) -> int:
        cols = ",".join(kw)
        return self.run(f"INSERT INTO {table}({cols}) VALUES({','.join('?' * len(kw))})", *kw.values()).lastrowid

    def update(self, table: str, id_: int, **kw) -> None:
        self.run(f"UPDATE {table} SET {','.join(f'{k}=?' for k in kw)} WHERE id=?", *kw.values(), id_)

    def get(self, k: str, default=None):
        r = self.one("SELECT v FROM kv WHERE k=?", k)
        return json.loads(r["v"]) if r else default

    def set(self, k: str, v) -> None:
        self.run("INSERT INTO kv VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", k, json.dumps(v, ensure_ascii=False))

    def prune(self) -> None:
        """Keeps the file small on a little VPS. Trades are never deleted."""
        now = time.time()
        self.run("DELETE FROM equity WHERE ts<? AND CAST(ts/60 AS INT)%60!=0", now - 7 * 86400)
        self.run("DELETE FROM equity WHERE ts<?", now - 400 * 86400)
        self.run("DELETE FROM events WHERE ts<? AND kind NOT IN ('audit','order')", now - 60 * 86400)
        self.run("DELETE FROM signals WHERE ts<?", now - 90 * 86400)

    def close(self):
        self._c.close()
