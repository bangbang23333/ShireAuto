# -*- coding: utf-8 -*-
"""命令行入口。"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .notifier import MailError, send_mail
from .runner import run_all
from .settings import (ConfigError, load_accounts, load_app, load_mail,
                       write_account_cookie)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="ShireAuto",
        description="湿热一瞬间自动签到（Discuz「每天登录」积分规则）",
    )
    p.add_argument("--account", "-a", action="append", default=None,
                   help="只跑指定账号（文件名或用户名），可重复；默认全部")
    p.add_argument("--dry-run", action="store_true", help="只登录并读取积分，不访问首页")
    p.add_argument("--no-mail", action="store_true", help="本次不发邮件")
    p.add_argument("--no-cache", action="store_true",
                   help="本次不读取也不写入 cookie 缓存，强制重新登录")
    p.add_argument("--clear-cache", action="store_true",
                   help="删除所有账号的登录态缓存后退出")
    p.add_argument("--list", action="store_true", help="列出已加载的账号后退出")
    p.add_argument("--test-mail", action="store_true", help="只测试邮件配置能否发出")
    p.add_argument("--root", default=None, help="项目根目录（默认当前目录）")
    p.add_argument("--version", action="version", version=f"ShireAuto {__version__}")
    return p


def main(argv: list[str] | None = None) -> int:
    # Windows 控制台默认 GBK，统一改成 UTF-8，避免中文输出乱码
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except Exception:  # noqa: BLE001
            pass

    args = build_parser().parse_args(argv)
    root = Path(args.root).resolve() if args.root else Path.cwd()

    try:
        app = load_app(root)
        mail = load_mail(root)
        accounts = load_accounts(root, args.account)
    except ConfigError as exc:
        print(f"[配置错误] {exc}", file=sys.stderr)
        return 2

    if args.clear_cache:
        removed = 0
        for acc in accounts:
            if acc.source and acc.cookie:
                if write_account_cookie(Path(acc.source), {}, 0):
                    removed += 1
        print(f"[cache] 已清除 {removed} 个账号文件里的 cookie 块")
        return 0

    if args.no_cache:
        app.cookie_persist = False
        print("[cache] --no-cache：本次不读取也不写回账号文件里的 cookie")

    if args.list:
        print(f"项目根目录：{root}")
        print(f"站点：{app.base_url}")
        print(f"邮件通知：{'已启用' if mail.enabled else '未启用'}"
              + (f"（{mail.host}:{mail.port}/{mail.security}，收件人 {len(mail.recipients())} 个）"
                 if mail.enabled else ""))
        print(f"账号（{len(accounts)}）：")
        for acc in accounts:
            state = "启用" if acc.enabled else "停用"
            print(f"  - {acc.name:<20} {acc.username:<16} [{state}] {acc.source}")
        return 0

    if args.test_mail:
        try:
            subject, text, html = build_test_message()
            used = send_mail(mail, mail.subject_prefix + subject, text, html)
            print(f"[mail] 测试邮件已发送：{', '.join(used)}")
            return 0
        except (ConfigError, MailError) as exc:
            print(f"[mail] 测试失败：{exc}", file=sys.stderr)
            return 3

    accounts = [a for a in accounts if a.enabled]
    if not accounts:
        print("[配置错误] 没有启用的账号（accounts/*.yaml 里 enabled: false？）", file=sys.stderr)
        return 2

    return run_all(app, mail, accounts, dry_run=args.dry_run,
                   send_mail_enabled=not args.no_mail)


def build_test_message():
    import time
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    subject = f"邮件配置测试 {stamp}"
    text = f"这是一封来自 ShireAuto 的测试邮件。\n发送时间：{stamp}\n收到即说明 SMTP 配置可用。"
    html = (f"<html><body style='font-family:Microsoft YaHei,sans-serif'>"
            f"<h3>ShireAuto 邮件配置正常</h3><p>发送时间：{stamp}</p></body></html>")
    return subject, text, html
