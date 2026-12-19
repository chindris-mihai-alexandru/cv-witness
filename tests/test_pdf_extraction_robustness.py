"""Regression tests: a failing pdftotext must never look like an empty CV.

Before the shared-extraction refactor, bullet_audit exited 0 on a corrupt
PDF (empty text, no bullets to flag) and humane_audit crashed with a raw
traceback. Every extraction path now goes through cv_checks.run_tool
(bounded, timed out, nonzero exit = error) and exits 2 cleanly.
"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run_script(name, *args):
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts" / name), *args],
        capture_output=True, text=True, timeout=120)


class CorruptPdfTests(unittest.TestCase):
    def setUp(self):
        fd, self.bad = tempfile.mkstemp(suffix=".pdf")
        Path(self.bad).write_bytes(b"not a pdf at all")
        self.addCleanup(Path(self.bad).unlink, missing_ok=True)

    def test_bullet_audit_fails_closed(self):
        r = run_script("bullet_audit.py", self.bad)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_humane_audit_fails_cleanly(self):
        r = run_script("humane_audit.py", self.bad)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_ats_validate_fails_closed(self):
        r = run_script("ats_validate.py", self.bad)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_knockout_check_fails_closed(self):
        posting = ROOT / "README.md"
        r = run_script("knockout_check.py", "--posting", str(posting), "--cv", self.bad)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_extract_pdf_text_rejects_corrupt_pdf(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        import cv_checks
        with self.assertRaises(cv_checks.CheckError):
            cv_checks.extract_pdf_text(self.bad)


class MissingInputTests(unittest.TestCase):
    def test_bullet_audit_missing_file_exits_2(self):
        r = run_script("bullet_audit.py", "/nonexistent-cvw-robustness.pdf")
        self.assertEqual(r.returncode, 2)

    def test_humane_audit_missing_file_exits_2(self):
        r = run_script("humane_audit.py", "/nonexistent-cvw-robustness.pdf")
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("Traceback", r.stderr)


if __name__ == "__main__":
    unittest.main()


class BlankPdfTests(unittest.TestCase):
    BLANK_PDF = (b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
                 b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
                 b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]>>endobj\n"
                 b"trailer<</Root 1 0 R>>\n")

    def test_bullet_audit_rejects_blank_pdf(self):
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
            f.write(self.BLANK_PDF)
            blank = f.name
        self.addCleanup(Path(blank).unlink, missing_ok=True)
        r = run_script("bullet_audit.py", blank)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)


class HuggingFaceIconTests(unittest.TestCase):
    def test_template_uses_official_hf_glyph_not_text_mark(self):
        template = (ROOT / "template.html").read_text(encoding="utf-8")
        self.assertIn('href="{{HUGGINGFACE_URL}}"', template)
        # Official Simple Icons huggingface path (CC0), filled monochrome.
        self.assertIn("M1.4446 11.5059", template)
        # The glyph spans the full 0..24 width; without padding its edge
        # strokes clip against the SVG viewport (perceived as cut off).
        self.assertIn('viewBox="-1 0 26 24"', template)
        self.assertNotIn("hf-mark", template)
        self.assertNotIn('aria-hidden="true">HF<', template)
