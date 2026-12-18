"""第一層過濾（免費）：IP 別名比對＋活動用詞比對，決定哪些資料值得送 AI。"""

from __future__ import annotations

import re
from functools import lru_cache

from .config import RegionConfig
from .models import RawItem


@lru_cache(maxsize=2048)
def _alias_regex(alias: str) -> re.Pattern:
    # 英數別名要求前後不是英數（避免 "Disneyland" 以外的誤配，例如 "Stitch" 配到 "Stitching"）
    if re.fullmatch(r"[\x00-\x7F]+", alias):
        return re.compile(r"(?<![A-Za-z0-9])" + re.escape(alias) + r"(?![A-Za-z0-9])", re.IGNORECASE)
    return re.compile(re.escape(alias), re.IGNORECASE)


def match_ips(text: str, region: RegionConfig) -> list[str]:
    hits = []
    for ip in region.ips:
        if any(_alias_regex(a).search(text) for a in ip.aliases):
            hits.append(ip.name)
    return hits


def has_event_term(text: str, region: RegionConfig) -> bool:
    low = text.lower()
    return any(t.lower() in low for t in region.event_terms)


def mentions_watch_organizer(text: str, region: RegionConfig) -> bool:
    return any(o in text for o in region.organizers_watchlist)


def is_candidate(item: RawItem, src_cfg: dict, region: RegionConfig) -> tuple[bool, list[str]]:
    """回傳 (是否送 AI, 命中的 IP)。

    規則：
    - 命中 IP 別名，且（來源本身就是活動來源 或 文字中有活動用詞）→ 送 AI
    - 沒命中 IP，但提到觀察名單中的主辦單位且有活動用詞 → 送 AI（可能是清單外的新 IP 活動）
    """
    text = item.text
    ips = match_ips(text, region)
    implies_event = src_cfg.get("implies_event", src_cfg.get("type") in ("news_rss", "culture_tw", "feed"))
    eventish = implies_event or has_event_term(text, region)
    if ips and eventish:
        return True, ips
    if not ips and mentions_watch_organizer(text, region) and has_event_term(text, region):
        return True, []
    return False, ips
