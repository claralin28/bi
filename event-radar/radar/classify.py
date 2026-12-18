"""第二層：用 Claude 判斷「是不是 IP 活動」並整理成結構化資訊。

成本控制：
- 只有通過第一層關鍵字過濾的資料才會送進來
- 每次請求一次判斷多筆（batch_size）
- 每次執行有上限（max_items_per_run），超過的留到下次
- 判斷過的資料存在資料庫，不會重複判斷
"""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import date
from typing import Protocol

from .config import RegionConfig
from .models import EventInfo, RawItem

log = logging.getLogger(__name__)

EVENT_TYPES = ["exhibition", "touring_exhibition", "popup_store", "convention", "themed_cafe", "other"]

RESULT_SCHEMA = {
    "type": "object",
    "properties": {
        "results": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "item_id": {"type": "string"},
                    "is_relevant_event": {"type": "boolean"},
                    "existing_event_id": {"type": "integer"},
                    "event_type": {"type": "string", "enum": EVENT_TYPES},
                    "event_name": {"type": "string"},
                    "ips": {"type": "array", "items": {"type": "string"}},
                    "start_date": {"type": "string"},
                    "end_date": {"type": "string"},
                    "venue": {"type": "string"},
                    "city": {"type": "string"},
                    "organizer": {"type": "string"},
                    "ticket_info": {"type": "string"},
                    "has_merch": {"type": "string", "enum": ["yes", "no", "unknown"]},
                    "scale": {"type": "string", "enum": ["large", "medium", "small", "unknown"]},
                    "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                    "reason": {"type": "string"},
                },
                "required": [
                    "item_id", "is_relevant_event", "existing_event_id", "event_type", "event_name", "ips",
                    "start_date", "end_date", "venue", "city", "organizer", "ticket_info", "has_merch",
                    "scale", "confidence", "reason",
                ],
                "additionalProperties": False,
            },
        }
    },
    "required": ["results"],
    "additionalProperties": False,
}


class Classifier(Protocol):
    def classify(
        self, items: list[RawItem], region: RegionConfig, known_events: list[sqlite3.Row], today: date
    ) -> dict[str, tuple[EventInfo, int]]:
        """回傳 {item_id: (EventInfo, existing_event_id 或 0)}；判斷失敗的項目不會出現在結果裡。"""
        ...


def build_system_prompt(region: RegionConfig, known_events: list[sqlite3.Row], today: date) -> str:
    ip_lines = "\n".join(
        f"- {ip.name}（{'核心' if ip.is_core else '相關'}）：{', '.join(ip.aliases)}" for ip in region.ips
    )
    known = "\n".join(
        f"- id={e['id']}｜{e['name']}｜{e['venue'] or '地點未知'}｜{e['start_date'] or '?'}~{e['end_date'] or '?'}"
        for e in known_events[:60]
    ) or "（目前沒有）"
    return f"""你是一家亞太區 TCG／玩具分銷商的市場情報助理，負責{region.display_name}市場。
公司想在活動「一官宣」時就知道，好去向主辦方提案合作、供應周邊或寄賣。

任務：判斷每筆資料是否在描述一個「{region.display_name}境內、實體、尚未結束」的 IP 相關活動，
例如：展覽、巡迴展、快閃店、期間限定店、主題咖啡廳、動漫展／博覽會中的 IP 專區。

以下「不算」相關活動：電影上映、遊戲／商品發售、線上活動、純演唱會、海外活動、已結束的活動、
只是順帶提到 IP 名稱的文章。

IP 清單（ips 欄位請優先使用清單中的標準名稱；清單外的 IP 照實填寫）：
{ip_lines}

已知活動（若資料描述的是其中一個，existing_event_id 填該 id，否則填 0）：
{known}

欄位規則：
- 今天是 {today.isoformat()}。日期一律 YYYY-MM-DD；只知道月份就留空，不要猜。
- event_name：活動正式名稱（不要放媒體標題的形容詞）。
- venue：場地名稱（例如「華山1914文化創意產業園區 東2館」）；city：縣市。
- ticket_info：票價、早鳥、開賣日等重點，30 字內；沒有就留空。
- has_merch：資料明確提到商品區、周邊、限定商品、販賣部 → yes；明確說沒有 → no；否則 unknown。
- scale：依展期、場地、宣傳規模判斷；不確定填 unknown。
- confidence：日期與場地是否明確出自原文。原文明確寫出 → high。
- 資訊不足的欄位留空字串，不要編造。reason 用一句繁體中文說明判斷理由。
- 每筆輸入都要有一筆對應結果（item_id 相同）。"""


