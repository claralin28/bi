"""資料來源 adapter。每種 type 對應一個函式：fetch(source_cfg, region_cfg, fetcher) -> list[RawItem]"""

from __future__ import annotations

from typing import Callable

from ..config import RegionConfig
from ..http import Fetcher
from ..models import RawItem
from . import culture_tw, feed, link_list, news_rss

ADAPTERS: dict[str, Callable[[dict, RegionConfig, Fetcher], list[RawItem]]] = {
    "news_rss": news_rss.fetch,
    "culture_tw": culture_tw.fetch,
    "feed": feed.fetch,
    "link_list": link_list.fetch,
}


def get_adapter(source_type: str):
    if source_type not in ADAPTERS:
        raise ValueError(f"未知的來源類型：{source_type}（可用：{', '.join(ADAPTERS)}）")
    return ADAPTERS[source_type]
