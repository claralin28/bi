"""通用「列表頁抓文章連結」adapter（目前用於巴哈姆特 GNN，之後展館最新消息也能用）。

只讀列表頁上的連結文字（標題），不進入每篇文章，對網站負擔最小。
"""

from __future__ import annotations

import logging
import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..config import RegionConfig
from ..http import Fetcher, RobotsDisallowed
from ..models import RawItem
from .util import clean_html

log = logging.getLogger(__name__)


def parse(html: str, base_url: str, pattern: str, source_id: str) -> list[RawItem]:
    rx = re.compile(pattern)
    soup = BeautifulSoup(html, "html.parser")
    seen: dict[str, RawItem] = {}
    for a in soup.find_all("a", href=True):
        href = urljoin(base_url, a["href"])
        if not rx.search(href):
            continue
        title = clean_html(a.get_text(" "))
        if len(title) < 6:  # 縮圖、「更多」之類的連結
            continue
        href = href.split("#")[0]
        if href not in seen or len(title) > len(seen[href].title):
            seen[href] = RawItem(source=source_id, url=href, title=title)
    return list(seen.values())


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
        r.encoding = r.apparent_encoding or r.encoding
        out.extend(parse(r.text, url, src["link_pattern"], src["id"]))
    if errors and not out:
        raise RuntimeError("; ".join(errors))
    log.info("%s：取得 %d 筆", src["id"], len(out))
    return out
