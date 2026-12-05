# -*- coding: utf-8 -*-
"""站点交互：DNS 绕行、登录、触发签到、读取积分。

站点结论（详见 docs/findings.md）：
  * 湿热一瞬间是 Discuz! X5.0，PC 版在 /main/ 下。
  * 没有“签到”按钮/接口；签到 = 后台积分规则「每天登录」：周期 每天、最多 1 次、人气 +2。
  * 当天第一次以登录态请求站点时由服务端结算，登录 POST 本身就会结算。
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from pathlib import Path

import requests
from urllib3.util import connection as _u3conn

try:  # urllib3 2.x 内部同名函数
    from urllib3 import connection as _u3conn_mod
except Exception:  # pragma: no cover
    _u3conn_mod = None

from .settings import Account, AppConfig, write_account_cookie

_orig_create_connection = _u3conn.create_connection
_current_ip: str | None = None
_domain: str | None = None


def _patched_create_connection(address, *args, **kwargs):
    """TCP 连到边缘 IP，但 pool 的 host 仍是域名 → SNI / 证书校验正常。"""
    if _current_ip and _domain and address[0] == _domain:
        return _orig_create_connection((_current_ip, address[1]), *args, **kwargs)
    return _orig_create_connection(address, *args, **kwargs)


_u3conn.create_connection = _patched_create_connection
if _u3conn_mod is not None and hasattr(_u3conn_mod, "create_connection"):
    _u3conn_mod.create_connection = _patched_create_connection


def use_edge(ip: str) -> None:
    global _current_ip
    _current_ip = ip


def set_domain(domain: str) -> None:
    global _domain
    _domain = domain


class ShireError(RuntimeError):
    """站点交互失败。"""


@dataclass
class Credits:
    renqi: int | None = None      # 人气
    gongxian: int | None = None   # 贡献
    jifen: int | None = None      # 积分


@dataclass
class SignRecord:
    delta: str
    after: int | None
    reason: str
    time: str


@dataclass
class CheckinResult:
    account: str
    ok: bool = False
    error: str = ""
    before: Credits = field(default_factory=Credits)
    after: Credits = field(default_factory=Credits)
    signed_today: bool = False
    sign_time: str = ""
    delta: int = 0
    new_checkin: bool = False
    duration: float = 0.0
    steps: list[str] = field(default_factory=list)
    records: list[SignRecord] = field(default_factory=list)


class ShireClient:
    def __init__(self, app: AppConfig, account: Account):
        self.app = app
        self.account = account
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": app.user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Connection": "keep-alive",
        })

    # -- 基础 -------------------------------------------------------------
    def _url(self, path: str) -> str:
        return self.app.base_url + path

    def _get(self, path: str, **kw) -> requests.Response:
        return self.session.get(self._url(path), timeout=self.app.http_timeout, **kw)

    def pick_edge(self) -> str:
        """挑一个能正常返回论坛首页的边缘 IP。"""
        set_domain(self.app.domain)
        for ip in self.app.edge_ips:
            use_edge(ip)
            try:
                r = self._get("/main/forum.php")
                if r.status_code == 200 and "Discuz" in r.text:
                    return ip
            except Exception:  # noqa: BLE001
                continue
        raise ShireError("所有 Cloudflare 边缘 IP 都不可用，检查网络或 config/app.yaml 的 edge_ips")

    # -- 登录态（直接存在账号文件里）--------------------------------------
    def save_session_cache(self) -> None:
        """登录成功后把 cookie 写回 accounts/<账号>.yaml 的 cookie: 块。"""
        if not self.app.cookie_persist or not self.account.source:
            return
        pairs = {c.name: c.value for c in self.session.cookies}
        if not pairs:
            return
        created = int(time.time())
        if write_account_cookie(Path(self.account.source), pairs, created):
            self.account.cookie = dict(pairs)
            self.account.cookie_saved_at = created

    def clear_session_cache(self) -> None:
        if not self.account.source:
            return
        if write_account_cookie(Path(self.account.source), {}, 0):
            self.account.cookie = {}
            self.account.cookie_saved_at = 0

    def try_cached_session(self) -> bool:
        """用账号文件里保存的 cookie 直接验一下是否还有效。"""
        if not self.account.cookie or not self.account.source:
            return False
        if self.app.cookie_ttl and self.account.cookie_saved_at:
            if time.time() - self.account.cookie_saved_at > self.app.cookie_ttl:
                self.clear_session_cache()      # 太旧了，丢弃后重新登录
                return False

        for name, value in self.account.cookie.items():
            self.session.cookies.set(name, value, domain=self.app.domain, path="/")

        try:
            r = self._get("/main/forum.php")
        except Exception:  # noqa: BLE001
            self.session.cookies.clear()
            return False
        if r.status_code == 200 and re.search(r"action=logout", r.text):
            return True
        # cookie 失效（改过密码 / 被踢 / 过期），清掉走正常登录
        self.session.cookies.clear()
        self.clear_session_cache()
        return False

    # -- 登录 -------------------------------------------------------------
    def login(self) -> str:
        """登录；返回 'ok' / 'already' / 'cached'。UCenter 后端偶发 503，故做重试。"""
        if self.try_cached_session():
            return "cached"

        last = ""
        for _attempt in range(1, self.app.login_retries + 1):
            self.session.cookies.clear()
            r = self._get("/main/forum.php")
            if r.status_code != 200:
                last = f"论坛首页 HTTP {r.status_code}"
                time.sleep(self.app.retry_delay)
                continue

            if re.search(r"action=logout", r.text):
                return "already"

            m = re.search(r'name="formhash" value="([0-9a-f]+)"', r.text)
            if not m:
                last = "首页没找到 formhash"
                time.sleep(self.app.retry_delay)
                continue

            body = (
                "formhash={0}&referer={1}&loginfield=username&username={2}"
                "&password={3}&questionid=0&answer=&cookietime={4}"
                "&handlekey=ls&quickforward=yes"
            ).format(
                m.group(1),
                requests.utils.quote(self.app.base_url + "/main/", safe=""),
                requests.utils.quote(self.account.username, safe=""),
                requests.utils.quote(self.account.password, safe=""),
                self.app.cookietime,
            )
            r = self.session.post(
                self._url("/main/member.php?mod=logging&action=login&loginsubmit=yes"),
                data=body,
                headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Referer": self.app.base_url + "/main/forum.php",
                },
                allow_redirects=False,
                timeout=self.app.http_timeout,
            )
            if self.session.cookies.get("0Xg2_2132_auth"):
                self.save_session_cache()
                return "ok"
            detail = _extract_error(r.text)
            # 密码错误次数过多会按 IP 临时锁定 15 分钟，此时重试只会延长锁定
            if "次数过多" in detail or "分钟后再" in detail:
                raise ShireError(f"账号/IP 被临时锁定，稍后再试：{detail}")
            last = f"HTTP {r.status_code}" + (f"（{detail}）" if detail else "")
            if r.status_code == 503:
                last += " UCenter 后端 503，重试"
            time.sleep(self.app.retry_delay)
        raise ShireError(f"登录失败，重试 {self.app.login_retries} 次：{last}")

    # -- 签到 -------------------------------------------------------------
    def touch_homepage(self) -> list[str]:
        steps = []
        for path in self.app.visit_paths:
            r = self._get(path)
            steps.append(f"GET {path} -> {r.status_code}")
            if r.status_code >= 400:
                raise ShireError(f"访问 {path} 返回 {r.status_code}")
        return steps

    # -- 读取积分 ---------------------------------------------------------
    def read_public_credits(self) -> Credits:
        """游客视角读空间页，作为“签到前”的基线。"""
        r = self._get("/main/home.php?mod=space&username="
                      + requests.utils.quote(self.account.username))
        if r.status_code != 200:
            return Credits()
        return _parse_public(r.text)

    def read_credits(self) -> tuple[Credits, list[SignRecord]]:
        r = self._get("/main/home.php?mod=spacecp&ac=credit&op=base")
        if r.status_code != 200:
            raise ShireError(f"读取积分页失败 HTTP {r.status_code}")
        return _parse_credit_page(r.text)


# ---------------------------------------------------------------------------
# 解析
# ---------------------------------------------------------------------------
_ERROR_HINTS = ("密码错误", "登录失败", "安全问题", "验证码", "禁止", "不存在", "次数过多", "已被")


def _extract_error(html: str) -> str:
    """从 Discuz 返回的登录页面里抠出真正的原因（密码错/验证码/禁止登录等）。"""
    if not html:
        return ""
    m = re.search(r'<div class="alert_(?:error|info)">(.*?)</div>', html, re.S)
    text = m.group(1) if m else html
    text = re.sub(r"<[^>]+>", " ", text)
    text = " ".join(text.split())
    hints = "|".join(_ERROR_HINTS)
    # 只取不含 ; { } ( ) 的片段，避免把页面里的 JS 一起带出来
    m2 = re.search(r"[^<>{};()]{0,16}(?:%s)[^<>{};()]{0,26}" % hints, text)
    if not m2:
        return ""
    return re.sub(r"\s*\bif\b.*$", "", m2.group(0)).strip(" ·|,，")


def _num(text: str, pattern: str) -> int | None:
    m = re.search(pattern, text)
    if not m:
        return None
    try:
        return int(float(m.group(1)))
    except (TypeError, ValueError):
        return None


def _parse_public(html: str) -> Credits:
    # <li>积分: <a ...>54</a></li> <li>贡献: <a ...>50</a> <li>人气: <a ...>373</a>
    return Credits(
        jifen=_num(html, r"积分:\s*<a[^>]*>(\d+)</a>"),
        gongxian=_num(html, r"贡献:\s*<a[^>]*>(\d+)</a>"),
        renqi=_num(html, r"人气:\s*<a[^>]*>(\d+)</a>"),
    )


def _parse_credit_page(html: str) -> tuple[Credits, list[SignRecord]]:
    credits = Credits(
        renqi=_num(html, r"<em>\s*人气\s*:?\s*</em>\s*([\d.]+)"),
        gongxian=_num(html, r"<em>\s*贡献\s*:?\s*</em>\s*([\d.]+)"),
        jifen=_num(html, r"<em>\s*积分\s*:?\s*</em>\s*([\d.]+)"),
    )
    records = []
    for delta, after, reason, ts in re.findall(
        r'<td>\s*(?:人气|贡献|积分)\s*<span class="xi1">([+\-]\d+)</span></td>\s*'
        r"<td>[^<]*?(\d+)</td>\s*<td>([^<]+)</td>\s*<td>([\d\-: ]+)</td>",
        html,
    ):
        records.append(SignRecord(delta=delta, after=int(after),
                                  reason=reason.strip(), time=ts.strip()))
    return credits, records


# ---------------------------------------------------------------------------
# 单个账号的完整流程
# ---------------------------------------------------------------------------
def run_account(app: AppConfig, account: Account, dry_run: bool = False) -> CheckinResult:
    res = CheckinResult(account=account.name)
    started = time.time()
    client = ShireClient(app, account)
    try:
        ip = client.pick_edge()
        res.steps.append(f"边缘 IP {ip}")

        res.before = client.read_public_credits()
        res.steps.append(f"签到前 人气={res.before.renqi}")

        status = client.login()
        label = {"already": "已是登录态", "cached": "复用本地 cookie（未重新登录）"}.get(status)
        if not label:
            label = "登录成功" + ("（已写入账号文件）" if app.cookie_persist else "")
        res.steps.append(label)

        if dry_run:
            res.steps.append("dry-run：跳过首页访问")
        else:
            res.steps.extend(client.touch_homepage())

        res.after, res.records = client.read_credits()
        today = time.strftime("%Y-%m-%d")
        for rec in res.records:
            if rec.reason == "每天登录" and rec.time.startswith(today):
                res.signed_today = True
                res.sign_time = rec.time
                digits = rec.delta.lstrip("+-")
                res.delta = int(digits) if digits.isdigit() else 0
                break

        if res.before.renqi is not None and res.after.renqi is not None:
            res.new_checkin = res.after.renqi > res.before.renqi
        else:
            res.new_checkin = res.signed_today

        res.ok = True
    except Exception as exc:  # noqa: BLE001
        res.ok = False
        res.error = f"{type(exc).__name__}: {exc}"
    finally:
        res.duration = round(time.time() - started, 2)
    return res
