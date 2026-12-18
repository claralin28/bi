"""組信與寄信。

安全機制（程式層硬性限制，不靠設定檔自律）：
- 收件人只從環境變數 RADAR_RECIPIENTS 讀取（GitHub Secrets），不從任何網頁或資料來源取得
- 每個收件人與寄件人都必須屬於設定檔 email.allowed_domains，任一不符整封不寄
- 收件人數量上限 email.max_recipients
- 只用 To，不支援 CC／BCC
"""

from __future__ import annotations

import html
import json
import os
import re
import smtplib
import sqlite3
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr

from .config import RegionConfig

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@([A-Za-z0-9.\-]+\.[A-Za-z]{2,})$")

FIELD_LABELS = {
    "start_date": "開展日",
    "end_date": "結束日",
    "venue": "地點",
    "ticket_info": "票務",
    "organizer": "主辦",
}
TYPE_LABELS = {
    "exhibition": "展覽",
    "touring_exhibition": "巡迴展",
    "popup_store": "快閃店",
    "convention": "動漫展／博覽會",
    "themed_cafe": "主題咖啡廳",
    "other": "其他",
}


class RecipientError(Exception):
    pass


def validate_addresses(addresses: list[str], allowed_domains: list[str], max_recipients: int) -> list[str]:
    allowed = {d.lower().strip() for d in allowed_domains if d.strip()}
    if not allowed:
        raise RecipientError("設定檔沒有 email.allowed_domains，拒絕寄信")
    clean = [a.strip() for a in addresses if a.strip()]
    if not clean:
        raise RecipientError("沒有收件人（請設定 RADAR_RECIPIENTS）")
    if len(clean) > max_recipients:
        raise RecipientError(f"收件人 {len(clean)} 位超過上限 {max_recipients}，拒絕寄信")
    for a in clean:
        m = EMAIL_RE.match(a)
        if not m:
            raise RecipientError(f"信箱格式不正確：{a}")
        if m.group(1).lower() not in allowed:
            raise RecipientError(f"{a} 不在允許的網域內（{', '.join(sorted(allowed))}），拒絕寄信")
    return clean


@dataclass
class EmailContent:
    subject: str
    html: str
    text: str


def _fmt_dates(e) -> str:
    s, en = e["start_date"] or "", e["end_date"] or ""
    if s or en:
        return f"{s or '?'} ～ {en or '?'}"
    return "日期未公布"


def _ip_badges(e, region: RegionConfig) -> str:
    parts = []
    for name in json.loads(e["ips"] or "[]"):
        ip = region.ip_by_name(name)
        if ip and ip.is_core:
            parts.append(f'<span style="background:#c0392b;color:#fff;padding:1px 6px;border-radius:3px">★ {html.escape(name)}</span>')
        elif ip:
            parts.append(f'<span style="background:#eee;padding:1px 6px;border-radius:3px">{html.escape(name)}</span>')
        else:
            parts.append(f'<span style="border:1px dashed #999;padding:1px 6px;border-radius:3px">{html.escape(name)}（清單外）</span>')
    return " ".join(parts) or "—"


def _ip_text(e, region: RegionConfig) -> str:
    out = []
    for name in json.loads(e["ips"] or "[]"):
        ip = region.ip_by_name(name)
        out.append(f"★{name}" if ip and ip.is_core else name if ip else f"{name}(清單外)")
    return "、".join(out) or "—"


def _row(label: str, value: str) -> str:
    return f'<tr><td style="color:#777;padding:2px 12px 2px 0;white-space:nowrap;vertical-align:top">{label}</td><td style="padding:2px 0">{value}</td></tr>'


def _source_label(source_id: str, region: RegionConfig) -> str:
    for s in region.sources:
        if s.get("id") == source_id:
            return s.get("label", source_id)
    return source_id


