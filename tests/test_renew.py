"""renew.py 的离线行为回归：用假 requests 模块，不访问真实 API。"""

import importlib
import os
import sys
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


class FakeResponse:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload
        self.text = payload if isinstance(payload, str) else str(payload)

    def json(self):
        if isinstance(self._payload, str):
            raise ValueError("not json")
        return self._payload


class RequestException(Exception):
    pass


class FakeRequests(types.ModuleType):
    def __init__(self):
        super().__init__("requests")
        self.calls = []
        self.queue = []
        self.RequestException = RequestException

    def request(self, method, url, **kwargs):
        self.calls.append({"method": method, "url": url, **kwargs})
        if not self.queue:
            raise AssertionError("unexpected request")
        item = self.queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def post(self, url, **kwargs):
        return self.request("POST", url, **kwargs)


def load_renew(fake):
    for name in ("renew",):
        sys.modules.pop(name, None)
    sys.modules["requests"] = fake
    return importlib.import_module("renew")


def ok(payload, status=200):
    return FakeResponse(status, payload)


def list_payload(items):
    return {"success": True, "subdomains": items, "pagination": {"has_more": False}}


class RenewTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeRequests()
        self.renew = load_renew(self.fake)
        self.renew.time.sleep = lambda _: None

    def account(self):
        return {"name": "test", "api_key": "key", "api_secret": "secret"}

    def test_success(self):
        self.fake.queue = [
            ok(list_payload([{"id": 1, "full_domain": "a.de5.net", "status": "active"}])),
            ok({"success": True, "new_expires_at": "2028-01-01 00:00:00"}),
        ]
        result = self.renew.process_account(self.account())
        self.assertEqual(len(result["success"]), 1)
        self.assertEqual(self.fake.calls[1]["json"], {"subdomain_id": 1})

    def test_422_is_skipped(self):
        self.fake.queue = [
            ok(list_payload([{"id": 2, "full_domain": "b.de5.net", "status": "active"}])),
            ok({"success": False, "error_code": "renewal_not_yet_available"}, 422),
        ]
        result = self.renew.process_account(self.account())
        self.assertEqual(len(result["skipped"]), 1)
        self.assertEqual(len(result["failed"]), 0)

    def test_403_is_failure(self):
        self.fake.queue = [
            ok(list_payload([{"id": 3, "full_domain": "c.de5.net", "status": "active"}])),
            ok({"success": False, "message": "renewal disabled"}, 403),
        ]
        result = self.renew.process_account(self.account())
        self.assertEqual(len(result["failed"]), 1)
        self.assertIn("HTTP 403", result["failed"][0]["error"])

    def test_list_failure_is_not_empty_account(self):
        self.fake.queue = [
            ok({"success": False, "error_code": "auth_invalid_credentials"}, 401),
        ]
        result = self.renew.process_account(self.account())
        self.assertEqual(len(result["failed"]), 1)
        self.assertIn("auth_invalid_credentials", result["failed"][0]["error"])

    def test_permanent_domain_is_not_renewed(self):
        self.fake.queue = [
            ok(list_payload([
                {"id": 4, "full_domain": "d.de5.net", "status": "active", "never_expires": 1},
                {"id": 5, "full_domain": "e.de5.net", "status": "active", "expires_at": "2999-12-31 23:59:00"},
            ])),
        ]
        result = self.renew.process_account(self.account())
        self.assertEqual(len(result["permanent"]), 2)
        self.assertEqual(len(self.fake.calls), 1)

    def test_non_active_is_skipped(self):
        self.fake.queue = [
            ok(list_payload([{"id": 6, "full_domain": "f.de5.net", "status": "expired"}])),
        ]
        result = self.renew.process_account(self.account())
        self.assertEqual(len(result["skipped"]), 1)
        self.assertEqual(len(self.fake.calls), 1)

    def test_non_json_is_failure(self):
        self.fake.queue = [ok("<html>gateway error</html>", 502)]
        result = self.renew.process_account(self.account())
        self.assertEqual(len(result["failed"]), 1)
        self.assertIn("HTTP 502", result["failed"][0]["error"])

    def test_cursor_pagination(self):
        self.fake.queue = [
            ok({
                "success": True,
                "subdomains": [{"id": 7, "full_domain": "g.de5.net", "status": "expired"}],
                "pagination": {"has_more": True, "next_cursor_id": 7},
            }),
            ok({
                "success": True,
                "subdomains": [{"id": 8, "full_domain": "h.de5.net", "status": "expired"}],
                "pagination": {"has_more": False},
            }),
        ]
        result = self.renew.process_account(self.account())
        self.assertEqual(result["total"], 2)
        self.assertEqual(self.fake.calls[1]["params"]["cursor_id"], 7)

    def test_parse_accounts_rejects_bad_lines(self):
        accounts = self.renew.parse_accounts("a:k:s;broken;b:k2:s2")
        self.assertEqual([a["name"] for a in accounts], ["a", "b"])

    def test_main_returns_nonzero_on_failure(self):
        self.fake.queue = [
            ok({"success": False, "error_code": "auth_invalid_credentials"}, 401),
        ]
        os.environ["DNSHE_ACCOUNTS"] = "test:key:secret"
        try:
            self.assertEqual(self.renew.main(), 1)
        finally:
            os.environ.pop("DNSHE_ACCOUNTS", None)

    def test_main_returns_zero_when_all_skipped(self):
        self.fake.queue = [
            ok(list_payload([{"id": 11, "full_domain": "i.de5.net", "status": "expired"}])),
        ]
        os.environ["DNSHE_ACCOUNTS"] = "test:key:secret"
        try:
            self.assertEqual(self.renew.main(), 0)
        finally:
            os.environ.pop("DNSHE_ACCOUNTS", None)


if __name__ == "__main__":
    unittest.main()
