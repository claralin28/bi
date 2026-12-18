"""新聞關鍵字 RSS（Google News／Bing News）。

每個 IP 與主辦單位組成一條搜尋，例如：
  (Marvel OR 漫威 OR 復仇者聯盟) (展覽 OR 特展 OR 快閃 ...) when:7d
"""

from __future__ import annotations

import logging
from urllib.parse import quote_plus

import feedparser

from ..config import RegionConfig
from ..http import Fetcher, RobotsDisallowed
from ..models import RawItem
from .util import clean_html, to_iso

log = logging.getLogger(__name__)

MAX_ALIASES_PER_QUERY = 6  # 搜尋字串太長會被截斷


def _or_group(terms: list[str]) -> str:
    quoted = [f'"{t}"' if " " in t else t for t in terms]
    return "(" + " OR ".join(quoted) + ")" if len(quoted) > 1 else quoted[0]


def build_queries(src: dict, region: RegionConfig) -> list[str]:
    terms = src.get("query_event_terms") or region.event_terms[:6]
    event_group = _or_group(terms)
    lookback = src.get("lookback", "7d")
    queries = []
    for ip in region.ips:
        aliases = ip.aliases[:MAX_ALIASES_PER_QUERY]
        queries.append(f"{_or_group(aliases)} {event_group} when:{lookback}")
    for org in region.organizers_watchlist:
        queries.append(f'"{org}" {event_group} when:{lookback}')
    return queries


def build_url(src: dict, query: str) -> str:
    provider = src.get("provider", "google")
    q = quote_plus(query)
    if provider == "google":
        hl, gl, ceid = src.get("hl", "zh-TW"), src.get("gl", "TW"), src.get("ceid", "TW:zh-Hant")
        return f"https://news.google.com/rss/search?q={q}&hl={hl}&gl={gl}&ceid={quote_plus(ceid)}"
    if provider == "bing":
        # Bing 不支援 when: 語法，拿掉
        q = quote_plus(query.rsplit(" when:", 1)[0])
        return f"https://www.bing.com/news/search?q={q}&format=rss&setlang={src.get('hl', 'zh-TW')}"
    raise ValueError(f"未知的新聞 provider：{provider}")


def parse_feed(content: bytes | str, source_id: str) -> list[RawItem]:
    parsed = feedparser.parse(content)
    items = []
    for e in parsed.entries:
        title = clean_html(e.get("title", ""))
        publisher = ""
        if "source" in e and isinstance(e.source, dict):
            publisher = e.source.get("title", "")
        summary = clean_html(e.get("summary", ""))
        if publisher:
            summary = f"[{publisher}] {summary}"
        items.append(
            RawItem(
                source=source_id,
                url=e.get("link", ""),
                title=title,
                summary=summary[:800],
                published_at=to_iso(e.get("published") or e.get("updated") or ""),
            )
        )
    return items


def fetch(src: dict, region: RegionConfig, fetcher: Fetcher) -> list[RawItem]:
    out: dict[str, RawItem] = {}
    queries = build_queries(src, region)
    failures: list[str] = []
    for q in queries:
        url = build_url(src, q)
        try:
            r = fetcher.get(url)
        except RobotsDisallowed:
            raise  # 整個來源被禁止，交給上層記錄
        except Exception as e:  # 單一查詢失敗不影響其他查詢
            log.warning("新聞查詢失敗（%s）：%s", q[:40], e)
            failures.append(str(e))
            continue
        for item in parse_feed(r.content, src["id"]):
            out.setdefault(item.id, item)
    if failures and len(failures) == len(queries):
        raise RuntimeError(f"全部 {len(queries)} 條查詢都失敗：{failures[0]}")
    log.info("news：%d 條查詢（失敗 %d），取得 %d 篇", len(queries), len(failures), len(out))
    return list(out.values())
