"""SQLite 儲存：原始資料、活動、來源連結、變更紀錄。"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

from .models import EventInfo, RawItem

SCHEMA = """
CREATE TABLE IF NOT EXISTS raw_items (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    url TEXT,
    title TEXT,
    content_hash TEXT,
    status TEXT NOT NULL,          -- skipped | pending | rejected | linked | error
    matched_ips TEXT,              -- JSON
    llm_result TEXT,               -- JSON
    event_id INTEGER,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_raw_status ON raw_items(status);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    event_type TEXT,
    ips TEXT,                      -- JSON list
    start_date TEXT,
    end_date TEXT,
    venue TEXT,
    city TEXT,
    organizer TEXT,
    ticket_info TEXT,
    has_merch TEXT,
    scale TEXT,
    score INTEGER,
    score_detail TEXT,             -- JSON
    first_seen TEXT NOT NULL,      -- 首次發現日期
    last_seen TEXT NOT NULL,
    notified_at TEXT               -- 首次通知時間；NULL = 尚未通知
);

CREATE TABLE IF NOT EXISTS event_sources (
    event_id INTEGER NOT NULL,
    source TEXT NOT NULL,
    url TEXT NOT NULL,
    title TEXT,
    seen_at TEXT NOT NULL,
    UNIQUE(event_id, url)
);

CREATE TABLE IF NOT EXISTS changes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id INTEGER NOT NULL,
    field TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT,
    detected_at TEXT NOT NULL,
    notified INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    summary TEXT                   -- JSON
);
"""


def content_hash(item: RawItem) -> str:
    payload = json.dumps([item.title, item.summary, item.structured], ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]


class Store:
    def __init__(self, path: Path | str):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path))
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def close(self):
        self.db.commit()
        self.db.close()

    def commit(self):
        self.db.commit()

    # ── raw items ──
    def get_raw(self, item_id: str) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM raw_items WHERE id=?", (item_id,)).fetchone()

    def upsert_raw(self, item: RawItem, status: str, now: str, matched_ips: list[str] | None = None):
        h = content_hash(item)
        self.db.execute(
            """INSERT INTO raw_items(id, source, url, title, content_hash, status, matched_ips, first_seen, last_seen)
               VALUES(?,?,?,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET content_hash=excluded.content_hash, status=excluded.status,
                 matched_ips=excluded.matched_ips, title=excluded.title, last_seen=excluded.last_seen""",
            (item.id, item.source, item.url, item.title, h, status, json.dumps(matched_ips or [], ensure_ascii=False), now, now),
        )

    def touch_raw(self, item_id: str, now: str):
        self.db.execute("UPDATE raw_items SET last_seen=? WHERE id=?", (now, item_id))

    def set_raw_result(self, item_id: str, status: str, info: EventInfo | None = None, event_id: int | None = None):
        self.db.execute(
            "UPDATE raw_items SET status=?, llm_result=?, event_id=? WHERE id=?",
            (status, json.dumps(info.__dict__, ensure_ascii=False) if info else None, event_id, item_id),
        )

    # ── events ──
    def active_events(self, today: str) -> list[sqlite3.Row]:
        """尚未結束（或結束日未知）的活動，用於去重比對。"""
        return self.db.execute(
            "SELECT * FROM events WHERE end_date IS NULL OR end_date='' OR end_date>=? ORDER BY id DESC",
            (today,),
        ).fetchall()

    def get_event(self, event_id: int) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone()

    def create_event(self, info: EventInfo, now: str) -> int:
        cur = self.db.execute(
            """INSERT INTO events(name, event_type, ips, start_date, end_date, venue, city, organizer,
                 ticket_info, has_merch, scale, first_seen, last_seen)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                info.event_name, info.event_type, json.dumps(info.ips, ensure_ascii=False), info.start_date,
                info.end_date, info.venue, info.city, info.organizer, info.ticket_info, info.has_merch,
                info.scale, now, now,
            ),
        )
        return cur.lastrowid

    def update_event_fields(self, event_id: int, fields: dict, now: str):
        if not fields:
            self.db.execute("UPDATE events SET last_seen=? WHERE id=?", (now, event_id))
            return
        cols = ", ".join(f"{k}=?" for k in fields)
        self.db.execute(f"UPDATE events SET {cols}, last_seen=? WHERE id=?", (*fields.values(), now, event_id))

    def set_score(self, event_id: int, score: int, detail: dict):
        self.db.execute(
            "UPDATE events SET score=?, score_detail=? WHERE id=?",
            (score, json.dumps(detail, ensure_ascii=False), event_id),
        )

    def add_source(self, event_id: int, item: RawItem, now: str):
        self.db.execute(
            "INSERT OR IGNORE INTO event_sources(event_id, source, url, title, seen_at) VALUES(?,?,?,?,?)",
            (event_id, item.source, item.url or "", item.title, now),
        )

    def sources_for(self, event_id: int) -> list[sqlite3.Row]:
        return self.db.execute(
            "SELECT * FROM event_sources WHERE event_id=? ORDER BY seen_at", (event_id,)
        ).fetchall()

    # ── changes & notification ──
    def add_change(self, event_id: int, field: str, old: str, new: str, now: str):
        self.db.execute(
            "INSERT INTO changes(event_id, field, old_value, new_value, detected_at) VALUES(?,?,?,?,?)",
            (event_id, field, old, new, now),
        )

    def pending_new_events(self, today: str) -> list[sqlite3.Row]:
        return self.db.execute(
            """SELECT * FROM events WHERE notified_at IS NULL
               AND (end_date IS NULL OR end_date='' OR end_date>=?)""",
            (today,),
        ).fetchall()

    def pending_changes(self) -> dict[int, list[sqlite3.Row]]:
        rows = self.db.execute(
            """SELECT c.* FROM changes c JOIN events e ON e.id=c.event_id
               WHERE c.notified=0 AND e.notified_at IS NOT NULL ORDER BY c.id"""
        ).fetchall()
        out: dict[int, list[sqlite3.Row]] = {}
        for r in rows:
            out.setdefault(r["event_id"], []).append(r)
        return out

    def mark_notified(self, new_event_ids: list[int], change_event_ids: list[int], now: str):
        for eid in new_event_ids:
            self.db.execute("UPDATE events SET notified_at=? WHERE id=?", (now, eid))
            # 新活動首次通知前累積的變更不需要再通知
            self.db.execute("UPDATE changes SET notified=1 WHERE event_id=?", (eid,))
        for eid in change_event_ids:
            self.db.execute("UPDATE changes SET notified=1 WHERE event_id=?", (eid,))

    def log_run(self, now: str, summary: dict):
        self.db.execute("INSERT INTO runs(started_at, summary) VALUES(?,?)", (now, json.dumps(summary, ensure_ascii=False)))
