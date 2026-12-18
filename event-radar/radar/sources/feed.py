"""通用 RSS／Atom feed（目前用於 KKTIX）。"""

from __future__ import annotations

import logging

import feedparser

from ..config import RegionConfig
from ..http import Fetcher, RobotsDisallowed
from ..models import RawItem
from .util import clean_html, to_iso

log = logging.getLogger(__name__)


def parse(content: bytes | str, source_id: str) -> list[RawItem]:
    parsed = feedparser.parse(content)
    items = []
    for e in parsed.entries:
        summary = clean_html(e.get("summary", "") or (e.get("content") or [{}])[0].get("value", ""))
        items.append(
            RawItem(
                source=source_id,
                url=e.get("link", ""),
                title=clean_html(e.get("title", "")),
                summary=summary[:800],
                published_at=to_iso(e.get("published") or e.get("updated") or ""),
            )
        )
    return items


def fetch(src: dict, region: RegionConfig, fetcher: Fetcher) -> list[RawItem]:
    out: list[RawItem] = []
    errors = []
    for url in src.get("urls", []):
        try:
            r = fetcher.get(url)
        except RobotsDisallowed:
            raise
        except Exception as e:
            errors.append(f"{url}: {e}")
            continue
        out.extend(parse(r.content, src["id"]))
    if errors and not out:
        raise RuntimeError("; ".join(errors))
    log.info("%s：取得 %d 筆", src["id"], len(out))
    return out
