"""HTTP 存取：統一 User-Agent、逾時、節流，並在抓取前檢查 robots.txt。"""

from __future__ import annotations

import logging
import time
import urllib.robotparser
from urllib.parse import urlparse

import requests

log = logging.getLogger(__name__)

USER_AGENT = "EventRadarBot/0.1 (+internal business event monitor; low frequency)"
TIMEOUT = 20
MIN_INTERVAL_PER_HOST = 2.0  # 同一網站兩次請求至少間隔幾秒


class RobotsDisallowed(Exception):
    pass


class Fetcher:
    def __init__(self, user_agent: str = USER_AGENT):
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": user_agent, "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.6"})
        self.user_agent = user_agent
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self._last_hit: dict[str, float] = {}

    def _robots_for(self, url: str) -> urllib.robotparser.RobotFileParser | None:
        p = urlparse(url)
        base = f"{p.scheme}://{p.netloc}"
        if base not in self._robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                r = self.session.get(f"{base}/robots.txt", timeout=TIMEOUT)
                if r.status_code == 200:
                    rp.parse(r.text.splitlines())
                elif r.status_code in (401, 403):
                    rp.disallow_all = True
                else:  # 404 等：視為沒有限制
                    rp.allow_all = True
            except requests.RequestException as e:
                log.warning("讀不到 robots.txt（%s）：%s", base, type(e).__name__)
                rp = None
            self._robots[base] = rp
        return self._robots[base]

    def get(self, url: str, **kwargs) -> requests.Response:
        rp = self._robots_for(url)
        if rp is None:
            raise ConnectionError(f"連不上 {urlparse(url).netloc}（讀不到 robots.txt），保守起見不抓取")
        if not rp.can_fetch(self.user_agent, url):
            raise RobotsDisallowed(f"robots.txt 不允許抓取：{url}")
        host = urlparse(url).netloc
        wait = MIN_INTERVAL_PER_HOST - (time.monotonic() - self._last_hit.get(host, 0))
        if wait > 0:
            time.sleep(wait)
        r = self.session.get(url, timeout=TIMEOUT, **kwargs)
        self._last_hit[host] = time.monotonic()
        r.raise_for_status()
        return r
