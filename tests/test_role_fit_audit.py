"""Contract tests for the generic role-fit audit.

The audit is advisory and lexical: these tests pin the segmentation and
evidence rules with synthetic data, never a real candidate's documents.
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import role_fit_audit as rfa  # noqa: E402


FOUNDATION = """# Master CV
Alex Morgan, software engineer.
Python services with FastAPI and pytest. Git and GitHub Actions.
Built a RAG system with ChromaDB and Pydantic validation.
No hardware design experience.
"""

BULLET_POSTING = """Graduate ML Hardware Verification Engineer
Arm, Lund, Sweden.

What you could be doing:
- Develop tests for GPU hardware in SystemVerilog.
- Write Python automation for coverage analysis.
- Train and evaluate machine learning models with PyTorch.
- Explain findings clearly to colleagues.

Qualities that help:
- Knowledge of computer architecture.
"""

PROSE_POSTING = """Software Engineer
Example Corp.

Requirements
You have strong Python skills. You have worked with REST APIs and Git.
You can communicate with non-technical stakeholders.

Benefits
Free lunch and a bicycle.
"""


class RoleFitAuditTests(unittest.TestCase):
    def audit(self, posting, foundation=FOUNDATION):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            posting_path = base / "posting.txt"
            foundation_path = base / "foundation.md"
            posting_path.write_text(posting, encoding="utf-8")
            foundation_path.write_text(foundation, encoding="utf-8")
            return rfa.audit(str(posting_path), str(foundation_path))

    def test_about_the_job_prose_is_not_a_requirement(self):
        posting = """Software Engineer
Example Corp.

Requirements
You have strong Python skills. You have worked with REST APIs.

About the job
Site Reliability Engineering is what you get when you treat operations as if it's a software problem.
You will join a global team.

Responsibilities
- Write product or system development code.
"""
        report = self.audit(posting)
        texts = [item["text"] for item in report["requirements"]]
        self.assertEqual(report["requirement_count"], 3, texts)
        self.assertFalse(any("what you get" in text for text in texts))
        self.assertFalse(any("global team" in text for text in texts))

    def test_bullets_are_individual_requirements(self):
        report = self.audit(BULLET_POSTING)
        self.assertEqual(report["requirement_count"], 5)
        self.assertNotIn("warning", report)

    def test_requirement_can_have_several_categories(self):
        report = self.audit(BULLET_POSTING)
        systemverilog = report["requirements"][0]
        self.assertIn("hardware", systemverilog["categories"])
        self.assertIn("testing", systemverilog["categories"])

    def test_missing_hardware_term_is_a_gap_not_a_keyword_pass(self):
        report = self.audit(BULLET_POSTING)
        systemverilog = report["requirements"][0]
        self.assertEqual(systemverilog["verdict"], "gap")
        self.assertIn("systemverilog", systemverilog["missing_terms"])

    def test_python_requirement_matches_when_foundation_has_it(self):
        report = self.audit(BULLET_POSTING)
        python = report["requirements"][1]
        self.assertEqual(python["verdict"], "matched")
        self.assertIn("python", python["matched_terms"])

    def test_prose_under_requirements_heading_is_split(self):
        report = self.audit(PROSE_POSTING)
        texts = [item["text"] for item in report["requirements"]]
        self.assertEqual(report["requirement_count"], 3, texts)
        self.assertTrue(any("REST APIs" in text for text in texts))
        self.assertFalse(any("bicycle" in text for text in texts))

    def test_no_requirements_is_never_a_fake_single_block_pass(self):
        report = self.audit("Apply now\nCookie settings\n")
        self.assertEqual(report["requirement_count"], 0)
        self.assertEqual(report["summary"]["total"], 0)
        self.assertIn("warning", report)

    def test_question_heading_is_not_a_requirement(self):
        posting = ("What will your responsibilities be?\n"
                   "- Assist with data processing pipelines.\n"
                   "- Use Python to transform and validate data.\n")
        report = self.audit(posting)
        texts = [item["text"] for item in report["requirements"]]
        self.assertNotIn("What will your responsibilities be?", texts)
        self.assertEqual(report["requirement_count"], 2, texts)

    def test_location_line_is_not_a_requirement(self):
        report = self.audit(BULLET_POSTING + "\nRequirements\nLund, Sweden\n")
        self.assertEqual(report["requirement_count"], 5)

    def test_cli_reports_gaps_with_exit_code_one(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            posting = base / "posting.txt"
            foundation = base / "foundation.md"
            posting.write_text(BULLET_POSTING, encoding="utf-8")
            foundation.write_text(FOUNDATION, encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "role_fit_audit.py"),
                 str(posting), str(foundation), "--report"],
                capture_output=True, text=True, timeout=30,
            )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertNotIn("Verdict: PASS", result.stdout)
        self.assertIn("REVIEW REQUIRED", result.stdout)
        self.assertNotIn("Alex Morgan", result.stdout)

    def test_json_output_is_structured(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            posting = base / "posting.txt"
            foundation = base / "foundation.md"
            output = base / "report.json"
            posting.write_text(BULLET_POSTING, encoding="utf-8")
            foundation.write_text(FOUNDATION, encoding="utf-8")
            subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "role_fit_audit.py"),
                 str(posting), str(foundation), "--output", str(output)],
                capture_output=True, text=True, timeout=30, check=False,
            )
            report = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(report["summary"]["total"], report["requirement_count"])
        self.assertEqual(
            report["summary"]["total"],
            report["summary"]["matched"] + report["summary"]["partial"] + report["summary"]["gap"],
        )


if __name__ == "__main__":
    unittest.main()
