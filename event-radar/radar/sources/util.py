from __future__ import annotations

import html
import re
from datetime import datetime

from dateutil import parser as dtparser

_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")


def clean_html(s: str) -> str:
    if not s:
        return ""
    return _WS.sub(" ", html.unescape(_TAG.sub(" ", s))).strip()


def to_iso(s: str) -> str:
    if not s:
        return ""
    try:
        return dtparser.parse(s).isoformat()
    except (ValueError, OverflowError):
        return ""


def to_date(s: str) -> str:
    """把各種日期格式（2026/01/05、2026-1-5 ...）轉成 YYYY-MM-DD；失敗回傳空字串。"""
    if not s:
        return ""
    head = s.strip().split(" ")[0].split("T")[0]
    for fmt in ("%Y/%m/%d", "%Y-%m-%d", "%Y.%m.%d"):
        try:
            return datetime.strptime(head, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    try:
        return dtparser.parse(s).strftime("%Y-%m-%d")
    except (ValueError, OverflowError):
        return ""
