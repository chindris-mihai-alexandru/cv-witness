"""Tests for the tool-agnostic layout gate (verify_layout.py).

verify_layout runs cv_checks.validate_pdf + cv_layout.check_layout over an
already-rendered PDF. The non-CLI parts are covered by their own tests; these
cover the CLI: input validation, check-failure passthrough, layout hookup.
"""
import json
import importlib
import sys
import unittest
from pathlib import Path
from unittest import mock
from io import StringIO

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import verify_layout
cv_layout = importlib.import_module("cv_layout")


class GapsBeforeTests(unittest.TestCase):
    def test_sr_only_micro_rows_are_skipped_as_previous_row(self):
        pages = [{"rows": [
            {"y0": 0.0, "y1": 10.0, "text": "body row"},
            {"y0": 20.0, "y1": 20.11, "text": "linkedin credly github"},
            {"y0": 32.0, "y1": 42.0, "text": "professional summary"},
        ]}]
        found, gaps = cv_layout._gaps_before(pages, ["professional summary"], exact=True)
        self.assertEqual(found, 1)
        self.assertEqual(gaps, [22.0])  # measured from the body row, not the 0.1pt sr-only row


class PageFillTests(unittest.TestCase):
    def test_page_fill_metrics_reports_top_bottom_and_excess(self):
        pages = [{"width": 595, "height": 842, "rows": [
            {"y0": 42.0, "y1": 50.0, "text": "a"},
            {"y0": 790.0, "y1": 799.5, "text": "b"},
        ]}]
        self.assertEqual(cv_layout.page_fill_metrics(pages), [
            {"page": 1, "top_pt": 42.0, "bottom_pt": 42.5, "excess_pt": 0.5},
        ])

    def test_underfilled_page_is_flagged(self):
        pages = [{"width": 595, "height": 842, "rows": [
            {"y0": 42.0, "y1": 50.0, "text": "a"},
            {"y0": 60.0, "y1": 70.0, "text": "b"},
        ]}]
        problems = cv_layout.check_page_fill(pages)
        self.assertEqual(len(problems), 1)
        self.assertEqual(problems[0]["code"], "layout_bottom_whitespace")
        self.assertEqual(problems[0]["page"], 1)
        self.assertEqual(problems[0]["top_pt"], 42.0)
        self.assertEqual(problems[0]["bottom_pt"], 772.0)

    def test_balanced_page_passes(self):
        pages = [{"width": 595, "height": 842, "rows": [
            {"y0": 42.9, "y1": 50.0, "text": "a"},
            {"y0": 790.0, "y1": 799.5, "text": "b"},
        ]}]
        self.assertEqual(cv_layout.check_page_fill(pages), [])

    def test_tolerance_boundary_is_allowed(self):
        pages = [{"width": 595, "height": 842, "rows": [
            {"y0": 42.0, "y1": 50.0, "text": "a"},
            {"y0": 770.0, "y1": 780.0, "text": "b"},
        ]}]
        self.assertEqual(cv_layout.check_page_fill(pages), [])

    def test_empty_page_is_ignored(self):
        self.assertEqual(cv_layout.check_page_fill([{"width": 595, "height": 842, "rows": []}]), [])

    def test_section_headings_excludes_candidate_name(self):
        values = ["Mihai Example", "Professional Summary", "Skills", "Projects", "Education"]
        self.assertEqual(cv_layout.section_headings(values),
                         ["Professional Summary", "Skills", "Projects", "Education"])

    def test_bullet_running_into_date_column_is_flagged(self):
        pages = [{"width": 595, "height": 842, "rows": [
            {"x0": 42, "x1": 500, "parts": [
                {"x0": 42, "x1": 200, "text": "engineer"},
                {"x0": 420, "x1": 500, "text": "may 2026 - present"}]},
            {"x0": 55, "x1": 418, "parts": [
                {"x0": 55, "x1": 418, "text": "built a short grounded bullet"}]},
        ]}]
        problems = cv_layout.check_bullet_date_clearance(
            pages, right_aligned=["may 2026 - present"], min_clearance=10)
        self.assertEqual(problems[0]["code"], "layout_bullet_date_clearance")
        self.assertEqual(problems[0]["clearance_pt"], 2.0)

    def test_justified_full_width_line_outside_date_window_is_ignored(self):
        pages = [{"width": 595, "height": 842, "rows": [
            {"x0": 42, "x1": 550, "text": "professional summary", "parts": [
                {"x0": 42, "x1": 550, "text": "professional summary"}]},
            {"x0": 55, "x1": 550, "text": "justified summary line", "parts": [
                {"x0": 55, "x1": 550, "text": "justified summary line"}]},
            {"x0": 42, "x1": 500, "text": "professional experience nov 2022 - apr 2025", "parts": [
                {"x0": 42, "x1": 200, "text": "professional experience"},
                {"x0": 420, "x1": 500, "text": "nov 2022 - apr 2025"}]},
            {"x0": 55, "x1": 400, "text": "a short grounded bullet", "parts": [
                {"x0": 55, "x1": 400, "text": "a short grounded bullet"}]},
        ]}]
        problems = cv_layout.check_bullet_date_clearance(
            pages, headings=["Professional Summary", "Professional Experience"],
            right_aligned=["nov 2022 - apr 2025"], min_clearance=10)
        self.assertEqual(problems, [])

    def test_date_row_left_text_running_into_date_is_flagged(self):
        pages = [{"width": 595, "height": 842, "rows": [
            {"x0": 42, "x1": 500, "y0": 100, "y1": 110, "parts": [
                {"x0": 42, "x1": 430, "y0": 100, "y1": 110, "text": "project - long meta"},
                {"x0": 420, "x1": 500, "y0": 100, "y1": 110, "text": "may 2026 - present"}]},
        ]}]
        problems = cv_layout.check_bullet_date_clearance(
            pages, right_aligned=["may 2026 - present"], min_clearance=10)
        self.assertEqual(problems[0]["code"], "layout_bullet_date_clearance")
        self.assertEqual(problems[0]["clearance_pt"], -10.0)

    def test_justified_bullets_below_the_date_line_are_not_collisions(self):
        pages = [{"width": 595, "height": 842, "rows": [
            {"x0": 42, "x1": 500, "y0": 100, "y1": 110, "parts": [
                {"x0": 42, "x1": 200, "y0": 100, "y1": 110, "text": "engineer"},
                {"x0": 420, "x1": 500, "y0": 100, "y1": 110, "text": "may 2026 - present"}]},
            {"x0": 55, "x1": 558, "y0": 112, "y1": 122, "parts": [
                {"x0": 55, "x1": 558, "y0": 112, "y1": 122, "text": "justified full width bullet"}]},
        ]}]
        problems = cv_layout.check_bullet_date_clearance(
            pages, right_aligned=["may 2026 - present"], min_clearance=10)
        self.assertEqual(problems, [])

    def test_bullet_same_band_as_date_is_still_flagged(self):
        pages = [{"width": 595, "height": 842, "rows": [
            {"x0": 42, "x1": 500, "y0": 100, "y1": 110, "parts": [
                {"x0": 42, "x1": 200, "y0": 100, "y1": 110, "text": "engineer"},
                {"x0": 420, "x1": 500, "y0": 100, "y1": 110, "text": "may 2026 - present"}]},
            {"x0": 55, "x1": 418, "y0": 102, "y1": 112, "parts": [
                {"x0": 55, "x1": 418, "y0": 102, "y1": 112, "text": "bullet touching the date column"}]},
        ]}]
        problems = cv_layout.check_bullet_date_clearance(
            pages, right_aligned=["may 2026 - present"], min_clearance=10)
        self.assertEqual(problems[0]["code"], "layout_bullet_date_clearance")
        self.assertEqual(problems[0]["clearance_pt"], 2.0)

    def test_each_role_uses_its_own_date_column(self):
        pages = [{"width": 595, "height": 842, "rows": [
            {"x0": 42, "x1": 200, "text": "professional experience", "parts": [
                {"x0": 42, "x1": 200, "text": "professional experience"}]},
            {"x0": 42, "x1": 500, "text": "engineer jan 2020 - jan 2021", "parts": [
                {"x0": 42, "x1": 200, "text": "engineer"},
                {"x0": 420, "x1": 500, "text": "jan 2020 - jan 2021"}]},
            {"x0": 55, "x1": 400, "text": "first bullet", "parts": [
                {"x0": 55, "x1": 400, "text": "first bullet"}]},
            {"x0": 42, "x1": 500, "text": "engineer jan 2021 - jan 2022", "parts": [
                {"x0": 42, "x1": 200, "text": "engineer"},
                {"x0": 430, "x1": 500, "text": "jan 2021 - jan 2022"}]},
            {"x0": 55, "x1": 500, "text": "overlong second bullet", "parts": [
                {"x0": 55, "x1": 500, "text": "overlong second bullet"}]},
        ]}]
        problems = cv_layout.check_bullet_date_clearance(
            pages, headings=["Professional Experience"],
            right_aligned=["jan 2020 - jan 2021", "jan 2021 - jan 2022"], min_clearance=10)
        self.assertEqual(len(problems), 1)
        self.assertEqual(problems[0]["clearance_pt"], -70.0)

    def test_baseline_comparison_reports_metrics_only(self):
        reference = {"left_margin_pt": 42.0, "right_edge_pt": 558.0, "top_pt": 42.9,
                     "line_pitch_pt": 12.0, "heading_gap_pt": 15.0}
        candidate = dict(reference, left_margin_pt=48.0)
        problems = cv_layout.compare_baseline(candidate, reference)
        self.assertEqual(problems, [{"code": "baseline_deviation", "metric": "left_margin_pt",
                                     "delta_pt": 6.0, "allowed_pt": 2.5}])

    def test_right_aligned_dates_are_inferred_from_float_right_parts(self):
        pages = [{"width": 595, "height": 842, "rows": [
            {"x0": 42, "x1": 500, "parts": [
                {"x0": 42, "x1": 200, "text": "engineer"},
                {"x0": 420, "x1": 500, "text": "may 2026 - present"}]},
            {"x0": 42, "x1": 500, "parts": [
                {"x0": 42, "x1": 500, "text": "diploma 2024"}]},
        ]}]
        self.assertEqual(cv_layout.right_aligned_dates(pages), ["may 2026 - present"])


