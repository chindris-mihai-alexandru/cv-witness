#!/usr/bin/env python3
"""Render the public synthetic example with the canonical template and renderer.

Run from any directory: python3 scripts/render_sample.py
Requires a Chromium-family browser and Poppler's PDF tools.
Only examples/sample-cv.json is read; private resume sources are never used.
"""

import argparse
import html
import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

if __package__:
    from .cv_checks import CheckError, CheckFailure, extract_pdf_text, run_tool as _bounded_run_tool
    from .cv_layout import page_fill_metrics, parse_pages
    from .render_cv import render_html
else:
    from cv_checks import CheckError, CheckFailure, extract_pdf_text, run_tool as _bounded_run_tool
    from cv_layout import page_fill_metrics, parse_pages
    from render_cv import render_html

ROOT = Path(__file__).resolve().parents[1]
SPACING_LADDER = (0.6, 0.65, 0.7, 0.75, 0.8, 0.85, 0.9, 0.95, 1.0, 1.05, 1.1, 1.15, 1.2, 1.25, 1.3,
                  1.35, 1.4, 1.45, 1.5)


def run(*args):
    return _bounded_run_tool(list(args))


BLOCK_FIELDS = {"SUMMARY_2", "SKILLS_BLOCK", "CERTS_BLOCK", "ROLES_BLOCK", "PROJECTS_BLOCK", "EDUCATION_BLOCK"}
SECTION_HEADINGS = ("Professional Summary", "Skills", "Certifications", "Professional Experience", "Projects", "Education", "Languages")


def fill_template(template, fields):
    """Fill the canonical house-style template. Scalar fields are HTML-escaped;
    block fields are trusted HTML supplied by the caller. The field set must
    match the template's placeholders exactly (no missing, no extra)."""
    required = set(re.findall(r"\{\{([A-Z0-9_]+)\}\}", template))
    if set(fields) != required:
        raise ValueError(f"Fields differ from template: missing={required - set(fields)}, extra={set(fields) - required}")

    def fill(match):
        name = match[1]
        value = fields[name]
        return value if name in BLOCK_FIELDS else html.escape(value, quote=True)

    return re.sub(r"\{\{([A-Z0-9_]+)\}\}", fill, template)


def _apply_margin(source, margin_mm):
    """Override the template's page margins to a uniform value (the candidate's
    house preference is 15mm all sides). Only the three margin tokens change."""
    for token in ("--m-top", "--m-side", "--m-bottom"):
        source = re.sub(rf"{token}:\s*[\d.]+mm", f"{token}: {margin_mm}mm", source)
    return source


def _apply_spacing(source, scale):
    """Scale the template's vertical rhythm without touching type or margins.

    Multiplying the gap/section/role tokens and the list-item spacing lets a
    short CV breathe and fill the page evenly instead of leaving a wide footer.
    """
    if scale <= 0:
        raise ValueError("Spacing scale must be positive")
    for token in ("--gap", "--section", "--role"):
        source = re.sub(
            rf"({token}:\s*)([\d.]+)px",
            lambda match: f"{match.group(1)}{round(float(match.group(2)) * scale, 2)}px",
            source,
        )
    for selector in (r"^\s*li", r"^\s*\.certs-list li"):
        source = re.sub(
            rf"(?m)^(\s*{selector} \{{ margin-bottom: )([\d.]+)px",
            lambda match: f"{match.group(1)}{round(float(match.group(2)) * scale, 2)}px",
            source,
        )
    return source


def _apply_font(source, font_pt=None, line_height=None):
    """Override body size/leading tokens without touching layout or margins.

    Guidance for one-page resumes puts body text at 10-12pt with 1.15-1.25
    leading; the template default (9.3pt/1.2) sits below that. The small
    token (contact line, dates, meta) keeps the template's 8.8/9.3 ratio so
    hierarchy is preserved at larger sizes. Bounds keep overrides in the
    legible range instead of manufacturing a fit with tiny type.
    """
    if font_pt is not None:
        if not 8.0 <= font_pt <= 14.0:
            raise ValueError("Body font size must stay within the legible 8-14pt range")
        source = re.sub(r"--font:\s*[\d.]+pt", f"--font: {font_pt}pt", source)
        source = re.sub(r"--small:\s*[\d.]+pt", f"--small: {round(font_pt * 8.8 / 9.3, 2)}pt", source)
    if line_height is not None:
        if not 1.0 <= line_height <= 1.6:
            raise ValueError("Line height must stay within 1.0-1.6")
        source = re.sub(r"--lh:\s*[\d.]+", f"--lh: {line_height}", source)
    return source


