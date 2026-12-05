# ShireAuto

湿热一瞬间（[shireyishunjian.com](https://www.shireyishunjian.com/)）**自动签到**工具：多账号、每账号独立配置文件、执行结果邮件通知。

> 站点没有"签到"按钮。它用的是 Discuz 后台积分规则「每天登录」：**每天 1 次，人气 +2**，当天第一次以登录态请求站点时由服务端结算。原理与实测证据见 [docs/findings.md](docs/findings.md)。

## 特性

- **多账号**：`accounts/` 下每个 `.yaml` 就是一个账号，互不影响，可单独启用/停用、单独覆盖超时等参数。
- **登录态写回账号文件**：登录成功的 cookie 直接存进 `accounts/<账号>.yaml` 的 `cookie:` 块，下次运行时先验一下再用，有效就跳过登录（少打一次登录请求，也少踩 UCenter 503）。
- **邮件通知**：`config/mail.yaml` 独立配置，SMTP（ssl / starttls / 明文）三选一，汇总一封邮件（含 HTML 表格）。支持"没有新签到就不发信"、"失败才发信"等策略。
- **幂等**：一天跑多少次都行，第二次起只会显示"今日已签到"，不会重复加分。
- **容错**：内置 DNS 污染绕行、登录重试、被临时锁定立即停止（不继续撞）。
- **可核对**：读取"签到前/签到后"人气与积分记录，邮件里直接给出 `人气 371 → 373`、结算时间。
- 零框架依赖：`requests` + `PyYAML`。

## 目录结构

```
ShireAuto/
├── run.py                     # 入口：python run.py
├── shireauto/
│   ├── cli.py                 # 命令行参数
│   ├── settings.py            # 读 config/ 与 accounts/
│   ├── client.py              # 登录 / 触发签到 / 读积分（含 DNS 绕行）
│   ├── notifier.py            # SMTP 发信 + 报告渲染
│   └── runner.py              # 多账号编排、写日志、发信策略
├── config/
│   ├── app.example.yaml       # 全局设置模板（边缘 IP、超时、重试…）
│   └── mail.example.yaml      # 邮件配置模板
├── accounts/
│   └── example.yaml           # 账号配置模板
├── tools/
│   └── smtp_sink.py           # 本地 SMTP 收件端，用来验证邮件链路
├── docs/findings.md           # 站点签到机制分析（含抓包/证据）
└── legacy/                    # 早期单账号脚本，仅供参考
```

## 安装

```bash
git clone <repo> && cd ShireAuto
pip install -r requirements.txt
```

需要 Python 3.10+（`X | None` 语法）。

## 配置

### 1. 账号：一个账号一个文件

```bash
cp accounts/example.yaml accounts/paigu_ya.yaml
```

```yaml
username: lumine
password: 你的密码
enabled: true          # false = 本次跳过
label: "荧"         # 邮件/日志里显示的名字

# 可选：这个账号单独指定收件人（不写就用 config/mail.yaml 的 to）
# notify:
#   enabled: true
#   to: [someone@example.com]
#   # enabled: false 表示这个账号完全不参与通知

# 可选：覆盖全局设置
# http_timeout: 45
```

文件名（不含扩展名）就是 `--account` 用的名字；`example.yaml`、以 `_` 开头的文件不会被加载。

### 2. 邮件：独立配置文件

```bash
cp config/mail.example.yaml config/mail.yaml
```

```yaml
enabled: true            # 模板里默认 false，填好凭据后再打开
host: smtp.qq.com
port: 465
security: ssl            # ssl | starttls | none
username: your@qq.com
password: "授权码"        # QQ/163 要填“客户端授权码”，不是登录密码
sender: ""               # 留空 = username
to: [your@qq.com]
subject_prefix: "[ShireAuto] "
skip_if_no_new_checkin: false   # true = 没有新签到就不发信
send_on_failure: true
html: true
```

常见 SMTP：

| 邮箱 | host | port | security |
|---|---|---|---|
| QQ / Foxmail | `smtp.qq.com` | 465 | ssl（密码填授权码） |
| 163 | `smtp.163.com` | 465 | ssl（授权码） |
| Gmail | `smtp.gmail.com` | 587 | starttls（App Password） |
| Outlook | `smtp.office365.com` | 587 | starttls |
| 本地调试 | `127.0.0.1` | 2525 | none |

不想要邮件就 `enabled: false`，或者运行时加 `--no-mail`。

### 3. 全局设置（可选）

```bash
cp config/app.example.yaml config/app.yaml
```

`app.yaml` 不存在时用代码内默认值（已适配本站）。可调：边缘 IP 列表、超时、重试次数、触发签到的访问路径、日志目录。

## 使用

```bash
python run.py                       # 全部启用的账号
python run.py --account paigu_ya    # 只跑一个（可重复 -a）
python run.py --dry-run             # 只登录+读积分，不访问首页
python run.py --no-mail             # 本次不发信
python run.py --no-cache            # 忽略账号文件里的 cookie，强制重新登录
python run.py --clear-cache         # 清掉所有账号文件里的 cookie 块
python run.py --list                # 看加载了哪些账号、邮件是否启用
python run.py --test-mail           # 只测邮件配置
```

输出示例：

```
== ShireAuto 开始：2 个账号 ==

-- [lumine] 荧 --
   结果：成功 人气 371 → 373，新签到 +2，3.1s
     · 边缘 IP 104.21.32.1 | 签到前 人气=371 | 登录成功 | GET / -> 200 | GET /main/forum.php -> 200

-- [Aether] 空 --
   结果：成功 人气 6 → 6，今日已签到，3.4s
...
[log] 已写入 logs/run-20261206-033500.log
[mail] 已发送给：paigu_ya@foxmail.com
完成：2/2 成功，用时 6.2s；邮件已发
```

退出码：`0` 全部成功，`1` 有账号失败，`2` 配置错误，`3` 邮件测试失败 —— 方便接任务计划/监控。

## 本地验证邮件链路

没有真实邮箱也能验证通知功能：

```bash
python tools/smtp_sink.py --port 2525 --out logs/mail_sink
# 另一个窗口：config/mail.yaml 指到 127.0.0.1:2525 / security: none
python run.py
ls logs/mail_sink/*.eml     # 收到的邮件（.eml，可直接用邮件客户端打开）
```

## 登录态（cookie 写回账号文件）

第一次成功登录后，cookie 会直接追加到该账号的配置文件里：

```yaml
# accounts/lumine.yaml
username: lumine
password: 你的密码
enabled: true
label: "荧"

cookie:
  saved_at: 1796501313
  0Xg2_2132_auth: "e03fcNaM9LN5..."
  0Xg2_2132_saltkey: "qIIz5u3N"
  ...
```

运行表现：

```bash
python run.py            # 第 1 次：登录成功（已写入账号文件）
python run.py            # 第 2 次：复用本地 cookie（未重新登录）
```

规则：

- 每次运行先用账号文件里的 cookie 请求一次 `/main/forum.php`，页面出现「退出」链接才算有效；
- 失效（改密码 / 被踢下线 / 过期）会自动清掉那段 `cookie:` 并重新登录、重新写入，不会卡住；
- `cookie_ttl`（默认 7 天）到期后强制重新登录；
- `cookie_persist: false` 或 `--no-cache` 可以关掉它；`--clear-cache` 会删掉账号文件里的 `cookie:` 块；
- 那段 `cookie:` 由工具自动维护（整体覆盖），别在里面手写注释，手写内容请放在它上面。

## 定时运行

**Windows 任务计划**（每天 08:05）：

```powershell
schtasks /Create /TN ShireAuto /SC DAILY /ST 08:05 /TR "python D:\path\to\ShireAuto\run.py" /F
```

**Linux / macOS cron**（每天 08:05）：

```cron
5 8 * * * cd /path/to/ShireAuto && /usr/bin/python3 run.py >> logs/cron.log 2>&1
```

一天跑多次也无所谓：只有当天第一次会真正加分。

## 已知问题

| 现象 | 原因 | 处理 |
|---|---|---|
| `所有 Cloudflare 边缘 IP 都不可用` | 本机 DNS 把域名解析到 `199.16.x.x`（污染） | 换 `config/app.yaml` 里的 `edge_ips`，或改用代理 |
| 登录偶发 `HTTP 503 … pg-connection-limits` | 站点自研 UCenter 的 PostgreSQL 主机名解析失败 | 已内置重试（默认 5 次） |
| `密码错误次数过多，请 15 分钟后重新登录` | Discuz 按 IP 锁定，5 次左右密码错误就触发 | 脚本会立即停止；等 15 分钟再跑。**不要用错密码反复试** |
| 新前端 `/wetty3api/login` 返回 400 | 该账号 `emailVerified:false`，新 SPA 要邮箱验证/OOBE | 走 Discuz 表单登录（本工具已如此实现） |

## 安全提醒

`accounts/*.yaml` 和 `config/mail.yaml` 里是**明文密码**，已在 `.gitignore` 中排除。在服务器上建议：

```bash
chmod 600 accounts/*.yaml config/mail.yaml
```

## 免责

仅供个人账号自动签到使用；请自行确认账号安全与站点使用规则。
