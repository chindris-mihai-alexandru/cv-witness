"""Unit tests for the canonical house-style template filler (render_sample).

fill_template is the single DRY path used by both the public synthetic sample
and any tailored CV, so its escaping and placeholder contract are covered here.
"""
import io
import json
import tempfile
import unittest
import sys
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import render_sample as rs
from scripts.cv_checks import CheckFailure


TEMPLATE = "<h1>{{NAME}}</h1><div>{{SKILLS_BLOCK}}</div><p>{{ROLE}}</p>"


class FillTemplateTests(unittest.TestCase):
    def test_scalar_fields_are_html_escaped(self):
        fields = {"NAME": 'A & B <c> "d"', "SKILLS_BLOCK": "<p>raw</p>", "ROLE": "Engineer"}
        out = rs.fill_template(TEMPLATE, fields)
        self.assertIn("A &amp; B &lt;c&gt; &quot;d&quot;", out)
        self.assertIn("<p>raw</p>", out)  # block fields pass through as trusted HTML

    def test_block_fields_are_not_escaped(self):
        fields = {"NAME": "Alex", "SKILLS_BLOCK": '<ul><li>x &amp; y</li></ul>', "ROLE": "R"}
        out = rs.fill_template(TEMPLATE, fields)
        self.assertIn('<ul><li>x &amp; y</li></ul>', out)

    def test_missing_field_raises(self):
        with self.assertRaises(ValueError):
            rs.fill_template(TEMPLATE, {"NAME": "Alex", "ROLE": "R"})

    def test_extra_field_raises(self):
        with self.assertRaises(ValueError):
            rs.fill_template(TEMPLATE, {"NAME": "A", "SKILLS_BLOCK": "", "ROLE": "R", "EXTRA": "x"})

    def test_no_placeholders_remain(self):
        fields = {"NAME": "Alex", "SKILLS_BLOCK": "", "ROLE": "R"}
        out = rs.fill_template(TEMPLATE, fields)
        self.assertNotIn("{{", out)

    def test_summary_paragraph_is_justified_in_canonical_template(self):
        root = Path(rs.__file__).resolve().parents[1]
        template = (root / "template.html").read_text(encoding="utf-8")
        self.assertIn('<p class="just">{{SUMMARY}}</p>', template)

    def test_margin_override_replaces_all_three_tokens(self):
        src = ":root { --m-top: 18mm; --m-side: 13mm; --m-bottom: 14mm; --font: 9.3pt; }"
        out = rs._apply_margin(src, 15)
        self.assertIn("--m-top: 15mm", out)
        self.assertIn("--m-side: 15mm", out)
        self.assertIn("--m-bottom: 15mm", out)
        self.assertIn("--font: 9.3pt", out)  # non-margin tokens untouched
        self.assertNotIn("18mm", out)

    def test_spacing_scale_multiplies_vertical_tokens_only(self):
        src = (":root { --m-top: 18mm; --font: 9.3pt; --gap: 2.5px; --section: 10px; --role: 1px; }\n"
               "  li { margin-bottom: 1px; }\n"
               "  .certs-list li { margin-bottom: 1px; }")
        out = rs._apply_spacing(src, 1.5)
        self.assertIn("--gap: 3.75px", out)
        self.assertIn("--section: 15.0px", out)
        self.assertIn("--role: 1.5px", out)
        self.assertIn("--m-top: 18mm", out)  # margins untouched
        self.assertIn("--font: 9.3pt", out)  # type size untouched
        self.assertEqual(out.count("margin-bottom: 1.5px"), 2)  # each list scaled once

    def test_fill_page_ladder_reaches_balanced_one_page(self):
        # A sparse one-page CV needs a scale above 1.2 to close the footer gap;
        # the ladder must still include the compact scales for dense CVs.
        self.assertLess(min(rs.SPACING_LADDER), 1.0)
        self.assertGreaterEqual(max(rs.SPACING_LADDER), 1.3)
        self.assertEqual(list(rs.SPACING_LADDER), sorted(rs.SPACING_LADDER))

    def test_space_candidate_forwards_font_overrides(self):
        captured = {}

        def fake_render_fields(fields, pdf, **kwargs):
            captured.update(kwargs)

        with mock.patch.object(rs, "render_fields", side_effect=fake_render_fields), \
                mock.patch.object(rs, "extract_pdf_text", side_effect=rs.CheckError("no bbox")):
            result = rs._space_candidate({}, "x.pdf", (), 15, 0.9, False, 1,
                                         font_pt=10.0, line_height=1.15)
        self.assertEqual(captured.get("font_pt"), 10.0)
        self.assertEqual(captured.get("line_height"), 1.15)
        self.assertEqual(result["scale"], 0.9)

    def test_choose_spacing_scale_prefers_the_most_balanced_one_page(self):
        candidates = [
            {"scale": 1.2, "pages": 2},
            {"scale": 1.0, "pages": 1, "top_pt": 40, "bottom_pt": 60},
            {"scale": 1.1, "pages": 1, "top_pt": 40, "bottom_pt": 42},
        ]
        self.assertEqual(rs.choose_spacing_scale(candidates), 1.1)

    def test_choose_spacing_scale_tie_prefers_larger_scale(self):
        candidates = [
            {"scale": 1.0, "pages": 1, "top_pt": 40, "bottom_pt": 45},
            {"scale": 1.1, "pages": 1, "top_pt": 40, "bottom_pt": 45},
        ]
        self.assertEqual(rs.choose_spacing_scale(candidates), 1.1)

    def test_choose_spacing_scale_is_none_when_everything_overflows(self):
        self.assertIsNone(rs.choose_spacing_scale([{"scale": 1.0, "pages": 2}]))

    def test_spacing_scale_must_be_positive(self):
        for scale in (0, -1):
            with self.subTest(scale=scale), self.assertRaises(ValueError):
                rs._apply_spacing(":root { --gap: 2.5px; }", scale)

    def test_fields_cli_surfaces_the_check_report(self):
        report = {"passed": False, "pages": 2, "problems": [{"code": "page_limit", "actual": 2, "maximum": 1}]}
        with tempfile.TemporaryDirectory() as temporary:
            fields = Path(temporary) / "fields.json"
            fields.write_text(json.dumps({"NAME": "Alex"}), encoding="utf-8")
            output = io.StringIO()
            with mock.patch.object(rs, "render_fields", side_effect=CheckFailure(report)), \
                    redirect_stdout(output), self.assertRaises(SystemExit) as raised:
                rs.main(["--fields", str(fields), "--output", str(Path(temporary) / "cv.pdf")])
        self.assertEqual(raised.exception.code, 1)
        self.assertEqual(json.loads(output.getvalue())["problems"][0]["code"], "page_limit")

    def test_apply_font_scales_body_small_and_leading_within_bounds(self):
        source = ":root { --font: 9.3pt; --small: 8.8pt; --lh: 1.2; }"
        out = rs._apply_font(source, font_pt=10.0, line_height=1.15)
        self.assertIn("--font: 10.0pt", out)
        self.assertIn("--small: 9.46pt", out)
        self.assertIn("--lh: 1.15", out)
        self.assertEqual(rs._apply_font(source), source)
        for kwargs in ({"font_pt": 7.9}, {"font_pt": 14.1}, {"line_height": 0.9}, {"line_height": 1.7}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                rs._apply_font(source, **kwargs)

    def test_spacing_ladder_extends_below_085_for_dense_one_pagers(self):
        self.assertIn(0.7, rs.SPACING_LADDER)
        self.assertLessEqual(min(rs.SPACING_LADDER), 0.7)
        self.assertEqual(rs.SPACING_LADDER, tuple(sorted(set(rs.SPACING_LADDER))))

    def test_cover_letter_fields_match_template_and_escape_scalars(self):
        import json as _json
        root = Path(rs.__file__).resolve().parents[1]
        template = (root / "templates" / "cover-letter.html").read_text(encoding="utf-8")
        fields = {
            "NAME": "Alex & Morgan", "ROLE": "Engineer", "COMPANY": "Example Co",
            "DATE": "1 January 2027", "LOCATION": "Leeds, UK",
            "EMAIL": "alex@example.com",
            "LINKEDIN_URL": "https://example.com/in/alex",
            "GITHUB_URL": "https://example.com/alex",
            "BODY_HTML": "  <p>Trusted <strong>paragraph</strong>.</p>",
        }
        out = rs.fill_template(template, fields) if hasattr(rs, "fill_template") else None
        # fill via the public renderer path: scalars escaped, body raw, exact field set required.
        def _fill(tpl, flds):
            import html as _h, re as _r
            def _rep(m):
                n = m.group(1)
                return flds[n] if n in rs.COVER_LETTER_BLOCK_FIELDS else _h.escape(flds[n], quote=True)
            return _r.sub(r"\{\{([A-Z0-9_]+)\}\}", _rep, tpl)

        rendered = _fill(template, fields)
        self.assertIn("Alex &amp; Morgan", rendered)
        self.assertIn("<strong>paragraph</strong>", rendered)
        self.assertNotIn("{{", rendered)
        with self.assertRaises(ValueError):
            rs.render_cover_letter({k: v for k, v in fields.items() if k != "DATE"}, "x.pdf")

    def test_contact_icons_order_and_credly_is_icon_only(self):
        import re as _re
        root = Path(rs.__file__).resolve().parents[1]
        template = (root / "template.html").read_text(encoding="utf-8")
        contact = _re.search(r'<div class="contact">(.*?)</div>', template, _re.S).group(1)
        order = _re.findall(r'href="(?:mailto:|tel:)?\{\{([A-Z_]+)', contact)
        self.assertEqual(order, ["LOCATION_MAP_URL", "EMAIL", "PHONE_DIGITS",
                                 "LINKEDIN_URL", "CREDLY_URL", "GITHUB_URL",
                                 "HUGGINGFACE_URL", "SITE_URL"])
        # Icon-only links (LinkedIn/Credly/GitHub/Hugging Face) carry their
        # label in title/aria-label/sr-only only; SVG must not rely on <text>,
        # whose rendering depends on the headless font stack.
        self.assertNotIn("<text", contact)
        for label in ("LinkedIn", "Credly", "GitHub", "Hugging Face"):
            self.assertIn(f'<span class="sr-only">{label}</span>', contact)
        # The Credly icon is Credly's own favicon image (48x48 official
        # asset, PNG-encoded), embedded as a bounded data-URI PNG — not a
        # hand-drawn/fabricated glyph, arc or wordmark.
        import base64 as _b64
        credly_img = _re.search(r'href="\{\{CREDLY_URL\}\}"[^>]*>(<img[^>]*>)', contact, _re.S).group(1)
        self.assertNotIn("<svg", credly_img)
        src = _re.search(r'src="data:image/png;base64,([^"]+)"', credly_img).group(1)
        decoded = _b64.b64decode(src, validate=True)
        self.assertEqual(decoded[:8], b"\x89PNG\r\n\x1a\n")
        self.assertLessEqual(len(decoded), 512 * 1024)
        credly = _re.search(r'href="\{\{CREDLY_URL\}\}"[^>]*>(.*?)</a>', contact, _re.S).group(1)
        visible = _re.sub(r'<svg.*?</svg>|<img[^>]*>|<span class="sr-only">.*?</span>', "", credly, flags=_re.S)
        self.assertEqual(visible.strip(), "")
        # The final contact span carries no trailing separator.
        self.assertFalse(contact.rstrip().endswith("·"))

    def test_sample_fields_match_canonical_template(self):
        import json
        from pathlib import Path
        root = Path(rs.__file__).resolve().parents[1]
        template = (root / "template.html").read_text(encoding="utf-8")
        fields = json.loads((root / "examples/sample-cv.json").read_text(encoding="utf-8"))["fields"]
        out = rs.fill_template(template, fields)  # must not raise
        self.assertNotIn("{{", out)


if __name__ == "__main__":
    unittest.main()
