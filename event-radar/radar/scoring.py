"""評分（0–100）。權重：IP 吻合度 35、提案時機 30、規模 20、商品區 15。"""

from __future__ import annotations

import json
import sqlite3
from datetime import date

from .config import RegionConfig

GOLDEN_DAYS = 60  # 開展前 ≥60 天 = 黃金提案期


def _d(s: str | None) -> date | None:
    try:
        return date.fromisoformat(s) if s else None
    except ValueError:
        return None


def ip_tier(ips: list[str], region: RegionConfig) -> str:
    tiers = []
    for name in ips:
        ip = region.ip_by_name(name)
        tiers.append(ip.tier if ip else "other")
    if "core" in tiers:
        return "core"
    if "related" in tiers:
        return "related"
    return "other"


def days_to_start(start: str | None, today: date) -> int | None:
    d = _d(start)
    return (d - today).days if d else None


def score_event(e: sqlite3.Row | dict, region: RegionConfig, today: date) -> tuple[int, dict]:
    ips = json.loads(e["ips"] or "[]")
    tier = ip_tier(ips, region)

    # 1. IP 吻合度（35）
    ip_pts = {"core": 35, "related": 22, "other": 10}[tier]

    # 2. 提案時機（30）
    dts = days_to_start(e["start_date"], today)
    if dts is None:
        timing_pts, timing_label = 12, "開展日未知"
    elif dts >= GOLDEN_DAYS:
        timing_pts, timing_label = 30, f"黃金提案期（距開展 {dts} 天）"
    elif dts >= 30:
        timing_pts, timing_label = 20, f"距開展 {dts} 天"
    elif dts >= 14:
        timing_pts, timing_label = 10, f"距開展 {dts} 天"
    elif dts >= 0:
        timing_pts, timing_label = 5, f"即將開展（{dts} 天）"
    else:
        timing_pts, timing_label = 2, "已開展"

    # 3. 規模（20）
    scale_pts = 0
    s, en = _d(e["start_date"]), _d(e["end_date"])
    if s and en:
        dur = (en - s).days
        scale_pts += 8 if dur >= 60 else 5 if dur >= 21 else 3 if dur >= 7 else 1
    venue = e["venue"] or ""
    if any(v in venue for v in region.major_venues):
        scale_pts += 6
    ticket = e["ticket_info"] or ""
    if ticket and not any(w in ticket for w in ("免費", "免票", "free", "Free")):
        scale_pts += 3
    scale_pts += {"large": 3, "medium": 2, "small": 1}.get(e["scale"] or "", 0)
    scale_pts = min(scale_pts, 20)

    # 4. 商品區／周邊店（15）
    merch_pts = {"yes": 15, "unknown": 7, "no": 0}.get(e["has_merch"] or "unknown", 7)

    total = ip_pts + timing_pts + scale_pts + merch_pts
    detail = {
        "ip": ip_pts,
        "timing": timing_pts,
        "scale": scale_pts,
        "merch": merch_pts,
        "tier": tier,
        "timing_label": timing_label,
        "golden": dts is not None and dts >= GOLDEN_DAYS,
    }
    return total, detail
