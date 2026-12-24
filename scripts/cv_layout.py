"""Numeric layout checks over `pdftotext -bbox-layout` output.

Pure functions: no tools are run and no CV text is echoed. Reports carry codes,
indices and point measurements only, so they are safe to print.
"""

from collections import Counter
import html
from statistics import median
import re
import unicodedata

PAGE = re.compile(r'<page width="([\d.]+)" height="([\d.]+)">(.*?)</page>', re.S)
LINE = re.compile(r'<line xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">(.*?)</line>', re.S)
WORD = re.compile(r'<word [^>]*>(.*?)</word>', re.S)
SAME_ROW_POINTS = 2.0
PAGE_FILL_TOLERANCE_PT = 20.0
LAYOUT_TOLERANCE_PT = 2.0
STANDARD_HEADINGS = (
    "Professional Summary", "Skills", "Certifications", "Professional Experience",
    "Work Experience", "Projects", "Education", "Publications", "Languages",
)
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
_DATE_PART_RE = re.compile(
    rf"^(?:(?:{_MONTH} \d{{4}})(?: - (?:{_MONTH} \d{{4}}|present))?|present)$")


def normalized_text(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def parse_pages(bbox):
    """Pages of rows; a row joins the lines that share a baseline (title + right-aligned date)."""
    pages = []
    for width, height, body in PAGE.findall(bbox):
        lines = []
        for x0, y0, x1, y1, inner in LINE.findall(body):
            text = normalized_text(html.unescape(" ".join(WORD.findall(inner))))
            if text:
                lines.append({"x0": float(x0), "y0": float(y0), "x1": float(x1), "y1": float(y1), "text": text})
        rows = []
        for line in sorted(lines, key=lambda item: (item["y0"], item["x0"])):
            centre = (line["y0"] + line["y1"]) / 2
            if rows and abs(centre - rows[-1]["centre"]) <= SAME_ROW_POINTS:
                rows[-1]["parts"].append(line)
            else:
                rows.append({"centre": centre, "parts": [line]})
        for row in rows:
            row["parts"].sort(key=lambda item: item["x0"])
            row["x0"] = row["parts"][0]["x0"]
            row["x1"] = max(part["x1"] for part in row["parts"])
            row["y0"] = min(part["y0"] for part in row["parts"])
            row["y1"] = max(part["y1"] for part in row["parts"])
            row["text"] = " ".join(part["text"] for part in row["parts"])
        pages.append({"width": float(width), "height": float(height), "rows": rows})
    return pages


def _matches(row, target):
    return row["text"] == target or row["text"].startswith(target + " ")


def _gaps_before(pages, targets, exact=False):
    """Gap above each matching row; rows that open a page have no measurable gap.

    Invisible sr-only micro-rows (0.1pt text on the contact baseline) are
    skipped when finding the previous row: they are not visual content, and
    measuring from them inflates the first heading's gap by the contact
    line's below-baseline box, which grows with the body font size.
    """
    found, gaps = 0, []
    for page in pages:
        rows = page["rows"]
        for index, row in enumerate(rows):
            if any(row["text"] == t if exact else _matches(row, t) for t in targets):
                found += 1
                prev = index - 1
                while prev >= 0 and rows[prev]["y1"] - rows[prev]["y0"] < 1.0:
                    prev -= 1
                if prev >= 0:
                    gaps.append(row["y0"] - rows[prev]["y1"])
    return found, gaps


def _gaps_after(pages, targets):
    gaps = []
    for page in pages:
        rows = page["rows"]
        for index, row in enumerate(rows[:-1]):
            if any(row["text"] == t for t in targets):
                gaps.append(rows[index + 1]["y0"] - row["y1"])
    return gaps


def _clusters(values, tolerance):
    result = []
    for value in sorted(values):
        if result and value - result[-1][-1] <= tolerance:
            result[-1].append(value)
        else:
            result.append([value])
    return result


def _body_rows(pages, headings):
    """Rows from the first heading onward; the centred header block is excluded."""
    wanted = {normalized_text(h) for h in headings}
    started, body = False, []
    for page in pages:
        for row in page["rows"]:
            started = started or row["text"] in wanted
            if started:
                body.append(row)
    return body


def section_headings(values):
    """Keep only known section landmarks; never treat a candidate name as one."""
    wanted = {normalized_text(item) for item in STANDARD_HEADINGS}
    return [item for item in values if normalized_text(item) in wanted]


def _right_parts(row, dates=None):
    """Parts floated past the row's left edge, optionally matching date strings.

    Shared by date inference and the clearance check so both agree on what a
    right-aligned date looks like.
    """
    for part in row.get("parts", []):
        if part.get("x0", 0) <= row.get("x0", 0):
            continue
        if dates is not None and not any(part.get("text", "").endswith(d) for d in dates):
            continue
        yield part


def right_aligned_dates(pages, headings=()):
    """Infer float-right date strings from the same body rows the check uses."""
    body = _body_rows(pages, headings) if headings else [
        row for page in pages for row in page.get("rows", [])]
    found = []
    for row in body:
        for part in _right_parts(row):
            text = part.get("text", "")
            if _DATE_PART_RE.fullmatch(text) and text not in found:
                found.append(text)
    return found


def page_fill_metrics(pages):
    """Per-page top and bottom whitespace around the text block.

    This is the measurement behind check_page_fill, shared with callers that
    tune spacing. Codes and point measurements only: no CV text is echoed.
    """
    metrics = []
    for index, page in enumerate(pages, 1):
        rows = page.get("rows") or []
        if not rows:
            continue
        top = min(row["y0"] for row in rows)
        bottom = page["height"] - max(row["y1"] for row in rows)
        metrics.append({
            "page": index,
            "top_pt": round(top, 2),
            "bottom_pt": round(bottom, 2),
            "excess_pt": round(bottom - top, 2),
        })
    return metrics


def check_page_fill(pages, tolerance=PAGE_FILL_TOLERANCE_PT):
    """Flag a page whose bottom whitespace greatly exceeds its top whitespace.

    A centred header starts well below the top page margin, so comparing the
    first and last text rows catches an underfilled page without needing the
    CSS margin values. Codes and point measurements only: no CV text is echoed.
    """
    problems = []
    for metric in page_fill_metrics(pages):
        if metric["excess_pt"] > tolerance:
            problems.append({
                "code": "layout_bottom_whitespace",
                "page": metric["page"],
                "top_pt": metric["top_pt"],
                "bottom_pt": metric["bottom_pt"],
                "excess_pt": metric["excess_pt"],
                "allowed_pt": tolerance,
            })
    return problems


def check_bullet_date_clearance(pages, headings=(), right_aligned=(), min_clearance=10.0):
    """Flag indented rows in a dated role/project block that reach its date column.

    A date only shares a band with the bullets under that role or project.
    Justified summary and skills lines span the full text width on a different
    part of the page, so comparing them with a date from another section is a
    false positive. Each date window runs to the next date row or section
    heading, whichever comes first. Reports measurements only: no CV prose.
    """
    all_rows = [row for page in pages for row in page.get("rows", [])]
    body = _body_rows(pages, headings) if headings and all("text" in r for r in all_rows) else all_rows
    dates = [normalized_text(item) for item in right_aligned]
    if not body or not dates:
        return []
    left = min(row["x0"] for row in body)
    date_rows = [i for i, row in enumerate(body) if any(_right_parts(row, dates))]
    if not date_rows:
        return []
    heading_texts = {normalized_text(h) for h in headings}
    problems = []
    for position, index in enumerate(date_rows):
        date_row = body[index]
        parts = list(_right_parts(date_row, dates))
        date_x = min(part["x0"] for part in parts)
        # The date shares its own line with the title/meta: check that text too.
        left_parts = [part for part in date_row.get("parts", []) if part not in parts]
        if left_parts:
            clearance = date_x - max(part["x1"] for part in left_parts)
            if clearance < min_clearance:
                problems.append({
                    "code": "layout_bullet_date_clearance",
                    "clearance_pt": round(clearance, 2),
                    "minimum_pt": min_clearance,
                })
        end = (date_rows[position + 1] if position + 1 < len(date_rows) else len(body))
        for after in range(index + 1, end):
            row = body[after]
            if normalized_text(row.get("text", "")) in heading_texts:
                break
            if row["x0"] <= left + 6:
                continue
            if any(_right_parts(row, dates)):
                continue
            # A date only competes with rows sharing its vertical band. With a
            # float-right date on its own line, the justified bullets below are
            # full-width by design, not collisions. Rows without geometry keep
            # the old behaviour so text-only fixtures remain meaningful.
            if all(key in date_row and key in row for key in ("y0", "y1")):
                if row["y1"] <= date_row["y0"] or row["y0"] >= date_row["y1"]:
                    continue
            clearance = date_x - row["x1"]
            if clearance < min_clearance:
                problems.append({
                    "code": "layout_bullet_date_clearance",
                    "clearance_pt": round(clearance, 2),
                    "minimum_pt": min_clearance,
                })
    return problems


def check_layout(pages, headings=(), gap_groups=(), right_aligned=(), max_left_edges=2,
                 tolerance=1.0, fill_tolerance=None, min_bullet_date_clearance=None):
    """Return problem dicts; an empty list means the geometry is consistent.

    Page fill is opt-in because sparse render fixtures are valid internal test
    inputs. The delivery gate (verify_layout.py) passes a tolerance and enforces it.
    """
    problems = check_page_fill(pages, fill_tolerance) if fill_tolerance is not None else []
    if min_bullet_date_clearance is not None:
        problems += check_bullet_date_clearance(pages, headings, right_aligned,
                                                min_bullet_date_clearance)
    headings = [normalized_text(h) for h in headings]
    if headings:
        found, gaps = _gaps_before(pages, headings, exact=True)
        if found != len(headings):
            problems.append({"code": "layout_target_missing", "group": "headings"})
        if gaps and max(gaps) - min(gaps) > tolerance:
            problems.append({"code": "layout_uneven_gap", "group": "headings", "spread_pt": round(max(gaps) - min(gaps), 2)})
        after = _gaps_after(pages, headings)
        if after and max(after) - min(after) > tolerance:
            problems.append({"code": "layout_uneven_gap", "group": "after_headings", "spread_pt": round(max(after) - min(after), 2)})
        for page in pages:
            if page["rows"] and page["rows"][-1]["text"] in headings:
                problems.append({"code": "layout_orphan_heading"})
    for number, group in enumerate(gap_groups, 1):
        targets = [normalized_text(item) for item in group]
        found, gaps = _gaps_before(pages, targets)
        if found != len(targets):
            problems.append({"code": "layout_target_missing", "group": number})
        if gaps and max(gaps) - min(gaps) > tolerance:
            problems.append({"code": "layout_uneven_gap", "group": number, "spread_pt": round(max(gaps) - min(gaps), 2)})
    body = _body_rows(pages, headings)
    if body and len(_clusters([row["x0"] for row in body], tolerance)) > max_left_edges:
        problems.append({"code": "layout_left_edges", "found": len(_clusters([row["x0"] for row in body], tolerance)), "allowed": max_left_edges})
    dates = [normalized_text(item) for item in right_aligned]
    if dates and body:
        edges, others = [], []
        for row in body:
            for part in row["parts"]:
                (edges if any(part["text"].endswith(d) for d in dates) and part["x0"] > row["x0"] else others).append(part["x1"])
        if len(edges) < len(set(dates)) or not others:
            problems.append({"code": "layout_target_missing", "group": "right_aligned"})
        elif max(edges) - min(edges) > tolerance or abs(max(others) - max(edges)) > 2 * tolerance:
            problems.append({"code": "layout_right_edge", "date_spread_pt": round(max(edges) - min(edges), 2),
                             "text_vs_date_pt": round(max(others) - max(edges), 2)})
    return problems


def layout_metrics(pages, headings=()):
    """Comparable design fingerprint; used for approved-baseline comparison."""
    rows = [row for page in pages for row in page["rows"]]
    body = _body_rows(pages, headings) or rows
    pitches = [round(b["y0"] - a["y0"], 2) for page in pages for a, b in zip(page["rows"], page["rows"][1:])
               if abs(a["x0"] - b["x0"]) < .5 and 0 < b["y0"] - a["y0"] < 16]
    _, gaps = _gaps_before(pages, [normalized_text(h) for h in headings], exact=True)
    return {"left_margin_pt": min(row["x0"] for row in body), "right_edge_pt": max(row["x1"] for row in body),
            "top_pt": pages[0]["rows"][0]["y0"], "line_pitch_pt": Counter(pitches).most_common(1)[0][0] if pitches else None,
            "heading_gap_pt": median(gaps) if gaps else None}


BASELINE_TOLERANCE_PT = {"left_margin_pt": 2.5, "right_edge_pt": 2.5, "top_pt": 4.0, "line_pitch_pt": 1.0, "heading_gap_pt": 3.0}


def compare_baseline(candidate, reference):
    """Metric names and point deltas only; the approved design is never inferred from prose."""
    return [{"code": "baseline_deviation", "metric": name, "delta_pt": round(candidate[name] - reference[name], 2), "allowed_pt": allowed}
            for name, allowed in BASELINE_TOLERANCE_PT.items()
            if candidate.get(name) is not None and reference.get(name) is not None and abs(candidate[name] - reference[name]) > allowed]
