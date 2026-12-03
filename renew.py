"""DNSHE 免费域名自动续期（GitHub Actions / 本地 Python）。

判定规则与 loon/DNSHE_Renew.js 保持一致：
- HTTP 2xx 且 success=true                 -> 续期成功（或永久域名）
- HTTP 422 + renewal_not_yet_available     -> 未到续期窗口，跳过
- 其他 HTTP 错误 / 非 JSON / success=false -> 失败，保留状态与错误码
"""

import os
import sys
import time
from datetime import datetime, timezone

import requests

API_BASE = "https://api005.dnshe.com/index.php?m=domain_hub"
PER_PAGE = 200
MAX_PAGES = 50
LIST_DELAY = 0.3
RENEW_DELAY = 0.5
REQUEST_TIMEOUT = 30
NOT_YET_AVAILABLE = "renewal_not_yet_available"


def configure_stdout():
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


class ApiError(Exception):
    def __init__(self, message, status=0, code=""):
        super().__init__(message)
        self.status = status
        self.code = code

    def label(self):
        parts = []
        if self.code:
            parts.append(self.code)
        if self.status:
            parts.append(f"HTTP {self.status}")
        return f"{self} ({' / '.join(parts)})" if parts else str(self)


def error_text(data):
    if not isinstance(data, dict):
        return "未知错误"
    return str(data.get("message") or data.get("error") or "未知错误")


def parse_json(resp):
    try:
        return resp.json()
    except ValueError:
        snippet = (resp.text or "").replace("\n", " ").strip()[:120]
        raise ApiError(f"响应不是合法 JSON: {snippet}", resp.status_code)


def request_json(method, endpoint, action, api_key, api_secret, params=None, payload=None):
    query = {"endpoint": endpoint}
    if action:
        query["action"] = action
    if params:
        query.update(params)
    headers = {"X-API-Key": api_key, "X-API-Secret": api_secret}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    try:
        resp = requests.request(
            method,
            API_BASE,
            headers=headers,
            params=query,
            json=payload,
            timeout=REQUEST_TIMEOUT,
        )
    except requests.RequestException as exc:
        raise ApiError(f"请求异常: {exc}")
    except Exception as exc:
        raise ApiError(f"请求异常: {exc}")

    data = parse_json(resp)
    if not isinstance(data, dict):
        raise ApiError("响应不是 JSON 对象", resp.status_code)
    if resp.status_code >= 400 or data.get("success") is not True:
        raise ApiError(
            error_text(data),
            resp.status_code,
            str(data.get("error_code") or data.get("code") or ""),
        )
    return data


def get_all_subdomains(api_key, api_secret):
    """按官方推荐的 cursor_id 游标分页获取全部子域名。"""
    subdomains = []
    cursor_id = 0
    fields = "id,subdomain,rootdomain,full_domain,status,expires_at,never_expires"
    for _ in range(1, MAX_PAGES + 1):
        data = request_json(
            "GET",
            "subdomains",
            "list",
            api_key,
            api_secret,
            params={
                "cursor_id": cursor_id,
                "per_page": PER_PAGE,
                "fields": fields,
            },
        )
        items = data.get("subdomains")
        if not isinstance(items, list):
            raise ApiError("列表响应缺少 subdomains 数组")
        subdomains.extend(items)

        pagination = data.get("pagination")
        if not isinstance(pagination, dict):
            if len(items) < PER_PAGE:
                break
            raise ApiError("列表响应缺少分页信息，无法确认是否还有下一页")
        if pagination.get("has_more") is not True:
            break
        next_cursor = pagination.get("next_cursor_id")
        try:
            cursor_id = int(next_cursor)
        except (TypeError, ValueError):
            raise ApiError("分页响应缺少有效的 next_cursor_id")
        time.sleep(LIST_DELAY)
    else:
        raise ApiError(f"分页超过 {MAX_PAGES} 页，已中止")
    return subdomains


def is_never_expiring(item):
    value = item.get("never_expires")
    if value in (1, True, "1", "true"):
        return True
    expires_at = str(item.get("expires_at") or "")
    return expires_at.startswith("2999-")


def full_domain_of(item):
    name = item.get("full_domain")
    if name:
        return str(name)
    subdomain = item.get("subdomain") or ""
    rootdomain = item.get("rootdomain") or ""
    return f"{subdomain}.{rootdomain}".strip(".")