class VerifyLayoutCliTests(unittest.TestCase):
    @mock.patch("sys.argv", ["verify_layout", "/nonexistent-verify-layout.pdf"])
    def test_missing_file_returns_2(self):
        code = verify_layout.main()
        self.assertEqual(code, 2)

    @mock.patch("sys.argv", ["verify_layout", "cv.pdf"])
    def test_over_size_pdf_rejected(self):
        with mock.patch.object(verify_layout.Path, "is_file", return_value=True), \
             mock.patch.object(verify_layout.Path, "stat") as st, \
             mock.patch("sys.stderr"):
            st.return_value.st_size = verify_layout.MAX_BYTES + 1
            code = verify_layout.main()
        self.assertEqual(code, 2)

    @mock.patch("sys.argv", ["verify_layout", "cv.pdf"])
    def test_default_expected_headings_are_mandatory_only(self):
        """Optional sections may be omitted; only mandatory headings are default."""
        def fake_validate(path, paper, max_pages, expected, posting,
                          source_html=None, ordered_text=(),
                          strict_ordered_text=False):
            self.assertEqual(tuple(expected), verify_layout.MANDATORY_HEADINGS)
            return {"passed": True, "problems": []}

        with mock.patch.object(verify_layout.Path, "is_file", return_value=True), \
             mock.patch.object(verify_layout.Path, "stat") as st, \
             mock.patch.object(verify_layout, "validate_pdf",
                               side_effect=fake_validate), \
             mock.patch.object(verify_layout, "extract_pdf_text",
                            return_value='<page width="595" height="110">'
                       '<line xMin="42" yMin="42" xMax="100" yMax="50"><word xMin="42" yMin="42" xMax="100" yMax="50">Professional Summary</word></line>'
                       '<line xMin="42" yMin="55" xMax="100" yMax="63"><word xMin="42" yMin="55" xMax="100" yMax="63">Skills</word></line>'
                       '<line xMin="42" yMin="68" xMax="100" yMax="76"><word xMin="42" yMin="68" xMax="100" yMax="76">Professional Experience</word></line>'
                       '<line xMin="42" yMin="81" xMax="100" yMax="89"><word xMin="42" yMin="81" xMax="100" yMax="89">Education</word></line>'
                       '<line xMin="42" yMin="94" xMax="100" yMax="99"><word xMin="42" yMin="94" xMax="100" yMax="99">Body</word></line>'
                       '</page>'), \
             mock.patch("sys.stdout"):
            st.return_value.st_size = 1000
            code = verify_layout.main()
        self.assertEqual(code, 0)

    @mock.patch("sys.argv", ["verify_layout", "cv.pdf"])
    def test_page_limit_failure_returns_1(self):
        def fake_validate(*args_item, **kwargs):
            return {"passed": False,
                    "problems": [{"code": "page_limit", "actual": 2, "maximum": 1}]}
        with mock.patch.object(verify_layout.Path, "is_file", return_value=True), \
             mock.patch.object(verify_layout.Path, "stat") as st, \
             mock.patch.object(verify_layout, "validate_pdf",
                               side_effect=fake_validate), \
             mock.patch.object(verify_layout, "extract_pdf_text", return_value=""), \
             mock.patch("sys.stdout"):
            st.return_value.st_size = 1000
            code = verify_layout.main()
        self.assertEqual(code, 1)

    @mock.patch("sys.argv", ["verify_layout", "cv.pdf", "--json"])
    def test_pdftotext_failure_fails_closed(self):
        def fake_validate(*args_item, **kwargs):
            return {"passed": True, "problems": []}
        out = StringIO()
        with mock.patch.object(verify_layout.Path, "is_file", return_value=True), \
             mock.patch.object(verify_layout.Path, "stat") as st, \
             mock.patch.object(verify_layout, "validate_pdf",
                               side_effect=fake_validate), \
             mock.patch.object(verify_layout, "extract_pdf_text",
                               side_effect=verify_layout.CheckError("boom")), \
             mock.patch("sys.stdout", out):
            st.return_value.st_size = 1000
            code = verify_layout.main()
        self.assertEqual(code, 1)
        report = json.loads(out.getvalue())
        self.assertEqual(report["layout_problems"][0]["code"], "layout_check_unavailable")

    @mock.patch("sys.argv", ["verify_layout", "cv.pdf", "--json"])
    def test_bottom_whitespace_problem_fails_cli(self):
        def fake_validate(*args_item, **kwargs):
            return {"passed": True, "problems": []}
        bbox = ('<page width="595" height="842">'
                '<line xMin="42" yMin="42" xMax="100" yMax="50"><word xMin="42" yMin="42" xMax="100" yMax="50">A</word></line>'
                '<line xMin="42" yMin="60" xMax="100" yMax="70"><word xMin="42" yMin="60" xMax="100" yMax="70">B</word></line>'
                '</page>')
        run = bbox
        out = StringIO()
        with mock.patch.object(verify_layout.Path, "is_file", return_value=True), \
             mock.patch.object(verify_layout.Path, "stat") as st, \
             mock.patch.object(verify_layout, "validate_pdf",
                               side_effect=fake_validate), \
             mock.patch.object(verify_layout, "extract_pdf_text", return_value=run), \
             mock.patch("sys.stdout", out):
            st.return_value.st_size = 1000
            code = verify_layout.main()
        self.assertEqual(code, 1)
        report = json.loads(out.getvalue())
        self.assertEqual(report["layout_problems"][0]["code"], "layout_bottom_whitespace")

    @mock.patch("sys.argv", ["verify_layout", "cv.pdf", "--json"])
    def test_layout_problems_append_to_report(self):
        def fake_validate(*args_item, **kwargs):
            return {"passed": True, "problems": []}
        run = "<page width='595' height='842'></page>"
        out = StringIO()
        with mock.patch.object(verify_layout.Path, "is_file", return_value=True), \
             mock.patch.object(verify_layout.Path, "stat") as st, \
             mock.patch.object(verify_layout, "validate_pdf",
                               side_effect=fake_validate), \
             mock.patch.object(verify_layout, "extract_pdf_text", return_value=run), \
             mock.patch.object(verify_layout, "parse_pages", return_value=[]), \
             mock.patch.object(verify_layout, "check_layout",
                               return_value=[{"code": "bullet_edge", "detail": "x"}]), \
             mock.patch("sys.stdout", out):
            st.return_value.st_size = 1000
            code = verify_layout.main()
        self.assertEqual(code, 1)
        report = json.loads(out.getvalue())
        self.assertEqual(report["layout_problems"][0]["code"], "bullet_edge")


if __name__ == "__main__":
    unittest.main()
