"""主流程：掃描 → 過濾 → AI 判斷 → 去重合併 → 評分 → 寄信。"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import dedupe, matching, notify, scoring
from .classify import Classifier
from .config import RegionConfig
from .http import Fetcher, RobotsDisallowed
from .models import TRACKED_FIELDS, EventInfo, RawItem
from .sources import get_adapter
from .store import Store, content_hash

log = logging.getLogger(__name__)


@dataclass
class RunResult:
    source_status: dict[str, str] = field(default_factory=dict)
    fetched: int = 0
    candidates: int = 0
    classified: int = 0
    deferred: int = 0
    new_events: int = 0
    updated_events: int = 0
    emailed: bool = False
    email_path: str = ""
    llm_usage: dict = field(default_factory=dict)

    @property
    def all_sources_failed(self) -> bool:
        return bool(self.source_status) and all(v != "ok" for v in self.source_status.values())


def _norm(v: str) -> str:
    return " ".join((v or "").split())


def merge_into_event(store: Store, event_id: int, info: EventInfo, item: RawItem, now: str) -> bool:
    """把新資訊合併到既有活動；有意義的變更記到 changes。回傳是否有變更。"""
    e = store.get_event(event_id)
    updates: dict[str, str] = {}
    trusted = bool(item.structured) or info.confidence == "high"
    changed = False

    for f in TRACKED_FIELDS:
        new, old = _norm(getattr(info, f)), _norm(e[f] or "")
        if not new or new == old:
            continue
        if not old:
            # 補上原本未知的資訊（例如公布開展日、開賣資訊）
            if info.confidence != "low" or item.structured:
                updates[f] = new
                store.add_change(event_id, f, "", new, now)
                changed = True
        elif (trusted and f != "ticket_info") or (f == "ticket_info" and item.structured):
            # 既有資訊被更改（例如延期、換場地）；只接受可信來源，避免新聞改寫造成誤報
            updates[f] = new
            store.add_change(event_id, f, old, new, now)
            changed = True

    # 非追蹤欄位：只補空值
    if not (e["city"] or "") and info.city:
        updates["city"] = info.city
    if (e["has_merch"] or "unknown") == "unknown" and info.has_merch != "unknown":
        updates["has_merch"] = info.has_merch
    if (e["scale"] or "unknown") == "unknown" and info.scale != "unknown":
        updates["scale"] = info.scale
    ips = list(dict.fromkeys(json.loads(e["ips"] or "[]") + info.ips))
    if ips != json.loads(e["ips"] or "[]"):
        updates["ips"] = json.dumps(ips, ensure_ascii=False)

    store.update_event_fields(event_id, updates, now)
    return changed


def _apply_structured(info: EventInfo, item: RawItem) -> EventInfo:
    """結構化來源（開放資料）的欄位比 AI 擷取的可靠，優先採用。"""
    for k, v in item.structured.items():
        if v and hasattr(info, k):
            setattr(info, k, v)
    if item.structured:
        info.confidence = "high"
    return info


def run(
    region: RegionConfig,
    classifier: Classifier,
    fetcher: Fetcher | None = None,
    dry_run: bool = False,
    out_dir: Path | None = None,
    now: datetime | None = None,
) -> RunResult:
    fetcher = fetcher or Fetcher()
    now_dt = now or datetime.now(region.tz)
    now_s = now_dt.isoformat(timespec="seconds")
    today = now_dt.date()
    today_s = today.isoformat()
    res = RunResult()
    store = Store(region.db_path)

    try:
        # 1) 掃描
        candidates: list[tuple[RawItem, list[str]]] = []
        prior_link: dict[str, int] = {}  # 同一筆來源資料之前連到的活動（內容更新時沿用）
        for src in region.sources:
            if not src.get("enabled", True):
                continue
            sid = src["id"]
            try:
                items = get_adapter(src["type"])(src, region, fetcher)
                res.source_status[sid] = "ok"
            except RobotsDisallowed as e:
                res.source_status[sid] = f"robots.txt 不允許（{e}）"
                log.warning("[%s] %s", sid, e)
                continue
            except Exception as e:
                res.source_status[sid] = f"失敗：{type(e).__name__}: {str(e)[:150]}"
                log.exception("[%s] 掃描失敗", sid)
                continue
            res.fetched += len(items)

            # 2) 第一層過濾
            for it in items:
                prev = store.get_raw(it.id)
                if prev is not None and prev["content_hash"] == content_hash(it) and prev["status"] != "pending":
                    store.touch_raw(it.id, now_s)
                    continue
                if prev is not None and prev["event_id"]:
                    prior_link[it.id] = prev["event_id"]
                ok, ips = matching.is_candidate(it, src, region)
                store.upsert_raw(it, "pending" if ok else "skipped", now_s, ips)
                if ok:
                    candidates.append((it, ips))
        store.commit()
        res.candidates = len(candidates)

        # 3) AI 判斷（有上限，超過的留到下次）
        cap = int(region.llm.get("max_items_per_run", 80))
        to_classify, res.deferred = candidates[:cap], max(0, len(candidates) - cap)
        known = store.active_events(today_s)
        results = classifier.classify([c[0] for c in to_classify], region, known, today) if to_classify else {}
        res.classified = len(results)
        res.llm_usage = getattr(classifier, "usage", {})

        # 4) 去重合併
        touched: set[int] = set()
        for it, _ips in to_classify:
            if it.id not in results:
                continue  # 判斷失敗，維持 pending 下次重試
            info, existing_id = results[it.id]
            info = _apply_structured(info, it)
            if not info.is_relevant_event or not info.event_name:
                store.set_raw_result(it.id, "rejected", info)
                continue
            if info.end_date and info.end_date < today_s:
                store.set_raw_result(it.id, "rejected", info)
                continue

            events = store.active_events(today_s)
            eid = dedupe.find_match(info, existing_id or prior_link.get(it.id, 0), events)
            if eid is None:
                eid = store.create_event(info, now_s)
                res.new_events += 1
            elif merge_into_event(store, eid, info, it, now_s):
                res.updated_events += 1
            store.add_source(eid, it, now_s)
            store.set_raw_result(it.id, "linked", info, eid)
            touched.add(eid)

        # 5) 評分（所有進行中的活動都重算，因為「距開展天數」每天在變）
        for e in store.active_events(today_s):
            score, detail = scoring.score_event(e, region, today)
            store.set_score(e["id"], score, detail)
        store.commit()

        # 6) 寄信：只要有新活動或已通知活動有更新就寄
        new_events = store.pending_new_events(today_s)
        change_map = store.pending_changes()
        changed = [(store.get_event(eid), rows) for eid, rows in change_map.items()]
        labels = {s["id"]: s.get("label", s["id"]) for s in region.sources}
        issues = [f"{labels.get(k, k)}：{v}" for k, v in res.source_status.items() if v != "ok"]

        if new_events or changed:
            content = notify.build_email(
                region, new_events, changed, store.sources_for, today_s, issues
            )
            out_dir = out_dir or (region.db_path.parent.parent / "out")
            out_dir.mkdir(parents=True, exist_ok=True)
            path = out_dir / f"email-{region.region}-{now_dt.strftime('%Y%m%d-%H%M%S')}.html"
            path.write_text(content.html, encoding="utf-8")
            res.email_path = str(path)
            if dry_run:
                log.info("試跑模式：不寄信，信件預覽已存到 %s", path)
            else:
                notify.send_email(content, region)
                store.mark_notified([e["id"] for e in new_events], list(change_map), now_s)
                res.emailed = True
                log.info("已寄出：%s", content.subject)
        else:
            log.info("沒有新活動或更新，不寄信")

        store.log_run(now_s, res.__dict__ | {"all_sources_failed": res.all_sources_failed})
        store.commit()
    finally:
        store.close()
    return res
