"""Tests for the parser-safe plain-text CV export."""
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ATSTextExportTest(unittest.TestCase):
    def test_synthetic_fields_export_is_single_column_and_ordered(self):
        import sys
        sys.path.insert(0, str(ROOT / "scripts"))
        import ats_text_export
        fields = json.loads((ROOT / "examples/sample-cv.json").read_text(encoding="utf-8"))["fields"]
        text = ats_text_export.plain_text(fields)
        headings = ["PROFESSIONAL SUMMARY", "SKILLS", "PROFESSIONAL EXPERIENCE",
                    "PROJECTS", "CERTIFICATIONS", "EDUCATION", "LANGUAGES"]
        positions = [text.index(heading) for heading in headings]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("Alex Morgan", text)
        self.assertIn("alex@example.com", text)
        self.assertIn("https://example.com/credly", text)
        self.assertIn("B.Sc. Computer Science", text)
        self.assertIn("Software Engineer - Jan 2023 - Present", text)
        self.assertIn("Report Desk - fictional reporting project; Python, FastAPI, SQLite - 2024", text)
        self.assertNotIn("<p>", text)
        self.assertNotIn("{{", text)
        self.assertTrue(all(not line.startswith("  ") for line in text.splitlines()))

    def test_adjacent_list_items_are_separate_lines(self):
        import sys
        sys.path.insert(0, str(ROOT / "scripts"))
        import ats_text_export
        fields = {
            "NAME": "Jane Example",
            "ROLES_BLOCK": (
                '<div class="role-line"><span class="title">Engineer</span>'
                '<span class="dates">Jan 2024 - Present</span></div>'
                '<div class="role-sub"><ul><li>First grounded bullet.</li>'
                '<li>Second grounded bullet.</li></ul></div>'
            ),
            "PROJECTS_BLOCK": (
                '<div class="project"><div class="proj-line">'
                '<span class="proj-name">Demo</span><span class="meta">- sample</span>'
                '<span class="dates">2024</span></div><ul>'
                '<li>Third grounded bullet.</li><li>Fourth grounded bullet.</li></ul></div>'
            ),
        }
        text = ats_text_export.plain_text(fields)
        self.assertIn("\n- First grounded bullet.\n- Second grounded bullet.\n", text)
        self.assertIn("\n- Third grounded bullet.\n- Fourth grounded bullet.\n", text)
        self.assertNotIn("First grounded bullet.Second", text)

    def test_missing_optional_sections_are_omitted(self):
        import sys
        sys.path.insert(0, str(ROOT / "scripts"))
        import ats_text_export
        text = ats_text_export.plain_text({"NAME": "Jane Example", "EMAIL": "jane@example.com"})
        self.assertNotIn("EDUCATION", text)
        self.assertNotIn("SKILLS", text)
        self.assertIn("Jane Example", text)


if __name__ == "__main__":
    unittest.main()