def choose_spacing_scale(candidates):
    """Pick the most balanced one-page spacing scale.

    candidates: dicts with scale, pages, top_pt and bottom_pt. Only one-page
    renders qualify; the smallest |bottom-top| wins, and a tie prefers the
    larger scale because it gives the CV more breathing room.
    """
    fitting = [item for item in candidates if item.get("pages") == 1]
    if not fitting:
        return None
    best = min(fitting, key=lambda item: (abs(item["bottom_pt"] - item["top_pt"]), -item["scale"]))
    return best["scale"]


def _space_candidate(fields, pdf, expected_text, margin_mm, scale, no_sandbox, max_pages,
                     font_pt=None, line_height=None):
    """Render one spacing candidate and measure its page fill."""
    try:
        render_fields(fields, pdf, expected_text=expected_text, no_sandbox=no_sandbox,
                      margin_mm=margin_mm, max_pages=max_pages, spacing_scale=scale,
                      font_pt=font_pt, line_height=line_height)
    except CheckFailure as error:
        return {"scale": scale, "pages": error.report.get("pages", max_pages + 1),
                "top_pt": None, "bottom_pt": None}
    try:
        bbox_text = extract_pdf_text(pdf, bbox=True)
    except CheckError:
        bbox_text = ""
    if not bbox_text:
        return {"scale": scale, "pages": 0, "top_pt": None, "bottom_pt": None}
    metrics = page_fill_metrics(parse_pages(bbox_text))
    first = metrics[0] if metrics else {}
    return {"scale": scale, "pages": 1,
            "top_pt": first.get("top_pt"), "bottom_pt": first.get("bottom_pt")}


def render_fields(fields, pdf, expected_text=(), no_sandbox=False, max_pages=1, margin_mm=None,
                  spacing_scale=None, font_pt=None, line_height=None):
    """Render any fields dict through the canonical template + checked renderer.
    This is the single house-style path: the public synthetic sample and any
    tailored CV use the same template and renderer, so their format matches.
    margin_mm overrides the page margins (e.g. 15 for the candidate baseline);
    spacing_scale stretches the vertical rhythm to fill the page;
    font_pt/line_height override body size and leading (see _apply_font)."""
    template = (ROOT / "template.html").read_text(encoding="utf-8")
    filled = fill_template(template, fields)
    if margin_mm is not None:
        filled = _apply_margin(filled, margin_mm)
    if font_pt is not None or line_height is not None:
        filled = _apply_font(filled, font_pt=font_pt, line_height=line_height)
    if spacing_scale is not None:
        filled = _apply_spacing(filled, spacing_scale)
    return render_html(filled, pdf, max_pages=max_pages, expected_text=expected_text,
                       no_sandbox=no_sandbox, replace=True)


COVER_LETTER_FIELDS = {"NAME", "ROLE", "COMPANY", "DATE", "LOCATION", "EMAIL", "LINKEDIN_URL", "GITHUB_URL", "BODY_HTML"}
COVER_LETTER_BLOCK_FIELDS = {"BODY_HTML"}


