"""端到端測試：用假的網站回應＋假的 AI，跑完整條「掃描 → 評分 → 寄信」流程。"""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from conftest import FIXTURES
from radar import notify
from radar.config import load_region
from radar.models import EventInfo
from radar.pipeline import run
from radar.store import Store


class FakeResp:
    def __init__(self, content: bytes):
        self.content = content
        self.text = content.decode("utf-8")
        self.encoding = "utf-8"
        self.apparent_encoding = "utf-8"

    def json(self):
        import json

        return json.loads(self.text)


class FakeFetcher:
    def __init__(self, overrides=None):
        self.overrides = overrides or {}

    def get(self, url):
        for key, path in {**{
            "news.google.com": "google_news.xml",
            "cloud.culture.tw": "culture_tw.json",
            "kktix.com": "kktix.atom",
            "gnn.gamer.com.tw": "gnn.html",
        }, **self.overrides}.items():
            if key in url:
                return FakeResp((FIXTURES / path).read_bytes() if isinstance(path, str) else path)
        raise RuntimeError(f"unexpected url {url}")


# 假 AI：依標題回傳預先寫好的判斷
FAKE = {
    "漫威英雄特展2027年3月": EventInfo(True, "漫威英雄特展", "exhibition", ["Marvel"], "2027-03-01", "2027-05-31",
                                 "華山1914文化創意產業園區", "台北市", "某策展公司", "", "yes", "large", "high"),
    "《漫威英雄特展》華山開展日確定": EventInfo(True, "漫威英雄特展", "exhibition", ["Marvel"], "2027-03-01", "2027-05-31",
                                     "華山1914文化創意產業園區", "台北市", "某策展公司", "早鳥票 350 元，12/20 開賣", "yes", "large", "high"),
    "漫威新電影": EventInfo(False, "", reason="電影票房新聞"),
    "超人力霸王 60 週年特展": EventInfo(True, "超人力霸王 60 週年特展", "exhibition", ["Ultraman"], has_merch="yes", scale="medium"),
    "BanG Dream! 期間限定快閃店": EventInfo(True, "BanG Dream! 期間限定快閃店 台北站", "popup_store", ["Bushiroad"],
                                      "2027-01-20", "2027-02-15", "微風南山", "台北市", "", "", "yes", "small", "high"),
    "寶可夢期間限定主題咖啡廳": EventInfo(True, "寶可夢主題咖啡廳", "themed_cafe", ["Pokémon"], "", "", "", "台中市",
                                   confidence="medium"),
}


class FakeClassifier:
    def __init__(self):
        self.seen = []

    def classify(self, items, region, known_events, today):
        out = {}
        for it in items:
            self.seen.append(it.title)
            for k, info in FAKE.items():
                if it.title.startswith(k):
                    out[it.id] = (EventInfo(**info.__dict__), 0)
        return out


@pytest.fixture
def region(tmp_path, monkeypatch):
    monkeypatch.setenv("RADAR_DB_PATH", str(tmp_path / "t.sqlite"))
    return load_region("tw")


def test_end_to_end(region, tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "send_email", lambda content, reg: sent.append(content) or ["me@sakasaka.com"])
    now = datetime(2026, 12, 18, 8, 0, tzinfo=ZoneInfo("Asia/Taipei"))

    clf = FakeClassifier()
    res = run(region, clf, fetcher=FakeFetcher(), out_dir=tmp_path, now=now)

    assert all(v == "ok" for v in res.source_status.values()), res.source_status
    # 當代水墨展（無 IP）、演唱會（無 IP）、手遊新聞（無 IP）不應送 AI
    assert not any("水墨" in t or "演唱會" in t or "手機遊戲" in t for t in clf.seen)
    # 漫威兩篇新聞應合併成同一個活動；電影新聞被排除
    assert res.new_events == 4
    assert res.emailed and len(sent) == 1
    mail = sent[0]
    assert "4 個新活動" in mail.subject
    assert "漫威英雄特展" in mail.subject  # 最高分在標題
    assert mail.html.index("漫威英雄特展") < mail.html.index("寶可夢主題咖啡廳")  # 依分數排序
    assert "黃金提案期" in mail.html and "首次發現" in mail.html
    assert "news.google.com/rss/articles/AAA111" in mail.html and "BBB222" in mail.html

    st = Store(region.db_path)
    marvel = st.db.execute("SELECT * FROM events WHERE name='漫威英雄特展'").fetchone()
    assert marvel["ticket_info"].startswith("早鳥票")
    assert len(st.sources_for(marvel["id"])) == 2
    st.close()

    # 第二次執行：內容沒變 → 不送 AI、不寄信
    sent.clear()
    clf2 = FakeClassifier()
    res2 = run(region, clf2, fetcher=FakeFetcher(), out_dir=tmp_path, now=now)
    assert clf2.seen == [] and not res2.emailed and sent == []

    # 第三次：文化部資料顯示超人力霸王展延期 → 寄「資訊更新」
    import json

    data = json.loads((FIXTURES / "culture_tw.json").read_text())
    data[0]["startDate"] = "2027/03/01"
    res3 = run(region, FakeClassifier(),
               fetcher=FakeFetcher({"cloud.culture.tw": json.dumps(data, ensure_ascii=False).encode()}),
               out_dir=tmp_path, now=now)
    assert res3.updated_events == 1 and res3.emailed
    mail3 = sent[-1]
    assert "1 個活動有更新" in mail3.subject
    assert "2027-02-10" in mail3.html and "2027-03-01" in mail3.html


def test_dry_run_does_not_send(region, tmp_path, monkeypatch):
    called = []
    monkeypatch.setattr(notify, "send_email", lambda *a: called.append(1))
    now = datetime(2026, 12, 18, 8, 0, tzinfo=ZoneInfo("Asia/Taipei"))
    res = run(region, FakeClassifier(), fetcher=FakeFetcher(), dry_run=True, out_dir=tmp_path, now=now)
    assert called == [] and not res.emailed
    assert res.email_path and (tmp_path / res.email_path.split("/")[-1]).exists()
    # 試跑不標記已通知 → 正式執行時仍會寄
    st = Store(region.db_path)
    assert len(st.pending_new_events("2026-12-18")) == 4
    st.close()


def test_source_failure_is_reported(region, tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "send_email", lambda content, reg: sent.append(content))

    class Broken(FakeFetcher):
        def get(self, url):
            if "kktix" in url:
                raise RuntimeError("503")
            return super().get(url)

    now = datetime(2026, 12, 18, 8, 0, tzinfo=ZoneInfo("Asia/Taipei"))
    res = run(region, FakeClassifier(), fetcher=Broken(), out_dir=tmp_path, now=now)
    assert res.source_status["kktix"].startswith("失敗")
    assert not res.all_sources_failed
    assert "KKTIX" in sent[0].html  # 信末會列出失敗的來源


def test_ended_events_ignored(region, tmp_path, monkeypatch):
    monkeypatch.setattr(notify, "send_email", lambda *a: None)
    now = datetime(2027, 6, 30, 8, 0, tzinfo=ZoneInfo("Asia/Taipei"))  # 漫威展、超人展都已結束
    res = run(region, FakeClassifier(), fetcher=FakeFetcher(), out_dir=tmp_path, now=now)
    st = Store(region.db_path)
    names = [r["name"] for r in st.db.execute("SELECT name FROM events")]
    st.close()
    assert "漫威英雄特展" not in names
