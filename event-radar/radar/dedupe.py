"""跨來源去重：判斷一筆新資訊是不是已知活動。

順序：
1. AI 判斷時會看到「已知活動清單」，若它指出對應的活動 ID 就直接採用。
2. 否則用規則比對：名稱相似度，或「同 IP＋場地相近＋日期相近」。
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import date
from difflib import SequenceMatcher

from .models import EventInfo

_NOISE = re.compile(r"[\s\-－—–_·•．.。,，:：!！?？「」『』《》〈〉()（）\[\]【】\"'“”‘’/]|特展|展覽|主題展|快閃店|快閃|期間限定|台灣|臺灣|台北|臺北|高雄|台中|臺中|站|巡迴展")


def normalize(s: str) -> str:
    return _NOISE.sub("", (s or "").lower())


def similarity(a: str, b: str) -> float:
    na, nb = normalize(a), normalize(b)
    if not na or not nb:
        return 0.0
    if na in nb or nb in na:
        return 0.9
    return SequenceMatcher(None, na, nb).ratio()


def _d(s: str) -> date | None:
    try:
        return date.fromisoformat(s) if s else None
    except ValueError:
        return None


def dates_close(a_start: str, b_start: str, days: int = 10) -> bool:
    da, db = _d(a_start), _d(b_start)
    if da is None or db is None:
        return True  # 有一方未知，不拿日期當否決理由
    return abs((da - db).days) <= days


def find_match(info: EventInfo, existing_id: int, events: list[sqlite3.Row]) -> int | None:
    by_id = {e["id"]: e for e in events}
    if existing_id and existing_id in by_id:
        return existing_id

    best, best_score = None, 0.0
    for e in events:
        e_ips = set(json.loads(e["ips"] or "[]"))
        name_sim = similarity(info.event_name, e["name"])
        venue_sim = similarity(info.venue, e["venue"] or "") if info.venue and e["venue"] else 0.0
        same_ip = bool(e_ips & set(info.ips))
        close = dates_close(info.start_date, e["start_date"] or "")

        score = 0.0
        if name_sim >= 0.9 and dates_close(info.start_date, e["start_date"] or "", days=120):
            score = name_sim  # 名稱幾乎相同：容許延期造成的日期差異
        elif name_sim >= 0.75 and close:
            score = name_sim
        elif same_ip and venue_sim >= 0.6 and close and (info.start_date or e["start_date"]):
            score = 0.7 + venue_sim * 0.1
        if score > best_score:
            best, best_score = e["id"], score
    return best
