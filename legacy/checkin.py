#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
湿热一瞬间 (shireyishunjian.com) 每日签到（=Discuz「每天登录」积分规则）自动化。

结论来源（实测）：
  * 站点是 Discuz! X5.0（PC 版目录 /main/）+ 自研 SPA（/wetty3/，接口 /wetty3api/，ASP.NET Core）。
  * 没有独立的“签到”按钮/接口；签到 = 后台积分规则「每天登录」，周期=每天、最多 1 次、奖励 人气 +2。
  * 只要“当天第一次以登录态请求站点”（登录动作本身即可，或带着 auth cookie 打开首页）就会结算。

本脚本做三件事：登录 -> 打开首页 -> 读取「我的积分」确认今天是否已结算。
用法：
    python checkin.py                                  # 默认账号见文件头部常量
    python checkin.py --user your_username --pass your_password  # 指定账号
    python checkin.py --dry-run                        # 只登录+检查，不额外访问首页
"""
from __future__ import annotations

import argparse
import datetime as _dt
import re
import sys

import requests
import urllib3
from urllib3.util import connection as _u3conn

try:  # Windows 控制台默认 GBK，强制按 UTF-8 输出中文
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # pragma: no cover
    pass

try:  # urllib3 2.x 里 HTTPSConnection 直接引用本模块的同名函数
    from urllib3 import connection as _u3conn_mod
except Exception:  # pragma: no cover
    _u3conn_mod = None

# --------------------------------------------------------------------------
# 站点参数
# --------------------------------------------------------------------------
DOMAIN = "www.shireyishunjian.com"
BASE = f"https://{DOMAIN}"
USERNAME = "your_username"
PASSWORD = "your_password"

# 本机 DNS 被污染（www 会解析到 199.16.x.x，连不上），所以直连 Cloudflare 边缘 IP，
# 但 TLS SNI / Host 仍用域名。多个 IP 轮询，任意一个可用即可。
EDGE_IPS = [
    "104.21.32.1",
    "188.114.96.1",
    "162.159.140.1",
    "104.26.0.1",
    "172.64.80.1",
]

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

# --------------------------------------------------------------------------
# DNS 绕行：TCP 连边缘 IP，SNI/Host 保持域名（证书校验正常通过）
# --------------------------------------------------------------------------
_CURRENT_IP = EDGE_IPS[0]
_orig_create_connection = _u3conn.create_connection


def _patched_create_connection(address, *args, **kwargs):
    host, port = address[0], address[1]
    if host == DOMAIN:
        return _orig_create_connection((_CURRENT_IP, port), *args, **kwargs)
    return _orig_create_connection(address, *args, **kwargs)


_u3conn.create_connection = _patched_create_connection
if _u3conn_mod is not None and hasattr(_u3conn_mod, "create_connection"):
    _u3conn_mod.create_connection = _patched_create_connection


def new_session() -> requests.Session:
    s = requests.Session()
    s.headers.update({
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Connection": "keep-alive",
    })
    return s


def get(s: requests.Session, path: str, **kw) -> requests.Response:
    return s.get(BASE + path, timeout=30, **kw)


def auto_pick_edge(s: requests.Session) -> bool:
    """挑一个能正常返回 200 的边缘 IP。"""
    global _CURRENT_IP
    for ip in EDGE_IPS:
        _CURRENT_IP = ip
        try:
            r = get(s, "/main/forum.php")
            if r.status_code == 200 and "Discuz" in r.text:
                print(f"[net] 使用边缘 IP {ip}")
                return True
        except Exception as exc:  # noqa: BLE001
            print(f"[net] {ip} 不可用: {exc}")
    return False


# --------------------------------------------------------------------------
# 1) 登录（Discuz 表单登录；这是目前唯一可用的登录入口）
# --------------------------------------------------------------------------
def login(s: requests.Session) -> bool:
    """Discuz 表单登录。后端 UCenter 的 PostgreSQL 服务偶发 503，因此重试 5 次。"""
    for attempt in range(1, 6):
        s.cookies.clear()
        r = get(s, "/main/forum.php")
        if r.status_code != 200:
            print(f"[login] 第 {attempt} 次：打开论坛首页失败 HTTP {r.status_code}")
            continue

        if re.search(r"action=logout", r.text):
            m = re.search(r"访问我的空间\">([^<]+)</a>", r.text)
            print(f"[login] 已经是登录态：{m.group(1) if m else '?'}")
            return True

        fh = re.search(r'name="formhash" value="([0-9a-f]+)"', r.text)
        if not fh:
            print(f"[login] 第 {attempt} 次：没取到 formhash")
            continue

        data = {
            "formhash": fh.group(1),
            "referer": f"{BASE}/main/",
            "loginfield": "username",
            "username": USERNAME,
            "password": PASSWORD,
            "questionid": "0",
            "answer": "",
            "cookietime": "2592000",
            "handlekey": "ls",       # 顶部快捷登录表单
            "quickforward": "yes",
        }
        r = s.post(
            BASE + "/main/member.php?mod=logging&action=login&loginsubmit=yes",
            data=data,
            headers={"Referer": BASE + "/main/forum.php",
                     "Content-Type": "application/x-www-form-urlencoded"},
            allow_redirects=False,
            timeout=30,
        )
        auth = s.cookies.get("0Xg2_2132_auth")
        print(f"[login] 第 {attempt} 次：POST HTTP {r.status_code}, auth cookie: {bool(auth)}")
        if auth:
            return True
        if r.status_code == 503:
            print("[login] UCenter 后端 503（已知偶发），重试…")
        time.sleep(0.8)
    return False


# --------------------------------------------------------------------------
# 2) 签到：打开首页（服务端在当天第一次登录态请求时结算「每天登录」）
# --------------------------------------------------------------------------
def touch_homepage(s: requests.Session) -> None:
    for path in ("/", "/main/forum.php"):
        r = get(s, path)
        print(f"[checkin] GET {path} -> HTTP {r.status_code}, {len(r.content)} bytes")


# --------------------------------------------------------------------------
# 3) 核对：读「我的积分」+「积分规则」记录
# --------------------------------------------------------------------------
def read_credits(s: requests.Session) -> dict:
    r = get(s, "/main/home.php?mod=spacecp&ac=credit&op=base")
    html = r.text
    out: dict = {"ok": r.status_code == 200}

    def num(label: str):
        m = re.search(r"<em>\s*" + label + r"\s*:?\s*</em>\s*([\d.]+)", html)
        return m.group(1) if m else None

    out["renqi"] = num("人气")
    out["gongxian"] = num("贡献")
    out["jifen"] = num("积分")

    # 积分记录里的「每天登录」行
    rows = re.findall(
        r"<td>\s*(?:人气|贡献|积分)\s*<span class=\"xi1\">([+\-]\d+)</span></td>\s*"
        r"<td>[^<]*?(\d+)</td>\s*<td>([^<]+)</td>\s*<td>([\d\-: ]+)</td>",
        html,
    )
    out["log"] = [{"delta": d, "after": a, "reason": rs.strip(), "time": t.strip()}
                  for d, a, rs, t in rows]
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--user", default=None, help="用户名")
    ap.add_argument("--pass", dest="password", default=None, help="密码")
    ap.add_argument("--dry-run", action="store_true", help="登录后不访问首页")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    global USERNAME, PASSWORD
    if args.user:
        USERNAME = args.user
    if args.password:
        PASSWORD = args.password
    print(f"[acct] 账号 {USERNAME}")
    if args.verbose:
        urllib3.disable_warnings()

    s = new_session()
    if not auto_pick_edge(s):
        print("[fatal] 所有边缘 IP 都不通")
        return 2

    if not login(s):
        return 3

    if not args.dry_run:
        touch_homepage(s)

    info = read_credits(s)
    if not info["ok"]:
        print("[check] 读取积分页失败")
        return 4

    today = _dt.datetime.now().strftime("%Y-%m-%d")
    signed_today = [row for row in info["log"]
                    if row["reason"] == "每天登录" and row["time"].startswith(today)]

    print("-" * 56)
    print(f"人气={info['renqi']}  贡献={info['gongxian']}  积分={info['jifen']}")
    for row in info["log"][:5]:
        print(f"  {row['time']}  {row['reason']}  {row['delta']} -> {row['after']}")
    print("-" * 56)
    if signed_today:
        row = signed_today[0]
        print(f"今日已签到：{row['time']} 人气{row['delta']}（当前 {info['renqi']}）")
        return 0
    print("今日未见「每天登录」奖励记录（可能尚未结算，或规则已调整）")
    return 1


if __name__ == "__main__":
    sys.exit(main())
