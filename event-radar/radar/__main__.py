"""指令列入口。

  python -m radar run --region tw              # 正式執行（會寄信）
  python -m radar run --region tw --dry-run    # 試跑：不寄信，信件存成 HTML 預覽
  python -m radar check-sources --region tw    # 檢查每個來源能不能抓、robots.txt 是否允許
"""

from __future__ import annotations

import argparse
import logging
import sys

from .config import load_region
from .http import Fetcher, RobotsDisallowed
from .sources import get_adapter


def cmd_run(args) -> int:
    from .classify import ClaudeClassifier
    from .pipeline import run

    region = load_region(args.region)
    res = run(region, ClaudeClassifier(region.llm), dry_run=args.dry_run)
    print("\n── 執行結果 ──")
    for k, v in res.source_status.items():
        print(f"  來源 {k}：{v}")
    print(f"  抓到 {res.fetched} 筆｜送 AI {res.candidates} 筆（本次判斷 {res.classified}，延後 {res.deferred}）")
    print(f"  新活動 {res.new_events}｜有更新 {res.updated_events}｜寄信：{'是' if res.emailed else '否'}")
    if res.llm_usage:
        print(f"  AI 用量：{res.llm_usage}")
    if res.email_path:
        print(f"  信件預覽：{res.email_path}")
    if res.all_sources_failed:
        print("⚠️ 所有來源都失敗，請檢查網路或來源網址", file=sys.stderr)
        return 2
    return 0


def cmd_check(args) -> int:
    region = load_region(args.region)
    fetcher = Fetcher()
    ok_count = 0
    for src in region.sources:
        sid = src["id"]
        if not src.get("enabled", True):
            print(f"[{sid}] 已停用")
            continue
        try:
            items = get_adapter(src["type"])(src, region, fetcher)
            print(f"[{sid}] ✅ 取得 {len(items)} 筆")
            for it in items[:3]:
                print(f"     - {it.title[:70]}")
            ok_count += 1
        except RobotsDisallowed as e:
            print(f"[{sid}] ⛔ {e}")
        except Exception as e:
            print(f"[{sid}] ❌ {type(e).__name__}: {e}")
    return 0 if ok_count else 2


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="radar", description="活動雷達")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="掃描、判斷、寄信")
    r.add_argument("--region", required=True)
    r.add_argument("--dry-run", action="store_true", help="不寄信，只產生信件預覽")
    r.set_defaults(func=cmd_run)
    c = sub.add_parser("check-sources", help="檢查資料來源是否可用")
    c.add_argument("--region", required=True)
    c.set_defaults(func=cmd_check)
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
