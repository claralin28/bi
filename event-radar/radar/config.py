"""讀取地區設定檔與 IP 清單。地區差異全部在 YAML，程式碼共用。"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class IP:
    name: str
    tier: str  # "core" | "related"
    aliases: list[str]

    @property
    def is_core(self) -> bool:
        return self.tier == "core"


@dataclass
class RegionConfig:
    region: str
    display_name: str
    timezone: str
    language: str
    ips: list[IP]
    event_terms: list[str]
    organizers_watchlist: list[str]
    major_venues: list[str]
    sources: list[dict]
    email: dict
    llm: dict
    db_path: Path
    raw: dict = field(repr=False, default_factory=dict)

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    def ip_by_name(self, name: str) -> IP | None:
        low = name.strip().lower()
        for ip in self.ips:
            if ip.name.lower() == low or any(a.lower() == low for a in ip.aliases):
                return ip
        return None


def load_region(region: str, root: Path = ROOT) -> RegionConfig:
    path = root / "regions" / f"{region}.yaml"
    if not path.exists():
        raise FileNotFoundError(f"找不到地區設定檔：{path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))

    ip_path = root / raw.get("ip_list", "ip_list.yaml")
    ip_raw = yaml.safe_load(ip_path.read_text(encoding="utf-8"))
    ips = [
        IP(name=i["name"], tier=i.get("tier", "related"), aliases=list(dict.fromkeys([i["name"], *i.get("aliases", [])])))
        for i in ip_raw["ips"]
    ]

    db_env = os.environ.get("RADAR_DB_PATH")
    db_path = Path(db_env) if db_env else root / "data" / f"{raw['region']}.sqlite"

    return RegionConfig(
        region=raw["region"],
        display_name=raw.get("display_name", raw["region"]),
        timezone=raw.get("timezone", "UTC"),
        language=raw.get("language", "zh-TW"),
        ips=ips,
        event_terms=raw.get("event_terms", []),
        organizers_watchlist=raw.get("organizers_watchlist", []),
        major_venues=raw.get("major_venues", []),
        sources=raw.get("sources", []),
        email=raw.get("email", {}),
        llm=raw.get("llm", {}),
        db_path=db_path,
        raw=raw,
    )