def process_account(account):
    name = account["name"]
    results = {
        "name": name,
        "total": 0,
        "success": [],
        "skipped": [],
        "permanent": [],
        "failed": [],
    }
    print(f"\n处理账户: {name}")

    try:
        subdomains = get_all_subdomains(account["api_key"], account["api_secret"])
    except ApiError as exc:
        results["failed"].append({"domain": "账户级错误", "error": exc.label()})
        return results

    results["total"] = len(subdomains)
    if not subdomains:
        print("  账户下没有子域名")
        return results

    for item in subdomains:
        if not isinstance(item, dict) or item.get("id") is None:
            results["failed"].append({"domain": "未知域名", "error": "列表项缺少 id"})
            continue

        domain = full_domain_of(item) or f"id={item.get('id')}"
        if item.get("status") != "active":
            results["skipped"].append(
                {
                    "domain": domain,
                    "prev": item.get("expires_at") or "未知",
                    "reason": f"状态为 {item.get('status') or '未知'}，不发起续期",
                }
            )
            continue
        if is_never_expiring(item):
            results["permanent"].append({"domain": domain, "message": "永久域名"})
            continue

        try:
            data = request_json(
                "POST",
                "subdomains",
                "renew",
                account["api_key"],
                account["api_secret"],
                payload={"subdomain_id": item["id"]},
            )
        except ApiError as exc:
            if exc.status == 422 and exc.code == NOT_YET_AVAILABLE:
                results["skipped"].append(
                    {
                        "domain": domain,
                        "prev": item.get("expires_at") or "未知",
                        "reason": "未到续期窗口",
                    }
                )
            else:
                results["failed"].append({"domain": domain, "error": exc.label()})
            time.sleep(RENEW_DELAY)
            continue

        if is_never_expiring(data):
            results["permanent"].append({"domain": domain, "message": "永久域名"})
        else:
            results["success"].append(
                {
                    "domain": domain,
                    "prev": data.get("previous_expires_at") or item.get("expires_at") or "未知",
                    "new": data.get("new_expires_at") or "未知",
                }
            )
        time.sleep(RENEW_DELAY)

    return results


def escape_html(value):
    return (
        str(value)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def build_report(all_results):
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [f"<b>📅 DNSHE 自动续期报告 - {now_str}</b>\n"]
    for res in all_results:
        lines.append(f"🔹 <b>账户：{escape_html(res['name'])}</b>")
        lines.append(
            f"   总域名：{res['total']} | ✅续期成功：{len(res['success'])}"
            f" | ⏭️跳过：{len(res['skipped'])} | ♾️永久：{len(res['permanent'])}"
            f" | ❌失败：{len(res['failed'])}\n"
        )
        for item in res["success"]:
            lines.append(f"   ✅ <code>{escape_html(item['domain'])}</code>")
            lines.append(
                f"      到期时间：{escape_html(item['prev'])} → {escape_html(item['new'])}"
            )
        for item in res["skipped"]:
            lines.append(f"   ⏭️ <code>{escape_html(item['domain'])}</code>")
            lines.append(
                f"      {escape_html(item['reason'])}（当前到期：{escape_html(item['prev'])}）"
            )
        for item in res["permanent"]:
            lines.append(f"   ♾️ <code>{escape_html(item['domain'])}</code>")
            lines.append("      永久域名（无需续期）")
        for item in res["failed"]:
            lines.append(f"   ❌ <code>{escape_html(item['domain'])}</code>")
            lines.append(f"      续期失败：{escape_html(item['error'])}")
        lines.append("")
    return "\n".join(lines)


def parse_accounts(raw):
    accounts = []
    if not raw:
        return accounts
    for part in raw.strip().split(";"):
        part = part.strip()
        if not part:
            continue
        fields = part.split(":", 2)
        if len(fields) != 3 or not all(field.strip() for field in fields):
            print("跳过格式不正确的账户配置（应为 名称:API_KEY:API_SECRET）")
            continue
        name, key, secret = (field.strip() for field in fields)
        accounts.append({"name": name, "api_key": key, "api_secret": secret})
    return accounts


def send_telegram(token, chat_id, text):
    try:
        resp = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={
                "chat_id": chat_id,
                "text": text,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
            timeout=15,
        )
        if resp.status_code != 200:
            print(f"Telegram 发送失败: HTTP {resp.status_code} {resp.text[:200]}")
    except requests.RequestException as exc:
        print(f"Telegram 异常: {exc}")


def send_pushplus(token, title, content):
    try:
        resp = requests.post(
            "https://www.pushplus.plus/send",
            json={"token": token, "title": title, "content": content, "template": "html"},
            timeout=15,
        )
        if resp.status_code != 200:
            print(f"PushPlus 发送失败: HTTP {resp.status_code} {resp.text[:200]}")
    except requests.RequestException as exc:
        print(f"PushPlus 异常: {exc}")


def main():
    configure_stdout()
    raw = os.environ.get("DNSHE_ACCOUNTS", "")
    if not raw.strip():
        print("未配置 DNSHE_ACCOUNTS，退出")
        return 1

    accounts = parse_accounts(raw)
    if not accounts:
        print("没有有效的账户配置，退出")
        return 1

    all_results = []
    for account in accounts:
        try:
            all_results.append(process_account(account))
        except Exception as exc:  # 单账户异常不能中断其他账户
            print(f"处理账户 {account['name']} 出错: {exc}")
            all_results.append(
                {
                    "name": account["name"],
                    "total": 0,
                    "success": [],
                    "skipped": [],
                    "permanent": [],
                    "failed": [{"domain": "账户级错误", "error": str(exc)}],
                }
            )

    report = build_report(all_results)
    print("========== 报告 ==========")
    print(report)

    telegram_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    telegram_chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    pushplus_token = os.environ.get("PUSHPLUS_TOKEN", "").strip()

    if telegram_token and telegram_chat:
        print("发送 Telegram 通知...")
        send_telegram(telegram_token, telegram_chat, report)
    if pushplus_token:
        print("发送 PushPlus 通知...")
        send_pushplus(
            pushplus_token,
            f"DNSHE 续期报告 {datetime.now().strftime('%Y-%m-%d')}",
            report,
        )

    return 1 if any(res["failed"] for res in all_results) else 0


if __name__ == "__main__":
    sys.exit(main())
