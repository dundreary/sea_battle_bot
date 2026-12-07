"""Characterization tests for the order of checks inside ``api.handle_api``.
Run: python3 -m unittest -v test_handle_api_order
"""
import json
import os
import unittest

os.environ.setdefault("BOT_TOKEN", "handle-api-order-token")

import api


def call(path, payload, ip="203.0.113.7"):
    body = payload if isinstance(payload, (bytes, str)) else json.dumps(payload)
    return api.handle_api(path, body, client_ip=ip)


class HandleApiOrderTests(unittest.TestCase):
    def setUp(self):
        api._rate_limit_state.clear()
        self.addCleanup(api._rate_limit_state.clear)

    def test_body_decoding(self):
        self.assertEqual(call("/api/state", "[]"), {"error": "invalid_request"})
        self.assertEqual(call("/api/state", "42"), {"error": "invalid_request"})
        # undecodable JSON is treated as an empty object, so auth fails next
        self.assertEqual(call("/api/state", "{not json"), {"error": "auth_failed"})
        self.assertEqual(call("/api/state", b""), {"error": "auth_failed"})

    def test_field_validation_precedes_everything_else(self):
        self.assertEqual(call("/api/new_solo", {"strip": "yes"}), {"error": "invalid_strip"})
        self.assertEqual(call("/api/no_such_path", {"code": 5}), {"error": "invalid_code"})
        self.assertEqual(call("/api/state", {"code": ["x"]}), {"error": "invalid_code"})
        for bad in (0, 6, "9", 2.5, True, [1]):
            self.assertEqual(call("/api/pd_new_solo", {"difficulty": bad}),
                             {"error": "invalid_difficulty"}, bad)
        # difficulty is only validated for the solo creation paths
        self.assertEqual(call("/api/state", {"difficulty": 99}), {"error": "auth_failed"})

    def test_unknown_path_precedes_auth(self):
        self.assertEqual(call("/api/no_such_path", {}), {"error": "unknown path"})

    def test_missing_auth_is_rejected_and_rate_limited(self):
        self.assertEqual(call("/api/state", {}), {"error": "auth_failed"})
        results = [call("/api/state", {}, ip="198.51.100.9")
                   for _ in range(api.AUTH_FAILURE_MAX_PER_WINDOW + 5)]
        self.assertEqual(results[0], {"error": "auth_failed"})
        self.assertEqual(results[-1], {"error": "rate_limited"})

    def test_session_endpoint_without_credentials(self):
        self.assertEqual(call("/api/session", {}), {"error": "auth_failed"})
        self.assertEqual(call("/api/session", {"session_token": "bogus"})["error"] in
                         ("auth_failed", "session_expired", "rate_limited"), True)

    def test_resolve_code_is_rate_limited_without_auth(self):
        results = [call("/api/resolve_code", {"code": "ZZZZ"}, ip="192.0.2.55")
                   for _ in range(api.RESOLVE_CODE_MAX_PER_WINDOW + 3)]
        self.assertNotIn("rate_limited", [r.get("error") for r in results[:api.RESOLVE_CODE_MAX_PER_WINDOW]])
        self.assertEqual(results[-1], {"error": "rate_limited"})

    def test_handler_exception_becomes_internal_error(self):
        from unittest.mock import patch

        def boom(data, uid, code):
            raise RuntimeError("boom")

        with patch.dict(api._HANDLERS, {"/api/boom": boom}), \
                patch.object(api, "_authenticate", lambda data: 1), \
                self.assertLogs(level="ERROR"):
            self.assertEqual(call("/api/boom", {}), {"error": "internal"})


if __name__ == "__main__":
    unittest.main()
