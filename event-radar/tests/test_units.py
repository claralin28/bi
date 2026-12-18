from datetime import date

import pytest

from conftest import FIXTURES
from radar import matching, notify, scoring
from radar.config import load_region
from radar.dedupe import find_match, similarity
from radar.models import EventInfo, RawItem
from radar.sources import culture_tw, feed, link_list, news_rss


@pytest.fixture(scope="module")
def tw():
    return load_region("tw")


# ── 設定檔 ──
def test_region_loads(tw):
    assert tw.region == "tw"
    core = {ip.name for ip in tw.ips if ip.is_core}
    assert core == {"Marvel", "CardFun", "Bushiroad"}
    assert tw.ip_by_name("漫威").name == "Marvel"


# ── 來源解析 ──
def test_parse_google_news():
    items = news_rss.parse_feed((FIXTURES / "google_news.xml").read_bytes(), "news")
    assert len(items) == 3
    assert items[0].title.startswith("漫威英雄特展")
    assert "[聯合新聞網]" in items[0].summary


def test_news_queries(tw):
    qs = news_rss.build_queries(tw.sources[0], tw)
    assert any("漫威" in q and "特展" in q and "when:7d" in q for q in qs)
    assert any('"木棉花"' in q for q in qs)
    url = news_rss.build_url(tw.sources[0], qs[0])
    assert url.startswith("https://news.google.com/rss/search?q=") and "ceid=TW%3Azh-Hant" in url


def test_parse_culture_tw():
    import json

    items = culture_tw.parse(json.loads((FIXTURES / "culture_tw.json").read_text()), "culture_tw")
    assert len(items) == 2
    u = items[0]
    assert u.structured["start_date"] == "2027-02-10"
    assert u.structured["venue"] == "駁二藝術特區"
    assert u.structured["city"] == "高雄市"


def test_parse_kktix():
    items = feed.parse((FIXTURES / "kktix.atom").read_bytes(), "kktix")
    assert [i.url for i in items] == ["https://kktix.com/events/bangdream-popup", "https://kktix.com/events/concert"]


def test_parse_gnn():
    html = (FIXTURES / "gnn.html").read_text()
    items = link_list.parse(html, "https://gnn.gamer.com.tw/", r"gnn\.gamer\.com\.tw/detail\.php\?sn=\d+", "gnn")
    assert len(items) == 2
    assert items[0].title.startswith("寶可夢")


# ── 第一層過濾 ──
def test_match_ips(tw):
    assert matching.match_ips("漫威英雄特展登陸華山", tw) == ["Marvel"]
    assert matching.match_ips("Stitching workshop", tw) == []  # 英文別名要整字比對
    assert matching.match_ips("BanG Dream! 快閃店", tw) == ["Bushiroad"]


def test_is_candidate(tw):
    gnn_src = {"id": "gnn", "type": "link_list"}
    ok, _ = matching.is_candidate(RawItem("gnn", "u", "寶可夢新卡包發售"), gnn_src, tw)
    assert not ok  # GNN 需要活動用詞
    ok, _ = matching.is_candidate(RawItem("gnn", "u", "寶可夢期間限定主題咖啡 台中登場"), gnn_src, tw)
    assert ok
    ok, _ = matching.is_candidate(RawItem("gnn", "u", "新作手機遊戲公開宣傳影片"), gnn_src, tw)
    assert not ok
    ok, ips = matching.is_candidate(RawItem("gnn", "u", "木棉花宣布全新特展"), gnn_src, tw)
    assert ok and ips == []  # 觀察名單主辦單位


# ── 去重 ──
def test_similarity():
    assert similarity("漫威英雄特展", "《漫威英雄特展》台北站") >= 0.75
    assert similarity("漫威英雄特展", "超人力霸王展") < 0.5


def test_find_match_by_name_and_venue():
    events = [
        {"id": 1, "name": "漫威英雄特展", "ips": '["Marvel"]', "venue": "華山1914文化創意產業園區", "start_date": "2027-03-01"},
        {"id": 2, "name": "超人力霸王特展", "ips": '["Ultraman"]', "venue": "駁二", "start_date": "2027-02-10"},
    ]
    info = EventInfo(True, "MARVEL 漫威英雄特展 台北", ips=["Marvel"], start_date="2027-03-01")
    assert find_match(info, 0, events) == 1
    info2 = EventInfo(True, "Avengers 展", ips=["Marvel"], venue="華山1914文創園區", start_date="2027-03-03")
    assert find_match(info2, 0, events) == 1
    info3 = EventInfo(True, "全新寶可夢展", ips=["Pokémon"], start_date="2027-06-01")
    assert find_match(info3, 0, events) is None
    assert find_match(info3, 2, events) == 2  # AI 指定既有活動


# ── 評分 ──
def test_scoring_golden_core(tw):
    e = {"ips": '["Marvel"]', "start_date": "2027-03-01", "end_date": "2027-05-31", "venue": "華山1914",
         "ticket_info": "全票 350", "scale": "large", "has_merch": "yes"}
    score, d = scoring.score_event(e, tw, date(2026, 12, 18))
    assert d["golden"] and d["tier"] == "core"
    assert score == 35 + 30 + 20 + 15


def test_scoring_late_related(tw):
    e = {"ips": '["Pokémon"]', "start_date": "2026-12-25", "end_date": "2026-12-31", "venue": "某商場",
         "ticket_info": "", "scale": "small", "has_merch": "unknown"}
    score, d = scoring.score_event(e, tw, date(2026, 12, 18))
    assert not d["golden"] and score == 22 + 5 + 2 + 7


# ── 收件人安全檢查 ──
def test_recipient_guard():
    ok = notify.validate_addresses(["a@sakasaka.com"], ["sakasaka.com"], 3)
    assert ok == ["a@sakasaka.com"]
    with pytest.raises(notify.RecipientError):
        notify.validate_addresses(["a@gmail.com"], ["sakasaka.com"], 3)
    with pytest.raises(notify.RecipientError):
        notify.validate_addresses(["a@sakasaka.com", "b@evil.com"], ["sakasaka.com"], 3)
    with pytest.raises(notify.RecipientError):
        notify.validate_addresses(["a@sakasaka.com.evil.com"], ["sakasaka.com"], 3)
    with pytest.raises(notify.RecipientError):
        notify.validate_addresses(["a@sakasaka.com"] * 4, ["sakasaka.com"], 3)
    with pytest.raises(notify.RecipientError):
        notify.validate_addresses([""], ["sakasaka.com"], 3)
    with pytest.raises(notify.RecipientError):
        notify.validate_addresses(["a@sakasaka.com"], [], 3)


def test_send_refuses_external(tw, monkeypatch):
    monkeypatch.setenv("RADAR_RECIPIENTS", "someone@outside.com")
    monkeypatch.setenv("GMAIL_USER", "me@sakasaka.com")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "x")
    content = notify.EmailContent("s", "<p>x</p>", "x")
    with pytest.raises(notify.RecipientError):
        notify.send_email(content, tw)


def test_send_refuses_external_sender(tw, monkeypatch):
    monkeypatch.setenv("RADAR_RECIPIENTS", "me@sakasaka.com")
    monkeypatch.setenv("GMAIL_USER", "me@gmail.com")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "x")
    with pytest.raises(notify.RecipientError):
        notify.send_email(notify.EmailContent("s", "<p>x</p>", "x"), tw)