def _event_block(e, sources: list[sqlite3.Row], region: RegionConfig, changes: list[sqlite3.Row] | None) -> tuple[str, str]:
    d = json.loads(e["score_detail"] or "{}")
    golden = '<span style="background:#f1c40f;padding:1px 6px;border-radius:3px">🥇 黃金提案期</span> ' if d.get("golden") else ""
    links = "<br>".join(
        f'<a href="{html.escape(s["url"])}">{html.escape(s["title"][:60] or s["url"])}</a> <span style="color:#999">（{html.escape(_source_label(s["source"], region))}）</span>'
        for s in sources if s["url"]
    ) or "—"
    merch = {"yes": "有", "no": "沒有", "unknown": "未確認"}.get(e["has_merch"] or "unknown", "未確認")
    change_html = ""
    change_txt = ""
    if changes:
        items = "".join(
            f"<li>{FIELD_LABELS.get(c['field'], c['field'])}：{html.escape(c['old_value'] or '（未知）')} → <b>{html.escape(c['new_value'] or '（空）')}</b></li>"
            for c in changes
        )
        change_html = f'<div style="background:#fff4e5;padding:6px 10px;margin:6px 0;border-radius:4px">🔄 資訊更新：<ul style="margin:4px 0">{items}</ul></div>'
        change_txt = "  🔄 資訊更新：" + "；".join(
            f"{FIELD_LABELS.get(c['field'], c['field'])} {c['old_value'] or '（未知）'} → {c['new_value'] or '（空）'}" for c in changes
        ) + "\n"

    block = f"""
<div style="border-left:4px solid {'#c0392b' if d.get('tier') == 'core' else '#3498db'};padding:8px 14px;margin:14px 0;background:#fafafa">
  <div style="font-size:16px;font-weight:bold">{html.escape(e['name'])}
    <span style="float:right;font-size:20px;color:#2c3e50">{e['score']} 分</span></div>
  <div style="margin:4px 0">{golden}{_ip_badges(e, region)} <span style="color:#777">{TYPE_LABELS.get(e['event_type'] or 'other', '其他')}</span></div>
  {change_html}
  <table style="font-size:14px;border-collapse:collapse">
    {_row("日期", html.escape(_fmt_dates(e)) + f' <span style="color:#999">｜{html.escape(d.get("timing_label", ""))}</span>')}
    {_row("地點", html.escape(" ".join(x for x in [e['city'] or '', e['venue'] or ''] if x) or "未公布"))}
    {_row("主辦", html.escape(e['organizer'] or "未公布"))}
    {_row("票務", html.escape(e['ticket_info'] or "未公布"))}
    {_row("商品區", merch)}
    {_row("首次發現", html.escape((e['first_seen'] or '')[:10]))}
    {_row("評分", f"IP {d.get('ip', 0)}／時機 {d.get('timing', 0)}／規模 {d.get('scale', 0)}／商品 {d.get('merch', 0)}")}
    {_row("來源", links)}
  </table>
</div>"""

    text = (
        f"■ {e['name']}（{e['score']} 分）{' 🥇黃金提案期' if d.get('golden') else ''}\n"
        f"{change_txt}"
        f"  IP：{_ip_text(e, region)}\n"
        f"  日期：{_fmt_dates(e)}（{d.get('timing_label', '')}）\n"
        f"  地點：{' '.join(x for x in [e['city'] or '', e['venue'] or ''] if x) or '未公布'}\n"
        f"  主辦：{e['organizer'] or '未公布'}\n"
        f"  票務：{e['ticket_info'] or '未公布'}｜商品區：{merch}\n"
        f"  首次發現：{(e['first_seen'] or '')[:10]}\n"
        + "".join(f"  來源（{_source_label(s['source'], region)}）：{s['url']}\n" for s in sources if s["url"])
    )
    return block, text


