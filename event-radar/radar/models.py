"""資料結構。"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field


@dataclass
class RawItem:
    """來源抓回來的一筆原始資料（一篇新聞、一個活動頁、一筆開放資料）。"""

    source: str
    url: str
    title: str
    summary: str = ""
    published_at: str = ""  # ISO 字串，可能為空
    # 結構化來源（如文化部開放資料）可直接提供的欄位
    structured: dict = field(default_factory=dict)

    @property
    def id(self) -> str:
        key = f"{self.source}|{self.url or self.title}"
        return hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]

    @property
    def text(self) -> str:
        return f"{self.title}\n{self.summary}"


@dataclass
class EventInfo:
    """AI（或結構化來源）整理後的活動資訊。"""

    is_relevant_event: bool
    event_name: str
    event_type: str = "other"
    ips: list[str] = field(default_factory=list)
    start_date: str = ""  # YYYY-MM-DD
    end_date: str = ""
    venue: str = ""
    city: str = ""
    organizer: str = ""
    ticket_info: str = ""
    has_merch: str = "unknown"  # yes | no | unknown
    scale: str = "unknown"  # large | medium | small | unknown
    confidence: str = "medium"  # high | medium | low
    reason: str = ""


# 變更偵測與通知時追蹤的欄位
TRACKED_FIELDS = ("start_date", "end_date", "venue", "ticket_info", "organizer")
