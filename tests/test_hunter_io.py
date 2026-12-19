"""Tests for hunter_io.py: key handling, HTTP errors and result shaping.

All fixtures are synthetic (example.com, fake keys). No network call is made.
"""
import io
import json
import os
import stat
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import hunter_io as hunter  # noqa: E402


class FakeResponse:
    def __init__(self, payload, headers=None):
        self.body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.headers = headers or {}

    def read(self, n=-1):
        body, self.body = self.body, b""
        return body if n < 0 else body[:n]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def http_error(status, body):
    return urllib.error.HTTPError(
        "https://api.hunter.io/v2/domain-search", status, "error", {},
        io.BytesIO(body.encode()))


class KeyResolutionTests(unittest.TestCase):
    def test_environment_key_wins(self):
        key, error = hunter.resolve_api_key(environ={"HUNTER_API_KEY": " synthetic-key "})
        self.assertEqual((key, error), ("synthetic-key", None))

    def test_private_key_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "hunter.key"
            path.write_text("file-key\n", encoding="utf-8")
            os.chmod(path, 0o600)
            key, error = hunter.resolve_api_key(str(path), environ={})
        self.assertEqual((key, error), ("file-key", None))

    @unittest.skipUnless(os.name == "posix", "POSIX permissions only")
    def test_world_readable_key_file_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "hunter.key"
            path.write_text("file-key", encoding="utf-8")
            os.chmod(path, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
            key, error = hunter.resolve_api_key(str(path), environ={})
        self.assertIsNone(key)
        self.assertIn("chmod 600", error)

    def test_missing_key_is_explained(self):
        key, error = hunter.resolve_api_key(
            "/nonexistent/hunter.key", environ={})
        self.assertIsNone(key)
        self.assertIn("HUNTER_API_KEY", error)

    def test_empty_key_file_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "hunter.key"
            path.write_text("\n", encoding="utf-8")
            os.chmod(path, 0o600)
            key, error = hunter.resolve_api_key(str(path), environ={})
        self.assertIsNone(key)
        self.assertIn("empty", error)


class InputValidationTests(unittest.TestCase):
    def test_domain_is_normalised(self):
        self.assertEqual(hunter.normalize_domain(" Example.COM. "), "example.com")

    def test_domain_rejects_url_email_and_path(self):
        for value in ("https://example.com", "person@example.com", "example.com/path", ""):
            with self.subTest(value=value), self.assertRaises(ValueError):
                hunter.normalize_domain(value)

    def test_email_rejects_missing_at_or_domain(self):
        for value in ("person", "person@", "@example.com", "person@example"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                hunter.normalize_email(value)


class RequestTests(unittest.TestCase):
    def test_key_goes_in_header_not_url_and_empty_params_are_dropped(self):
        seen = {}

        def fake_urlopen(request, timeout=30):
            seen["request"] = request
            seen["timeout"] = timeout
            return FakeResponse({"data": {}})

        with mock.patch.object(hunter.urllib.request, "urlopen", fake_urlopen):
            payload, credits, error = hunter._request(
                "domain-search", {"domain": "example.com", "department": None},
                "synthetic-key", timeout=7)
        self.assertEqual((payload, credits, error), ({"data": {}}, None, None))
        request = seen["request"]
        self.assertNotIn("synthetic-key", request.full_url)
        self.assertIn("domain=example.com", request.full_url)
        self.assertNotIn("department", request.full_url)
        self.assertEqual(seen["timeout"], 7)
        headers = {key.lower(): value for key, value in request.headers.items()}
        self.assertEqual(headers["x-api-key"], "synthetic-key")

    def test_credit_headers_are_reported(self):
        response = FakeResponse({"data": {}}, {"X-Credits-Used": "0.5",
                                               "X-Credits-Unit": "credit"})
        with mock.patch.object(hunter.urllib.request, "urlopen",
                               lambda request, timeout=30: response):
            _, credits, error = hunter._request("domain-search", {}, "synthetic-key")
        self.assertIsNone(error)
        self.assertEqual(credits, {"used": "0.5", "unit": "credit"})

    def test_http_error_is_read_and_key_redacted(self):
        body = json.dumps({"errors": [{
            "id": "invalid_api_key", "code": 401,
            "details": "the key synthetic-key is invalid"}]})

        def fake_urlopen(request, timeout=30):
            raise http_error(401, body)

        with mock.patch.object(hunter.urllib.request, "urlopen", fake_urlopen):
            payload, credits, error = hunter._request("domain-search", {}, "synthetic-key")
        self.assertIsNone(payload)
        self.assertIsNone(credits)
        self.assertIn("HTTP 401", error)
        self.assertIn("[redacted]", error)
        self.assertNotIn("synthetic-key", error)

    def test_non_json_response_is_reported(self):
        with mock.patch.object(hunter.urllib.request, "urlopen",
                               lambda request, timeout=30: FakeResponse(b"<html>oops</html>")):
            payload, _, error = hunter._request("domain-search", {}, "synthetic-key")
        self.assertIsNone(payload)
        self.assertIn("non-JSON", error)

    def test_network_error_is_reported(self):
        def fake_urlopen(request, timeout=30):
            raise urllib.error.URLError("temporary failure")

        with mock.patch.object(hunter.urllib.request, "urlopen", fake_urlopen):
            payload, _, error = hunter._request("domain-search", {}, "synthetic-key")
        self.assertIsNone(payload)
        self.assertIn("temporary failure", error)


class ResultShapingTests(unittest.TestCase):
    def test_domain_search_keeps_lead_fields(self):
        payload = {
            "data": {
                "domain": "example.com", "organization": "Example",
                "pattern": "{first}@{domain}",
                "emails": [{
                    "value": "person@example.com", "type": "personal",
                    "provenance": "found", "confidence": 91,
                    "first_name": "Alex", "last_name": "Morgan",
                    "position": "Recruiter", "department": "hr",
                    "seniority": "senior", "linkedin": "https://example.com/in/alex",
                    "verification": {"status": "valid"},
                }],
            },
            "meta": {"results": 1},
        }
        with mock.patch.object(hunter, "_request",
                               return_value=(payload, None, None)):
            result = hunter.domain_search("example.com", "synthetic-key")
        self.assertIsNone(result["error"])
        self.assertEqual(result["organization"], "Example")
        self.assertEqual(result["results"], 1)
        lead = result["emails"][0]
        self.assertEqual(lead["value"], "person@example.com")
        self.assertEqual(lead["position"], "Recruiter")
        self.assertEqual(lead["verification"], "valid")

    def test_email_finder_reports_api_error(self):
        with mock.patch.object(hunter, "_request",
                               return_value=(None, None, "Hunter HTTP 429: usage limit")):
            result = hunter.email_finder("example.com", "Alex", "Morgan", "synthetic-key")
        self.assertIsNone(result["email"])
        self.assertIn("429", result["error"])

    def test_verifier_counts_sources_without_returning_them(self):
        payload = {"data": {
            "email": "person@example.com", "status": "valid", "result": "deliverable",
            "score": 95, "disposable": False, "webmail": False, "accept_all": False,
            "mx_records": True, "smtp_check": True,
            "sources": [{"uri": "https://example.com/one"},
                        {"uri": "https://example.com/two"}],
        }}
        with mock.patch.object(hunter, "_request",
                               return_value=(payload, None, None)):
            result = hunter.verify_email("person@example.com", "synthetic-key")
        self.assertEqual(result["sources"], 2)
        self.assertNotIn("https://example.com/one", json.dumps(result))
        self.assertEqual(result["status"], "valid")


class CommandLineTests(unittest.TestCase):
    def test_missing_key_exits_2_without_leaking_anything(self):
        with mock.patch.object(hunter, "resolve_api_key",
                               return_value=(None, "Hunter API key not configured")), \
                mock.patch("sys.stderr", new=io.StringIO()) as stderr:
            code = hunter.main(["domain-search", "example.com"])
        self.assertEqual(code, 2)
        self.assertIn("not configured", stderr.getvalue())

    def test_success_prints_json(self):
        payload = {"domain": "example.com", "emails": [], "credits": None, "error": None}
        with mock.patch.object(hunter, "resolve_api_key",
                               return_value=("synthetic-key", None)), \
                mock.patch.object(hunter, "domain_search", return_value=payload), \
                mock.patch("sys.stdout", new=io.StringIO()) as stdout:
            code = hunter.main(["domain-search", "example.com"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(stdout.getvalue()), payload)

    def test_api_error_exits_1(self):
        payload = {"domain": "example.com", "emails": [], "credits": None,
                   "error": "Hunter HTTP 403: rate limit"}
        with mock.patch.object(hunter, "resolve_api_key",
                               return_value=("synthetic-key", None)), \
                mock.patch.object(hunter, "domain_search", return_value=payload), \
                mock.patch("sys.stdout", new=io.StringIO()):
            code = hunter.main(["domain-search", "example.com"])
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
