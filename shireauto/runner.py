# -*- coding: utf-8 -*-
"""编排：逐个账号执行 → 汇总 → 写日志 → 发邮件。"""
from __future__ import annotations

import time
from pathlib import Path

from .client import CheckinResult, run_account
from .notifier import MailError, build_report, send_mail
from .settings import (Account, AppConfig, ConfigError, MailConfig,
                       apply_account_overrides)


def _mail_recipients(mail: MailConfig, accounts: list[Account], results: list[CheckinResult]) -> list[str]:
    """全局收件人 + 各账号 notify.to（账号里 enabled: false 则不参与）。"""
    addrs: list[str] = list(mail.recipients())
    for acc, res in zip(accounts, results):
        notify = acc.notify or {}
        if notify.get("enabled") is False:
            continue
        extra = notify.get("to") or []
        if isinstance(extra, str):
            extra = [extra]
        addrs.extend(str(x) for x in extra if x)
    seen, out = set(), []
    for addr in addrs:
        low = addr.strip().lower()
        if low and low not in seen:
            seen.add(low)
            out.append(addr.strip())
    return out


def run_all(app: AppConfig, mail: MailConfig, accounts: list[Account],
            dry_run: bool = False, send_mail_enabled: bool = True) -> int:
    started = time.time()
    results: list[CheckinResult] = []

    print(f"== ShireAuto 开始：{len(accounts)} 个账号"
          + ("（dry-run）" if dry_run else "") + " ==")
    for acc in accounts:
        acc_app = apply_account_overrides(app, acc)
        print(f"\n-- [{acc.name}] {acc.display} --")
        res = run_account(acc_app, acc, dry_run=dry_run)
        results.append(res)
        if res.ok:
            flag = "新签到 +%d" % res.delta if res.new_checkin else (
                "今日已签到" if res.signed_today else "未结算")
            print(f"   结果：成功 人气 {res.before.renqi} → {res.after.renqi}，{flag}，{res.duration}s")
        else:
            print(f"   结果：失败 {res.error}")
        for step in res.steps:
            print(f"     · {step}")

    finished = time.time()
    subject, text, html = build_report(results, started, finished)
    print("\n" + "=" * 60)
    print(subject)
    print("-" * 60)
    print(text)

    _write_log(app.log_dir, subject, text)

    sent = None
    if not send_mail_enabled:
        print("\n[mail] 已通过 --no-mail 跳过")
    elif not mail.enabled:
        print("\n[mail] config/mail.yaml 未启用（enabled: false），跳过发送")
    else:
        has_new = any(r.new_checkin for r in results)
        all_failed = all(not r.ok for r in results)
        if mail.skip_if_no_new_checkin and not has_new:
            print("\n[mail] 本次没有新签到，按 skip_if_no_new_checkin 跳过")
        elif all_failed and not mail.send_on_failure:
            print("\n[mail] 全部失败且 send_on_failure=false，跳过")
        else:
            recipients = _mail_recipients(mail, accounts, results)
            try:
                used = send_mail(mail, mail.subject_prefix + subject, text, html, to=recipients)
                sent = used
                print(f"\n[mail] 已发送给：{', '.join(used)}")
            except (MailError, ConfigError) as exc:
                print(f"\n[mail] 发送失败：{exc}")

    ok = sum(1 for r in results if r.ok)
    print(f"\n完成：{ok}/{len(results)} 成功，用时 {round(finished - started, 1)}s"
          + ("；邮件已发" if sent else ""))
    return 0 if ok == len(results) else 1


def _write_log(log_dir: Path, subject: str, text: str) -> Path | None:
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        path = log_dir / f"run-{time.strftime('%Y%m%d-%H%M%S')}.log"
        path.write_text(subject + "\n\n" + text + "\n", encoding="utf-8")
        print(f"\n[log] 已写入 {path}")
        return path
    except OSError as exc:
        print(f"\n[log] 写日志失败：{exc}")
        return None
