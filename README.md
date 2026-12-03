# DNSHE 免费域名自动续期

用 GitHub Actions 或 Loon 定时续期 DNSHE 免费子域名。支持多账户、游标分页、永久域名识别，并通过 Telegram、PushPlus 或 Loon 系统通知汇报结果。

[![DNSHE Auto Renew](https://github.com/stanlylove/Dnshe-auto-renew/actions/workflows/renew.yml/badge.svg)](https://github.com/stanlylove/Dnshe-auto-renew/actions/workflows/renew.yml)

## 特性

- **两种运行方式**：GitHub Actions（`renew.py`）与 Loon Cron（`loon/DNSHE_Renew.js`）。
- **官方 API 契约**：使用 `X-API-Key` / `X-API-Secret` 请求头、`cursor_id` 游标分页与稳定 `error_code` 判定。
- **结果分类**：成功续期、永久域名、未到续期窗口、失败四类分开统计，不再把「未到窗口」显示为续期错误。
- **失败可见**：列表或续期失败会保留 HTTP 状态与错误码，不会被当成「0 个域名」静默吞掉。
- **通知优先数量**：iOS 折叠通知也能看到 ✅ / ♾️ / ⏳ / ❌ 数量；需要时再开启域名明细。

## 目录结构

```text
Dnshe-auto-renew/
├── .github/workflows/renew.yml     # GitHub Actions：离线测试 + 续期
├── loon/
│   ├── DNSHE_Renew.js              # Loon Cron 脚本
│   └── Dnshe_Renew.boxjs.json      # BoxJs 订阅配置
├── renew.py                        # Python 续期入口
├── tests/
│   ├── loon_renew.test.js          # Loon 脚本离线回归
│   └── test_renew.py               # Python 离线回归
└── README.md
```

`work/` 目录只放本地 API 文档快照，不属于运行依赖。

## 快速开始

### 方式一：GitHub Actions

1. Fork 本仓库。
2. 打开 `Settings → Secrets and variables → Actions`，添加 `DNSHE_ACCOUNTS`：

   ```text
   账户名称:API_KEY:API_SECRET;账户名称2:API_KEY2:API_SECRET2
   ```

   - 多账户用英文分号 `;` 分隔。
   - 名称仅用于报告标识，不要包含 `:` 或 `;`。
   - API 密钥在 DNSHE 客户中心 → 管理域名 → API 管理中创建。

3. 可选通知渠道：

   | Secret | 说明 |
   |---|---|
   | `TELEGRAM_BOT_TOKEN` | Telegram Bot Token |
   | `TELEGRAM_CHAT_ID` | Telegram Chat ID |
   | `PUSHPLUS_TOKEN` | PushPlus Token |

4. 在 `Actions` 页面手动运行一次 **DNSHE Auto Renew** 验证配置；之后每月 1 日 UTC 00:00 自动执行。

工作流会先运行离线测试，再执行续期。任一账户出现失败时，任务以非零状态结束，便于在 Actions 中看到红色标记。

### 方式二：Loon

1. 在 BoxJs 添加订阅：

   ```text
   https://raw.githubusercontent.com/stanlylove/Dnshe-auto-renew/main/loon/Dnshe_Renew.boxjs.json
   ```

2. 在 BoxJs 的 **DNSHE API** 中填写账户列表，格式与 `DNSHE_ACCOUNTS` 相同。
3. 在 Loon 配置中加入 Cron：

   ```text
   [Script]
   cron "0 8 1 * *" script-path=https://raw.githubusercontent.com/stanlylove/Dnshe-auto-renew/main/loon/DNSHE_Renew.js, tag=DNSHE续期, timeout=600, enable=true
   ```

不使用 BoxJs 时可直接用 `argument`：

```text
cron "0 8 1 * *" script-path=https://raw.githubusercontent.com/stanlylove/Dnshe-auto-renew/main/loon/DNSHE_Renew.js, tag=DNSHE续期, argument="账户一:APIKey:APISecret;账户二:APIKey2:YOUR_SECOND_SECRET", timeout=600, enable=true
```

可选参数：

| 参数 | 默认 | 说明 |
|---|---|---|
| `RENEW_WINDOW_DAYS` | `0` | 只对剩余天数 ≤ N 的域名发起续期；`0` 表示全部尝试 |
| `NOTIFY_DETAIL` | `false` | `true` 时通知附带每个域名的明细 |

### 方式三：本地运行

```powershell
$env:DNSHE_ACCOUNTS = "账户:API_KEY:API_SECRET"
python renew.py
```

需要 Python 3.8+ 与 `requests`：

```powershell
pip install requests
```

## 续期判定

两个脚本使用同一套规则，依据 DNSHE API 的 HTTP 状态、`success` 与稳定 `error_code`：

| 上游响应 | 归类 | 处理 |
|---|---|---|
| HTTP 2xx 且 `success: true`，`never_expires=1` 或到期时间为 `2999-*` | ♾️ 永久 | 不请求续期，直接计入永久 |
| HTTP 2xx 且 `success: true` | ✅ 成功 | 记录 `previous_expires_at → new_expires_at` |
| HTTP 422 且 `error_code=renewal_not_yet_available` | ⏳ 未到窗口 | 跳过，不计失败 |
| HTTP 403 / 402 / 404 / 429 / 5xx，非 JSON，或 2xx 但 `success: false` | ❌ 失败 | 保留 `message`、`error_code` 与 HTTP 状态 |

其他边界：

- 列表与续期都先检查 HTTP 状态和 JSON `success`，非 JSON 响应按失败处理。
- 列表使用 `cursor_id` + `pagination.next_cursor_id`；分页信息缺失且未取完时中止，避免漏域名。
- `status` 不是 `active` 的域名不发起续期，单独计入跳过。
- 永久域名在续期前识别，不消耗写请求。
- 单账户失败不影响其他账户；任一账户失败时 Python 入口返回非零状态。

## 通知格式

GitHub Actions 通过 Telegram / PushPlus 发送 HTML 报告；Loon 使用系统通知，默认只显示数量：

```text
✅成功续期 2 · ♾️永久 1 · ⏳暂时不用续期 3 · ❌失败 0
【账户一】✅2 ♾️1 ⏳2 ❌0
【账户二】✅0 ♾️0 ⏳1 ❌0
```

开启 `NOTIFY_DETAIL=true` 或出现失败时，Loon 通知会附加域名明细。Python 报告始终包含每个域名的结果与失败原因。

## 测试

离线测试不访问 DNSHE，也不读取真实密钥。

```powershell
node tests/loon_renew.test.js
python -m unittest discover -s tests -p "test_*.py"
```

Loon 测试覆盖：成功续期、HTTP 422（数字与字符串状态）、422 同时带 `err`、403 失败、2xx 业务失败、永久域名、非活跃域名、重复列表项、配置错误、列表鉴权失败。

Python 测试覆盖同类分支，并额外覆盖 `cursor_id` 分页与账户配置解析。

## 常见问题

**为什么通知里显示「暂时不用续期」而不是失败？**

DNSHE 在域名尚未进入续期窗口时返回 HTTP 422 + `renewal_not_yet_available`。这不是密钥或网络错误，脚本将其归为跳过。

**为什么显示「永久」但没有续期？**

`never_expires=1` 或到期时间为 `2999-*` 的域名无需续期；脚本不会对它发起写请求。

**为什么 GitHub Actions 显示失败，但通知里有成功项？**

只要任一域名或账户失败，Python 入口就返回非零状态。查看通知中的 ❌ 明细即可定位具体域名、错误码与 HTTP 状态。

**会重复续期吗？**

续期前会先排除永久域名与非活跃域名；同一账户列表中的重复 `id` 只处理一次。已续期域名再次运行通常返回「未到续期窗口」，不会重复延长。

**密钥安全吗？**

密钥只从 GitHub Secrets、BoxJs 或本地环境变量读取，不写入仓库、日志或通知。请勿把密钥提交到代码或截图。

## 参考

- [DNSHE API 文档](https://my.dnshe.com/knowledgebase/13/DNSHE-Free-Domain-API-User-Guide-V2.0.html)
- [Loon Script API](https://loon0x00.github.io/en/docs/Script/script_api)

## 致谢

- [DNSHE](https://www.dnshe.com/)：免费域名与 API。
- [Loon](https://loon0x00.github.io/)：iOS 代理与脚本运行时。