def render_cover_letter(fields, pdf, expected_text=(), no_sandbox=False, margin_mm=15):
    """Render a one-page cover letter through the checked renderer.

    fields: NAME, ROLE, COMPANY, DATE, LOCATION, EMAIL, LINKEDIN_URL,
    GITHUB_URL (scalars, HTML-escaped) plus BODY_HTML (trusted paragraphs,
    must use only <p>). The letter must still pass cover_letter_check and
    the number gate before delivery; this only guarantees the format.
    """
    template = (ROOT / "templates" / "cover-letter.html").read_text(encoding="utf-8")
    required = set(re.findall(r"\{\{([A-Z0-9_]+)\}\}", template))
    if set(fields) != required:
        raise ValueError(f"Cover-letter fields differ from template: missing={required - set(fields)}, extra={set(fields) - required}")

    def fill(match):
        name = match[1]
        value = fields[name]
        return value if name in COVER_LETTER_BLOCK_FIELDS else html.escape(value, quote=True)

    filled = re.sub(r"\{\{([A-Z0-9_]+)\}\}", fill, template)
    if margin_mm is not None:
        filled = _apply_margin(filled, margin_mm)
    headings = ("Kind regards", fields.get("NAME", ""))
    return render_html(filled, pdf, max_pages=1, expected_text=expected_text or headings,
                       no_sandbox=no_sandbox, replace=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "assets", help="Only synthetic PDF/PNG outputs are written here")
    parser.add_argument("--fields", type=Path, help="Render an arbitrary fields JSON (with a 'fields' key or a bare dict) through the canonical template instead of the synthetic sample")
    parser.add_argument("--output", type=Path, help="PDF destination when --fields is given")
    parser.add_argument("--margin-mm", type=float, help="Uniform page margin in mm (candidate baseline is 15); default keeps the template margins")
    parser.add_argument("--spacing-scale", type=float, help="Multiply vertical rhythm (gaps, section/role spacing, list items) to fill a page evenly; 1 keeps the template")
    parser.add_argument("--font-pt", type=float, help="Override body font size in pt (legible range 8-14); default keeps the template size")
    parser.add_argument("--line-height", type=float, help="Override body line height multiplier (1.0-1.6); default keeps the template leading")
    parser.add_argument("--cover-letter", type=Path, help="Render a cover-letter fields JSON (with a 'fields' key or bare dict) through templates/cover-letter.html instead of the CV template")
    parser.add_argument("--fill-page", action="store_true", help="Try a ladder of spacing scales and keep the most balanced one-page render (ignored with --spacing-scale)")
    parser.add_argument("--max-pages", type=int, default=1, help="Max pages allowed in the rendered PDF (default 1)")
    args = parser.parse_args(argv)
    no_sandbox = os.environ.get("CV_WITNESS_CI_NO_SANDBOX") == "1"
    if args.cover_letter:
        if not args.output:
            raise ValueError("--cover-letter requires --output")
        payload = json.loads(args.cover_letter.expanduser().read_text(encoding="utf-8"))
        letter_fields = payload["fields"] if isinstance(payload, dict) and "fields" in payload else payload
        try:
            report = render_cover_letter(letter_fields, args.output.expanduser().resolve(),
                                         no_sandbox=no_sandbox,
                                         margin_mm=args.margin_mm if args.margin_mm is not None else 15)
        except CheckFailure as error:
            print(json.dumps(error.report, ensure_ascii=False, indent=2))
            raise SystemExit(1)
        print(f"Rendered cover letter {args.output}: {report.get('pages')} page(s), {report.get('text_words')} words, passed={report.get('passed')}.")
        return
    if args.fields:
        if not args.output:
            raise ValueError("--fields requires --output")
        payload = json.loads(args.fields.expanduser().read_text(encoding="utf-8"))
        fields = payload["fields"] if isinstance(payload, dict) and "fields" in payload else payload
        expected = (fields.get("NAME", "" ),) + SECTION_HEADINGS
        if args.fill_page and args.spacing_scale is None:
            with tempfile.TemporaryDirectory(prefix="cv-witness-fill-") as temporary:
                directory = Path(temporary).resolve()
                candidates = [
                    _space_candidate(fields, directory / f"{scale}.pdf", expected,
                                     args.margin_mm, scale, no_sandbox, args.max_pages,
                                     font_pt=args.font_pt, line_height=args.line_height)
                    for scale in SPACING_LADDER
                ]
            chosen = choose_spacing_scale(candidates)
            if chosen is None:
                print(json.dumps({"candidates": candidates}, ensure_ascii=False, indent=2))
                raise SystemExit("fill-page: no spacing scale kept the CV within the page limit")
            print(f"fill-page: chose spacing scale {chosen}")
            args.spacing_scale = chosen
        try:
            report = render_fields(fields, args.output.expanduser().resolve(), expected_text=expected, no_sandbox=no_sandbox, margin_mm=args.margin_mm, max_pages=args.max_pages, spacing_scale=args.spacing_scale, font_pt=args.font_pt, line_height=args.line_height)
        except CheckFailure as error:
            # Surface the structured report (problem codes, page count) instead
            # of collapsing every check failure into one generic message.
            print(json.dumps(error.report, ensure_ascii=False, indent=2))
            raise SystemExit(1)
        print(f"Rendered {args.output}: {report.get('pages')} page(s), {report.get('text_words')} words, passed={report.get('passed')}.")
        return
    fields = json.loads((ROOT / "examples/sample-cv.json").read_text(encoding="utf-8"))["fields"]
    with tempfile.TemporaryDirectory(prefix="cv-witness-sample-") as temporary:
        directory = Path(temporary).resolve()
        pdf = directory / "sample.pdf"
        expected = ("Alex Morgan",) + SECTION_HEADINGS + ("Example Studio (fictional)",)
        render_fields(fields, pdf, expected_text=expected, no_sandbox=no_sandbox)
        run("pdftoppm", "-f", "1", "-l", "1", "-scale-to", "2000", "-singlefile", "-png", str(pdf), str(directory / "sample"))
        image = directory / "sample.png"
        width, height = struct.unpack(">II", image.read_bytes()[16:24])
        assets = args.output_dir.expanduser().resolve()
        assets.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(pdf, assets / "sample-cv.pdf")
        shutil.copyfile(image, assets / "sample-cv.png")
        print(f"Verified synthetic sample: 1 page, {len(fields)} fields, {width}x{height} PNG.")
        print("Published synthetic sample PDF and PNG.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Sample render failed: {error}") from error
