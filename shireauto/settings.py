# -*- coding: utf-8 -*-
"""配置加载：全局设置 / 邮件设置 / 每账号一个独立配置文件。"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

# ---------------------------------------------------------------------------
# 默认值（config/app.yaml 里没有的项用这里兜底）
# ---------------------------------------------------------------------------
DEFAULT_APP: dict[str, Any] = {
    "domain": "www.shireyishunjian.com",
    # 本机 DNS 解析被污染，必须直连 Cloudflare 边缘 IP（TLS 仍用域名做 SNI）
    "edge_ips": [
        "104.21.32.1",
        "188.114.96.1",
        "162.159.140.1",
        "104.26.0.1",
        "172.64.80.1",
    ],
    "user_agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"),
    "http_timeout": 30,
    "login_retries": 5,
    "retry_delay": 0.8,          # 秒，失败重试间隔
    "cookietime": 2592000,       # 登录 cookie 有效期（秒），30 天
    "visit_paths": ["/", "/main/forum.php"],   # 签到触发路径（按顺序访问）
    "log_dir": "logs",
}

DEFAULT_MAIL: dict[str, Any] = {
    "enabled": False,
    "host": "smtp.example.com",
    "port": 465,
    "security": "ssl",           # ssl | starttls | none
    "username": "",
    "password": "",
    "sender": "",                # 发件人，留空则用 username
    "to": [],                    # 收件人列表
    "subject_prefix": "[ShireAuto]",
    "timeout": 20,
    "skip_if_no_new_checkin": False,   # 本次没有任何新签到时不发信
    "send_on_failure": True,           # 有账号失败时是否也发信
    "html": True,
}


class ConfigError(RuntimeError):
    """配置文件缺失或格式错误。"""


@dataclass
class Account:
    name: str                    # 文件名（不含扩展名），用于 --account 过滤
    username: str
    password: str
    enabled: bool = True
    label: str = ""
    notify: dict[str, Any] = field(default_factory=dict)   # 账号级邮件覆盖
    overrides: dict[str, Any] = field(default_factory=dict)  # 账号级 app 覆盖
    source: Path | None = None

    @property
    def display(self) -> str:
        return self.label or self.username


@dataclass
class AppConfig:
    domain: str
    edge_ips: list[str]
    user_agent: str
    http_timeout: int
    login_retries: int
    retry_delay: float
    cookietime: int
    visit_paths: list[str]
    log_dir: Path

    @property
    def base_url(self) -> str:
        return f"https://{self.domain}"


@dataclass
class MailConfig:
    enabled: bool
    host: str
    port: int
    security: str
    username: str
    password: str
    sender: str
    to: list[str]
    subject_prefix: str
    timeout: int
    skip_if_no_new_checkin: bool
    send_on_failure: bool
    html: bool

    def recipients(self) -> list[str]:
        return [x for x in (self.to or []) if x]

    def validate(self) -> None:
        problems = []
        if not self.host:
            problems.append("host 未填写")
        if self.security not in ("ssl", "starttls", "none"):
            problems.append(f"security 只能是 ssl/starttls/none，当前是 {self.security!r}")
        if self.security != "none" and not self.username:
            problems.append("需要认证但 username 未填写")
        if not self.recipients():
            problems.append("to 收件人列表为空")
        if problems:
            raise ConfigError("邮件配置有问题：" + "；".join(problems))


def _read_yaml(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ConfigError(f"找不到配置文件：{path}") from exc
    try:
        data = yaml.safe_load(raw) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path.name} YAML 解析失败：{exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path.name} 顶层必须是键值对")
    return data


def _merge(base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    out.update(extra or {})
    return out


def load_app(root: Path) -> AppConfig:
    """config/app.yaml 优先，没有就用内置默认值。"""
    path = root / "config" / "app.yaml"
    data = _merge(DEFAULT_APP, _read_yaml(path) if path.exists() else {})
    return AppConfig(
        domain=str(data["domain"]),
        edge_ips=[str(x) for x in data["edge_ips"]],
        user_agent=str(data["user_agent"]),
        http_timeout=int(data["http_timeout"]),
        login_retries=int(data["login_retries"]),
        retry_delay=float(data["retry_delay"]),
        cookietime=int(data["cookietime"]),
        visit_paths=[str(x) for x in data["visit_paths"]],
        log_dir=(root / str(data["log_dir"])),
    )


def load_mail(root: Path) -> MailConfig:
    """config/mail.yaml 是独立的一封配置文件；不存在则视为未启用。"""
    path = root / "config" / "mail.yaml"
    if not path.exists():
        data = dict(DEFAULT_MAIL)
    else:
        data = _merge(DEFAULT_MAIL, _read_yaml(path))
    to = data.get("to") or []
    if isinstance(to, str):
        to = [to]
    sender = str(data.get("sender") or data.get("username") or "")
    return MailConfig(
        enabled=bool(data["enabled"]),
        host=str(data["host"]),
        port=int(data["port"]),
        security=str(data["security"]).lower(),
        username=str(data.get("username") or ""),
        password=str(data.get("password") or ""),
        sender=sender,
        to=[str(x) for x in to],
        subject_prefix=str(data.get("subject_prefix") or ""),
        timeout=int(data.get("timeout") or 20),
        skip_if_no_new_checkin=bool(data.get("skip_if_no_new_checkin")),
        send_on_failure=bool(data.get("send_on_failure", True)),
        html=bool(data.get("html", True)),
    )


_RESERVED_KEYS = {"username", "password", "enabled", "label", "notify"}


def load_accounts(root: Path, only: list[str] | None = None) -> list[Account]:
    """accounts/ 下每个 yaml 就是一个账号；example.yaml 只作模板不加载。"""
    acc_dir = root / "accounts"
    if not acc_dir.is_dir():
        raise ConfigError(f"找不到账号目录：{acc_dir}")

    files = sorted(p for p in acc_dir.glob("*.y*ml")
                   if not p.stem.startswith(("example", "_")))
    if not files:
        raise ConfigError(f"{acc_dir} 里没有任何账号配置文件（可复制 example.yaml）")

    app_known = set(DEFAULT_APP)
    accounts: list[Account] = []
    for path in files:
        data = _read_yaml(path)
        username = str(data.get("username") or "").strip()
        password = str(data.get("password") or "")
        if not username or not password:
            raise ConfigError(f"{path.name} 缺少 username 或 password")

        notify = data.get("notify") or {}
        if not isinstance(notify, dict):
            raise ConfigError(f"{path.name} 的 notify 必须是键值对")

        overrides = {k: v for k, v in data.items()
                     if k not in _RESERVED_KEYS and k in app_known}

        accounts.append(Account(
            name=path.stem,
            username=username,
            password=password,
            enabled=bool(data.get("enabled", True)),
            label=str(data.get("label") or ""),
            notify=notify,
            overrides=overrides,
            source=path,
        ))

    if only:
        wanted = {x.strip() for x in only if x and x.strip()}
        picked = [a for a in accounts if a.name in wanted or a.username in wanted]
        missing = wanted - {a.name for a in picked} - {a.username for a in picked}
        if missing:
            raise ConfigError("未找到账号配置：" + ", ".join(sorted(missing)))
        return picked
    return accounts


def apply_account_overrides(app: AppConfig, account: Account) -> AppConfig:
    """账号文件里可以覆盖全局 app 设置（如单独的超时）。"""
    if not account.overrides:
        return app
    data = {
        "domain": app.domain,
        "edge_ips": app.edge_ips,
        "user_agent": app.user_agent,
        "http_timeout": app.http_timeout,
        "login_retries": app.login_retries,
        "retry_delay": app.retry_delay,
        "cookietime": app.cookietime,
        "visit_paths": app.visit_paths,
        "log_dir": str(app.log_dir),
    }
    data.update(account.overrides)
    return AppConfig(
        domain=str(data["domain"]),
        edge_ips=[str(x) for x in data["edge_ips"]],
        user_agent=str(data["user_agent"]),
        http_timeout=int(data["http_timeout"]),
        login_retries=int(data["login_retries"]),
        retry_delay=float(data["retry_delay"]),
        cookietime=int(data["cookietime"]),
        visit_paths=[str(x) for x in data["visit_paths"]],
        log_dir=Path(data["log_dir"]) if Path(str(data["log_dir"])).is_absolute()
        else app.log_dir,
    )
