# -*- coding: utf-8 -*-
"""邮件通知：SMTP 发送执行结果（ssl / starttls / 明文三种模式）。"""
from __future__ import annotations

import smtplib
import ssl
import time
from email.message import EmailMessage
from email.utils import formataddr, formatdate

from .settings import MailConfig


class MailError(RuntimeError):
    """邮件发送失败。"""


def send_mail(cfg: MailConfig, subject: str, text: str,
              html: str | None = None, to: list[str] | None = None) -> list[str]:
    """发一封邮件，返回实际收件人列表。"""
    cfg.validate()
    recipients = to or cfg.recipients()
    if not recipients:
        raise MailError("没有收件人")

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr(("ShireAuto", cfg.sender or cfg.username))
    msg["To"] = ", ".join(recipients)
    msg["Date"] = formatdate(localtime=True)
    msg.set_content(text)
    if cfg.html and html:
        msg.add_alternative(html, subtype="html")

    try:
        if cfg.security == "ssl":
            ctx = ssl.create_default_context()
            with smtplib.SMTP_SSL(cfg.host, cfg.port, timeout=cfg.timeout, context=ctx) as smtp:
                if cfg.username:
                    smtp.login(cfg.username, cfg.password)
                smtp.send_message(msg, from_addr=cfg.sender or cfg.username, to_addrs=recipients)
        else:
            with smtplib.SMTP(cfg.host, cfg.port, timeout=cfg.timeout) as smtp:
                smtp.ehlo()
                if cfg.security == "starttls":
                    smtp.starttls(context=ssl.create_default_context())
                    smtp.ehlo()
                if cfg.username:
                    smtp.login(cfg.username, cfg.password)
                smtp.send_message(msg, from_addr=cfg.sender or cfg.username, to_addrs=recipients)
    except (smtplib.SMTPException, OSError) as exc:
        raise MailError(f"{type(exc).__name__}: {exc}") from exc
    return recipients


# ---------------------------------------------------------------------------
# 报告渲染
# ---------------------------------------------------------------------------
def _status_text(result) -> str:
    if not result.ok:
        return "失败"
    if result.new_checkin:
        return "签到成功"
    if result.signed_today:
        return "今日已签到"
    return "未结算"


def build_report(results: list, started: float, finished: float) -> tuple[str, str, str]:
    """返回 (subject, text, html)。"""
    ok = [r for r in results if r.ok]
    new = [r for r in results if r.ok and r.new_checkin]
    failed = [r for r in results if not r.ok]

    headline = f"{len(ok)}/{len(results)} 账号成功"
    if new:
        headline += f"，新增签到 {len(new)} 个"
    if failed:
        headline += f"，失败 {len(failed)} 个"

    stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(finished))
    subject = f"签到结果 {stamp}（{headline}）"

    lines = [
        f"执行时间：{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(started))} → "
        f"{time.strftime('%H:%M:%S', time.localtime(finished))}"
        f"（{round(finished - started, 1)}s）",
        f"汇总：{headline}",
        "",
    ]
    for r in results:
        before = r.before.renqi if r.before.renqi is not None else "-"
        after = r.after.renqi if r.after.renqi is not None else "-"
        lines.append(
            f"[{_status_text(r)}] {r.account}  人气 {before} → {after}"
            + (f"（{r.sign_time} +{r.delta}）" if r.signed_today else "")
            + (f"  错误：{r.error}" if r.error else "")
        )
        if r.steps:
            lines.append("    " + " | ".join(r.steps))
    text = "\n".join(lines)

    rows = "".join(
        "<tr>"
        f"<td>{_esc(r.account)}</td>"
        f"<td style='color:{'#c0392b' if not r.ok else ('#27ae60' if r.new_checkin else '#555')}'>"
        f"{_status_text(r)}</td>"
        f"<td align='right'>{r.before.renqi if r.before.renqi is not None else '-'}</td>"
        f"<td align='right'>{r.after.renqi if r.after.renqi is not None else '-'}</td>"
        f"<td>{_esc(r.sign_time or '-')}</td>"
        f"<td>{_esc(r.error or ('+' + str(r.delta) if r.signed_today else ''))}</td>"
        "</tr>"
        for r in results
    )
    html = f"""<html><body style="font-family:-apple-system,Segoe UI,Microsoft YaHei,sans-serif;color:#222">
<h3 style="margin:0 0 8px">{_esc(headline)}</h3>
<p style="color:#666;margin:0 0 12px">
{_esc(time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(started)))} → {_esc(time.strftime('%H:%M:%S', time.localtime(finished)))}
（{round(finished - started, 1)}s）</p>
<table cellspacing="0" cellpadding="8" style="border-collapse:collapse;font-size:13px">
<thead><tr style="background:#f4f6f8">
<th align="left">账号</th><th align="left">状态</th><th align="right">人气(前)</th>
<th align="right">人气(后)</th><th align="left">签到时间</th><th align="left">备注</th>
</tr></thead><tbody>{rows}</tbody></table>
<p style="color:#999;font-size:12px;margin-top:14px">ShireAuto · 每天登录 人气+2 · 每天仅结算一次</p>
</body></html>"""
    return subject, text, html


def _esc(value: object) -> str:
    return (str(value)
            .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
