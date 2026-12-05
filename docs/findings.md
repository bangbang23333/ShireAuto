# 湿热一瞬间（shireyishunjian.com）签到机制分析

分析时间：2026-12-06 03:1x–03:3x（Asia/Shanghai），测试账号 `zhuqiu`（uid 775167）。

## 一、结论：站点没有"签到"按钮，签到 = Discuz 积分规则「每天登录」

后台「积分规则」页（`/main/home.php?mod=spacecp&ac=credit&op=rule`）里明确写着：

| 动作名称 | 周期 | 周期内最多奖励次数 | 贡献 | 人气 |
|---|---|---|---|---|
| 每天登录 | 每天 | **1** | 0 | **+2** |
| 发表主题 | 每天 | 5 | 0 | +10 |
| 发表回复 | 每天 | 10 | 0 | +1 |
| 加精华 | 每天 | 不限 | +5 | 0 |
| … | | | | |

站点所有页面（PC 版 `/main/`、SPA `/wetty3/`、工具盒 `/tools/wettybox/`）都**没有任何"签到/打卡"字样、按钮或独立接口**。
所谓"打开首页自动签到"，实际是 Discuz 在**当天第一次以登录态请求站点**时结算这条「每天登录」规则（登录 POST 本身也会立即结算）。

## 二、实测证据

`/main/home.php?mod=spacecp&ac=credit&op=base` 的「积分记录」：

```
2026-12-06 03:22:42  积分规则  人气 +2  变更后 人气 6   每天登录
2026-11-07 19:01:11  积分规则  人气 +2  变更后 人气 4   每天登录
2026-09-03 05:01:41  积分规则  人气 +2  变更后 人气 2   每天登录
```

* 03:19 以游客身份看 zhuqiu 的空间页：人气 = 4（上次结算 2026-11-07）。
* 03:22:42 用 zhuqiu 登录成功后立刻变成 6，并新增一条「每天登录」记录。
  → 结算点就在"登录/首次带 auth cookie 的请求"上，一天一次，+2 人气。

## 三、可用的请求流程（已跑通）

### 0. 网络前提：本机 DNS 被污染

```
nslookup www.shireyishunjian.com  →  199.16.156.38 / 199.96.58.85（Twitter 段，连不上）
```

站点在 Cloudflare 后面，必须**直连边缘 IP + 用域名做 SNI/Host**。实测可用：

```
104.21.32.1   188.114.96.1   162.159.140.1   104.26.0.1   172.64.80.1
```

curl：`--resolve www.shireyishunjian.com:443:104.21.32.1`
Python：把 `urllib3.util.connection.create_connection` 的地址改成边缘 IP，pool 的 host 仍是域名（SNI/证书 OK）。

### 1. 登录（Discuz 表单登录，目前唯一可用入口）

```
GET  /main/forum.php                          → 取 name="formhash" value="xxxxxxxx" 与 saltkey cookie
POST /main/member.php?mod=logging&action=login&loginsubmit=yes

formhash=<formhash>
referer=https%3A%2F%2Fwww.shireyishunjian.com%2Fmain%2F
loginfield=username
username=zhuqiu
password=zhuqiu2333
questionid=0
answer=
cookietime=2592000
handlekey=ls          ← 顶部快捷登录表单的关键参数
quickforward=yes
```

返回 `HTTP 301`，`location: https://www.shireyishunjian.com/main/`，并下发
`0Xg2_2132_auth=...; path=/; secure; HttpOnly`（有效期 30 天）——这个 cookie 就是登录态。

### 2. 签到（触发结算）

```
GET https://www.shireyishunjian.com/            ← 首页，浏览器里就是这一步触发的
GET https://www.shireyishunjian.com/main/forum.php
```

带 `0Xg2_2132_auth` 即可，服务端完成「每天登录」结算；重复请求不会重复加分（每天上限 1 次）。

### 3. 核对

```
GET /main/home.php?mod=spacecp&ac=credit&op=base
   正则 <em> 人气: </em>(\d+)                       → 当前人气
   正则 <td>人气 <span class="xi1">\+2</span>...<td>([\d\-: ]+)</td>  → 今天是否已有「每天登录」记录
```

游客也能看的目标账号空间页可做旁证：`/main/home.php?mod=space&uid=775167`（含 积分/贡献/人气）。

## 四、已知坑

1. **登录会偶发 503**
   `Discuz! System Error … SQLSTATE[08006] … could not translate host name "pg-connection-limits" to address`
   —— 站点自研 UCenter 用的 PostgreSQL 主机名解析失败（后端 C 层问题），同一时刻重试多半能成功。
   → 登录务必带重试（脚本里做了 5 次）。

2. **新前端 `/wetty3api/login` 对这个账号返回 400（空 body）**
   `/wetty3api/viewer/state` 显示 `emailVerified:false, shouldShowOobe:true`，
   说明新 SPA 要求邮箱验证/新手引导，用它登录走不通；**用 Discuz 表单登录**即可，而且登录后新 SPA 也认这个 cookie
   （`/wetty3api/viewer/state` 返回 `uid:775167`）。

3. 站点登录页的 `?infloat=yes&lssubmit=yes` 浮层接口与普通表单 POST 等价，`inajax=1` 也一样。

## 五、工具实现

项目已重构为多账号 + 邮件通知的形式，见仓库根目录 README.md：

* `python run.py` —— 逐个账号登录、访问首页触发结算、读取积分并汇总
* 账号：`accounts/<名字>.yaml`（每个账号一个文件，`--account` 指定）
* 邮件：`config/mail.yaml`（独立配置文件，SMTP 支持 ssl/starttls/明文）
* 旧的单账号脚本保留在 `legacy/` 目录，仅作参考