def build_email(
    region: RegionConfig,
    new_events: list[sqlite3.Row],
    changed: list[tuple[sqlite3.Row, list[sqlite3.Row]]],
    sources_of,
    run_date: str,
    source_issues: list[str],
) -> EmailContent:
    new_sorted = sorted(new_events, key=lambda e: -(e["score"] or 0))
    changed_sorted = sorted(changed, key=lambda t: -(t[0]["score"] or 0))

    top = new_sorted[0] if new_sorted else (changed_sorted[0][0] if changed_sorted else None)
    parts = []
    if new_sorted:
        parts.append(f"{len(new_sorted)} 個新活動")
    if changed_sorted:
        parts.append(f"{len(changed_sorted)} 個活動有更新")
    subject = f"{region.email.get('subject_prefix', '[活動雷達]')} {'、'.join(parts)}"
    if top is not None:
        subject += f"｜最高分：{top['name'][:30]}（{top['score']}）"

    html_parts = [
        f'<div style="font-family:-apple-system,BlinkMacSystemFont,\'Noto Sans TC\',sans-serif;max-width:720px;color:#222">',
        f'<h2 style="margin-bottom:4px">活動雷達｜{html.escape(region.display_name)}｜{run_date}</h2>',
        '<div style="color:#777;font-size:13px">★ 紅色＝核心 IP；🥇＝距開展 60 天以上（黃金提案期）。依分數排序。</div>',
    ]
    text_parts = [f"活動雷達｜{region.display_name}｜{run_date}\n"]

    if new_sorted:
        html_parts.append(f"<h3>🆕 新活動（{len(new_sorted)}）</h3>")
        text_parts.append(f"\n=== 新活動（{len(new_sorted)}）===\n")
        for e in new_sorted:
            b, t = _event_block(e, sources_of(e["id"]), region, None)
            html_parts.append(b)
            text_parts.append(t + "\n")
    if changed_sorted:
        html_parts.append(f"<h3>🔄 已通知活動的資訊更新（{len(changed_sorted)}）</h3>")
        text_parts.append(f"\n=== 資訊更新（{len(changed_sorted)}）===\n")
        for e, chs in changed_sorted:
            b, t = _event_block(e, sources_of(e["id"]), region, chs)
            html_parts.append(b)
            text_parts.append(t + "\n")

    if source_issues:
        issues = "".join(f"<li>{html.escape(x)}</li>" for x in source_issues)
        html_parts.append(f'<div style="color:#999;font-size:12px;margin-top:20px">本次有來源未成功掃描：<ul>{issues}</ul></div>')
        text_parts.append("\n本次有來源未成功掃描：\n" + "\n".join(f"- {x}" for x in source_issues) + "\n")

    html_parts.append('<div style="color:#aaa;font-size:12px;margin-top:24px">此信由活動雷達自動產生，只寄給設定檔允許的內部收件人。</div></div>')
    return EmailContent(subject=subject, html="".join(html_parts), text="".join(text_parts))


def send_email(content: EmailContent, region: RegionConfig) -> list[str]:
    allowed = region.email.get("allowed_domains", [])
    max_r = int(region.email.get("max_recipients", 3))
    recipients = validate_addresses(os.environ.get("RADAR_RECIPIENTS", "").split(","), allowed, max_r)

    user = os.environ.get("GMAIL_USER", "").strip()
    password = os.environ.get("GMAIL_APP_PASSWORD", "").strip()
    if not user or not password:
        raise RecipientError("缺少 GMAIL_USER 或 GMAIL_APP_PASSWORD")
    validate_addresses([user], allowed, 1)  # 寄件人也必須是公司網域

    msg = EmailMessage()
    msg["Subject"] = content.subject
    msg["From"] = formataddr(("活動雷達", user))
    msg["To"] = ", ".join(recipients)
    msg.set_content(content.text)
    msg.add_alternative(content.html, subtype="html")

    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as s:
        s.login(user, password)
        # 明確指定收件人，避免任何標頭被額外解析成收件人
        s.send_message(msg, from_addr=user, to_addrs=recipients)
    return recipients
