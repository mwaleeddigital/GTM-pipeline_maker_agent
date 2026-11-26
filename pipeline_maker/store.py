"""SQLite store. One file holds the market data, the CRM tables, and the log of every run and skill call."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS companies (
  domain TEXT PRIMARY KEY, name TEXT, website TEXT, industry TEXT, hq TEXT, size_band TEXT,
  description TEXT, source TEXT, board_kind TEXT, board_token TEXT,
  icp_score INTEGER, tier TEXT, score_reasons TEXT, owner TEXT, routing_rule TEXT, crm_id TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS watchlist (domain TEXT PRIMARY KEY, added_at TEXT, reason TEXT);
CREATE TABLE IF NOT EXISTS signals (
  id INTEGER PRIMARY KEY, domain TEXT, type TEXT, detail TEXT, url TEXT, date TEXT,
  weight REAL, half_life REAL, points REAL, source TEXT, created_at TEXT, UNIQUE(domain, type, url));
CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY, domain TEXT, title TEXT, department TEXT, location TEXT, url TEXT,
  posted_at TEXT, category TEXT, pain INTEGER, source TEXT, UNIQUE(domain, url));
CREATE TABLE IF NOT EXISTS champions (
  id INTEGER PRIMARY KEY, name TEXT, email TEXT, title TEXT, old_company TEXT, new_company TEXT,
  new_domain TEXT, new_title TEXT, status TEXT, evidence TEXT, detected_at TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS leads (
  id INTEGER PRIMARY KEY, email TEXT UNIQUE, first_name TEXT, last_name TEXT, title TEXT, company TEXT,
  domain TEXT, source TEXT, raw TEXT, email_status TEXT, score INTEGER, tier TEXT, reasons TEXT,
  owner TEXT, routing_rule TEXT, merged_from INTEGER DEFAULT 0, created_at TEXT);
CREATE TABLE IF NOT EXISTS briefs (domain TEXT PRIMARY KEY, brief TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS sequences (
  id INTEGER PRIMARY KEY, domain TEXT, persona TEXT, angle TEXT, steps TEXT, checks TEXT,
  status TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS replies (
  id INTEGER PRIMARY KEY, lead_email TEXT, body TEXT, category TEXT, confidence REAL,
  next_step TEXT, draft TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS deals (
  id INTEGER PRIMARY KEY, domain TEXT, name TEXT, stage TEXT, amount REAL, owner TEXT,
  source TEXT, created_at TEXT, last_activity TEXT, closed_at TEXT, won INTEGER);
CREATE TABLE IF NOT EXISTS approvals (
  id INTEGER PRIMARY KEY, kind TEXT, ref TEXT, title TEXT, payload TEXT, status TEXT DEFAULT 'pending',
  run_id INTEGER, created_at TEXT, decided_at TEXT);
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY, workflow TEXT, trigger TEXT, inputs TEXT, status TEXT, mode TEXT,
  started TEXT, finished TEXT, summary TEXT, output TEXT, tokens_in INTEGER DEFAULT 0,
  tokens_out INTEGER DEFAULT 0, cost REAL DEFAULT 0, parent_run INTEGER);
CREATE TABLE IF NOT EXISTS steps (
  id INTEGER PRIMARY KEY, run_id INTEGER, idx INTEGER, skill TEXT, args TEXT, preview TEXT,
  ms INTEGER, mode TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
"""


def now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class Store:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)

    def query(self, sql: str, params: tuple | list = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def one(self, sql: str, params: tuple | list = ()) -> dict | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def execute(self, sql: str, params: tuple | list = ()) -> int:
        with self._lock:
            cur = self.conn.execute(sql, params)
            self.conn.commit()
            return cur.lastrowid

    def upsert(self, table: str, row: dict, key: str | tuple) -> None:
        """Insert, or update the given columns when the key already exists (other columns are kept)."""
        keys = (key,) if isinstance(key, str) else key
        row = {k: (json.dumps(v) if isinstance(v, (dict, list)) else v) for k, v in row.items()}
        cols = ", ".join(row)
        marks = ", ".join("?" for _ in row)
        updates = ", ".join(f"{c}=excluded.{c}" for c in row if c not in keys) or f"{keys[0]}=excluded.{keys[0]}"
        with self._lock:
            self.conn.execute(f"INSERT INTO {table} ({cols}) VALUES ({marks}) "
                              f"ON CONFLICT({', '.join(keys)}) DO UPDATE SET {updates}", list(row.values()))
            self.conn.commit()

    def insert(self, table: str, row: dict, ignore: bool = False) -> int:
        row = {k: (json.dumps(v) if isinstance(v, (dict, list)) else v) for k, v in row.items()}
        verb = "INSERT OR IGNORE" if ignore else "INSERT"
        return self.execute(f"{verb} INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' for _ in row)})",
                            list(row.values()))

    def get(self, k: str, default=None):
        r = self.one("SELECT v FROM kv WHERE k = ?", (k,))
        return json.loads(r["v"]) if r else default

    def set(self, k: str, v) -> None:
        self.upsert("kv", {"k": k, "v": json.dumps(v)}, "k")


def loads(v, default=None):
    if v in (None, ""):
        return default
    try:
        return json.loads(v)
    except (TypeError, ValueError):
        return default
