"""Regression tests: network response reads are size-bounded everywhere.

Before: bookface/comp/company/eu/hunter/trust scripts used bare
``response.read()`` — an oversized or slow-drip server could exhaust
memory despite the socket timeout. All now go through
``cv_checks.read_http_bytes`` (hard cap, chunked).
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import cv_checks
from scripts import eu_network


class FakeStream:
    def __init__(self, chunks):
        self.chunks = list(chunks)

    def read(self, n=-1):
        if not self.chunks:
            return b""
        return self.chunks.pop(0)


class ReadHttpBytesTests(unittest.TestCase):
    def test_under_limit_joins_chunks(self):
        self.assertEqual(cv_checks.read_http_bytes(FakeStream([b"ab", b"cd"]), limit=10), b"abcd")

    def test_over_limit_raises(self):
        with self.assertRaises(cv_checks.CheckError):
            cv_checks.read_http_bytes(FakeStream([b"x" * 70000]), limit=65536)

    def test_exact_limit_ok(self):
        data = b"y" * 65536
        self.assertEqual(cv_checks.read_http_bytes(FakeStream([data]), limit=65536), data)


class EuNetworkBoundTests(unittest.TestCase):
    def test_oversized_response_raises_domain_error(self):
        fake = FakeStream([b"x" * 65536] * 70)
        ctx = mock.MagicMock()
        ctx.__enter__.return_value = fake
        ctx.__exit__.return_value = False
        with mock.patch.object(eu_network.urllib.request, "urlopen", return_value=ctx):
            with self.assertRaises(eu_network.EuNetworkError):
                eu_network._get("https://example.invalid/jobs", timeout=1)


if __name__ == "__main__":
    unittest.main()


class ReadBoundedTextTests(unittest.TestCase):
    def test_over_limit_raises(self):
        import io
        with self.assertRaises(cv_checks.CheckError):
            cv_checks.read_bounded_text(io.StringIO("x" * 100), limit=10)

    def test_under_limit_returns_text(self):
        import io
        self.assertEqual(cv_checks.read_bounded_text(io.StringIO("abc"), limit=10), "abc")