def _item_payload(it: RawItem) -> dict:
    d = {"item_id": it.id, "source": it.source, "title": it.title, "summary": it.summary}
    if it.published_at:
        d["published_at"] = it.published_at[:10]
    if it.structured:
        d["structured_fields"] = it.structured
    return d


def _to_info(r: dict) -> EventInfo:
    return EventInfo(
        is_relevant_event=bool(r.get("is_relevant_event")),
        event_name=(r.get("event_name") or "").strip(),
        event_type=r.get("event_type") or "other",
        ips=[x for x in (r.get("ips") or []) if x],
        start_date=r.get("start_date") or "",
        end_date=r.get("end_date") or "",
        venue=r.get("venue") or "",
        city=r.get("city") or "",
        organizer=r.get("organizer") or "",
        ticket_info=r.get("ticket_info") or "",
        has_merch=r.get("has_merch") or "unknown",
        scale=r.get("scale") or "unknown",
        confidence=r.get("confidence") or "medium",
        reason=r.get("reason") or "",
    )


class ClaudeClassifier:
    def __init__(self, cfg: dict):
        import anthropic  # 延遲匯入，測試時不需要

        self.anthropic = anthropic
        self.client = anthropic.Anthropic()
        self.model = cfg.get("model", "claude-opus-5-5")
        self.effort = cfg.get("effort", "low")
        self.batch_size = int(cfg.get("batch_size", 8))
        self.use_fallback = bool(cfg.get("server_side_fallback", True))
        self.usage = {"input_tokens": 0, "output_tokens": 0, "requests": 0}

    def _call(self, system: str, user: str):
        kwargs = dict(
            model=self.model,
            max_tokens=16000,
            system=system,
            messages=[{"role": "user", "content": user}],
            output_config={
                "effort": self.effort,
                "format": {"type": "json_schema", "schema": RESULT_SCHEMA},
            },
        )
        if self.use_fallback:
            try:
                return self.client.beta.messages.create(
                    betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs
                )
            except self.anthropic.BadRequestError as e:
                log.warning("備援模型參數被拒（%s），改用一般呼叫", e)
                self.use_fallback = False
        return self.client.messages.create(**kwargs)

    def classify(self, items, region, known_events, today):
        system = build_system_prompt(region, known_events, today)
        out: dict[str, tuple[EventInfo, int]] = {}
        for i in range(0, len(items), self.batch_size):
            batch = items[i : i + self.batch_size]
            user = "請判斷以下資料：\n" + json.dumps([_item_payload(x) for x in batch], ensure_ascii=False, indent=1)
            try:
                resp = self._call(system, user)
            except self.anthropic.APIError as e:
                log.error("AI 判斷失敗（這批 %d 筆下次重試）：%s", len(batch), e)
                continue
            self.usage["requests"] += 1
            self.usage["input_tokens"] += getattr(resp.usage, "input_tokens", 0) or 0
            self.usage["output_tokens"] += getattr(resp.usage, "output_tokens", 0) or 0

            if resp.stop_reason == "refusal":
                log.warning("AI 婉拒判斷這批資料，下次重試")
                continue
            if resp.stop_reason == "max_tokens":
                log.warning("AI 輸出被截斷，這批下次重試")
                continue
            text = next((b.text for b in resp.content if getattr(b, "type", "") == "text"), "")
            try:
                results = json.loads(text)["results"]
            except (json.JSONDecodeError, KeyError, TypeError) as e:
                log.error("AI 回傳格式錯誤：%s", e)
                continue
            ids = {x.id for x in batch}
            for r in results:
                if r.get("item_id") in ids:
                    out[r["item_id"]] = (_to_info(r), int(r.get("existing_event_id") or 0))
        return out
