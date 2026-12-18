"""文化部「藝文活動」開放資料（category=6：展覽）。

政府資料開放授權條款，每日更新。回傳 JSON 陣列，常見欄位：
  UID, title, startDate, endDate, showUnit, masterUnit[], descriptionFilterHtml,
  sourceWebPromote, webSales, showInfo[{time, location, locationName, price, onSales, endTime}]
欄位以防禦性方式解析：缺欄位不會中斷。
"""

from __future__ import annotations

import json
import logging

from ..config import RegionConfig
from ..http import Fetcher
from ..models import RawItem
from .util import clean_html, to_date

log = logging.getLogger(__name__)

def parse(data: list[dict], source_id: str) -> list[RawItem]:
    items = []
    for d in data:
        title = (d.get("title") or "").strip()
        if not title:
            continue
        shows = d.get("showInfo") or []
        first = shows[0] if shows else {}
        venue = first.get("locationName") or ""
        address = first.get("location") or ""
        price = first.get("price") or ""
        organizer = d.get("showUnit") or "、".join(d.get("masterUnit") or [])
        url = d.get("sourceWebPromote") or d.get("webSales") or ""
        desc = clean_html(d.get("descriptionFilterHtml") or "")
        start = to_date(d.get("startDate") or "")
        end = to_date(d.get("endDate") or "")
        summary = f"地點：{venue} {address}｜主辦：{organizer}｜{start}~{end}｜票價：{price}｜{desc}"
        items.append(
            RawItem(
                source=source_id,
                url=url,
                title=title,
                summary=summary[:800],
                published_at="",
                structured={
                    "start_date": start,
                    "end_date": end,
                    "venue": venue,
                    "city": address[:3],
                    "organizer": organizer,
                    "ticket_info": str(price)[:100],
                },
            )
        )
    return items


def fetch(src: dict, region: RegionConfig, fetcher: Fetcher) -> list[RawItem]:
    r = fetcher.get(src["url"])
    try:
        data = r.json()
    except json.JSONDecodeError:
        data = json.loads(r.content.decode("utf-8-sig"))
    items = parse(data if isinstance(data, list) else [], src["id"])
    log.info("culture_tw：取得 %d 筆展覽", len(items))
    return items
