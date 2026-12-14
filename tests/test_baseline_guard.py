"""Advisory baseline-drift guard tests with synthetic text files only."""
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import baseline_guard as guard  # noqa: E402


class BaselineGuardTests(unittest.TestCase):
    def write(self, directory, name, text):
        path = Path(directory) / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_drift_is_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            cv = self.write(directory, "CV.txt", "Alex Morgan\nIT Support Engineer\nSkills\n")
            approved = self.write(directory, "approved.txt",
                                  "Alex Morgan\nAI Engineer\nSkills\n")
            result = guard.check(cv, approved)
        self.assertTrue(result["drift"])
        self.assertEqual(result["role"], "IT Support Engineer")
        self.assertEqual(result["approved_role"], "AI Engineer")
        self.assertIn("approved file", result["recommendation"])

    def test_matching_identity_has_no_drift(self):
        with tempfile.TemporaryDirectory() as directory:
            cv = self.write(directory, "CV.txt", "Alex Morgan\nAI Engineer\n")
            approved = self.write(directory, "approved.txt", "Alex Morgan\nAI Engineer\n")
            result = guard.check(cv, approved)
        self.assertFalse(result["drift"])
        self.assertIn("matches", result["recommendation"])

    def test_missing_approved_file_is_advisory(self):
        with tempfile.TemporaryDirectory() as directory:
            cv = self.write(directory, "CV.txt", "Alex Morgan\nAI Engineer\n")
            result = guard.check(cv, Path(directory) / "missing.txt")
        self.assertIsNone(result["drift"])
        self.assertIn("ask the candidate", result["recommendation"])

    def test_unreadable_cv_is_reported_without_crashing(self):
        with tempfile.TemporaryDirectory() as directory:
            cv = self.write(directory, "CV.xyz", "Alex Morgan\nAI Engineer\n")
            result = guard.check(cv)
        self.assertIsNone(result["role"])
        self.assertIn("error", result)

    def test_identity_lines_tolerate_blank_lines(self):
        name, role = guard.identity_lines("\n  Alex   Morgan  \n\n AI Engineer \n")
        self.assertEqual((name, role), ("Alex Morgan", "AI Engineer"))

    def test_cli_prints_json_and_exits_zero(self):
        with tempfile.TemporaryDirectory() as directory:
            cv = self.write(directory, "CV.txt", "Alex Morgan\nAI Engineer\n")
            stream = io.StringIO()
            with redirect_stdout(stream):
                code = guard.main(["--cv", str(cv), "--approved", str(cv)])
        self.assertEqual(code, 0)
        self.assertFalse(json.loads(stream.getvalue())["drift"])


if __name__ == "__main__":
    unittest.main()
