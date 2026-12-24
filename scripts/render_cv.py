#!/usr/bin/env python3
"""Render self-contained local HTML and check the PDF before publishing it."""

import argparse
import base64
import binascii
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

if __package__:
    from .cv_checks import CheckError, CheckFailure, MARKER, MAX_BYTES, validate_pdf
else:
    from cv_checks import CheckError, CheckFailure, MARKER, MAX_BYTES, validate_pdf

MAC_BROWSERS = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
)


def browser_path(explicit=None):
    explicit = explicit or os.environ.get("CV_WITNESS_BROWSER")
    choices = [explicit]
    choices += list(MAC_BROWSERS)
    choices += [shutil.which(name) for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge")]
    for choice in choices:
        if not choice:
            continue
        executable = Path(choice).expanduser()
        if executable.is_file() and os.access(executable, os.X_OK):
            return str(executable.absolute())
        if explicit:
            break
    raise CheckError("No Chromium-family browser found; set --browser or CV_WITNESS_BROWSER to an executable.")


def page_css(source, paper):
    """Override the one explicit paper declaration, never silently use browser defaults."""
    if paper not in {"a4", "letter"}:
        raise CheckError("Paper must be a4 or letter.")
    matches = list(re.finditer(r"@page\s*\{[^{}]*\}", source, flags=re.I))
    if len(matches) != 1:
        raise CheckError("Self-contained HTML must have exactly one explicit @page rule.")
    rule = matches[0]
    size = re.compile(r"(?<![-\w])size\s*:\s*[^;{}]+(?=;|\})", re.I)
    if len(size.findall(rule[0])) != 1:
        raise CheckError("The @page rule must declare exactly one paper size.")
    replacement = size.sub("size: " + ("A4" if paper == "a4" else "letter"), rule[0])
    return source[:rule.start()] + replacement + source[rule.end():]


def checked_source(path, paper):
    path = Path(path).expanduser().absolute()
    if path.suffix.lower() not in {".html", ".htm"} or not path.is_file() or not 0 < path.stat().st_size <= MAX_BYTES:
        raise CheckError("Select a nonempty, self-contained HTML file within 16 MiB.")
    try:
        source = path.read_text(encoding="utf-8-sig")
    except UnicodeError as error:
        raise CheckError("Source HTML must be UTF-8.") from error
    return validate_source(source, paper)


# Embedded raster icons (e.g. an official favicon PNG) may ship as a data
# URI, but only as a bounded, signature-checked PNG: external or relative
# resources stay forbidden, and an oversized payload cannot bloat the render.
DATA_PNG_MAX_BYTES = 512 * 1024
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _is_bounded_data_png(value):
    if not value or not re.fullmatch(r"data:image/png;base64,[A-Za-z0-9+/]+={0,2}", value):
        return False
    payload = value.split(",", 1)[1]
    if len(payload) % 4:
        return False
    try:
        decoded = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError):
        return False
    return len(decoded) <= DATA_PNG_MAX_BYTES and decoded.startswith(_PNG_SIGNATURE)


class SourcePreflight(HTMLParser):
    """Inspect markup and style declarations, not the candidate's prose."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.in_style = False
        self.styles = []

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "iframe", "object", "embed", "base", "link", "meta-refresh"}:
            raise CheckError("Source HTML must be self-contained, without active markup or external resources.")
        attributes = dict(attrs)
        if tag == "meta" and attributes.get("http-equiv", "").lower() == "refresh":
            raise CheckError("Source HTML cannot redirect the rendering browser.")
        for key, value in attrs:
            if key == "src" and tag == "img" and _is_bounded_data_png(value or ""):
                continue
            if key in {"src", "srcset", "poster", "background"} or key.startswith("on"):
                raise CheckError("Render assets and active attributes must not load external content.")
            if key == "href" and tag != "a":
                raise CheckError("Only text links are supported in self-contained render input.")
            if key == "style" and value:
                self.styles.append(value)
        if tag == "style":
            self.in_style = True

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag == "style":
            self.in_style = False

    def handle_data(self, data):
        if self.in_style:
            self.styles.append(data)


def _decode_css_escapes(value):
    """Decode CSS escapes before checking resource-loading tokens."""
    escape = re.compile(r"\\([0-9a-fA-F]{1,6})(?:\r\n|[\t\n\r\f ])?|\\([^\n\r\f0-9a-fA-F])|\\(?:\r\n|[\t\n\r\f])")

    def replace(match):
        if match[1]:
            codepoint = int(match[1], 16)
            return "\ufffd" if codepoint == 0 or codepoint > 0x10FFFF or 0xD800 <= codepoint <= 0xDFFF else chr(codepoint)
        return match[2] or ""

    return escape.sub(replace, value)


def validate_source(source, paper):
    if not isinstance(source, str) or not source.strip() or len(source.encode("utf-8")) > MAX_BYTES:
        raise CheckError("Source HTML must be nonempty UTF-8 text within 16 MiB.")
    if MARKER.search(source):
        raise CheckError("Source HTML contains unresolved template or fill markers.")
    # A narrow bundled-template preflight, not a general hostile-HTML sanitizer.
    preflight = SourcePreflight()
    preflight.feed(source)
    preflight.close()
    if any(re.search(r"@import\b|url\s*\(", _decode_css_escapes(style), re.I) for style in preflight.styles):
        raise CheckError("Source styles must not load external or relative resources.")
    return page_css(source, paper)


def complete_pdf(path):
    """A write-completion signal only; Poppler still validates the candidate."""
    try:
        size = path.stat().st_size
        if not 8 < size <= MAX_BYTES:
            return None
        with path.open("rb") as document:
            if document.read(5) != b"%PDF-":
                return None
            document.seek(max(0, size - 1024))
            if not document.read().rstrip().endswith(b"%%EOF"):
                return None
        return size
    except OSError:
        return None


def browser_command(browser, source, pdf, profile, no_sandbox=False):
    command = [browser, "--headless", "--disable-gpu", "--no-pdf-header-footer",
               "--disable-background-networking", "--disable-extensions",
               "--no-first-run", "--no-default-browser-check",
               "--host-resolver-rules=MAP * ~NOTFOUND",
               "--user-data-dir=" + str(profile), "--print-to-pdf=" + str(pdf)]
    if no_sandbox:
        command.append("--no-sandbox")
    return command + [source.as_uri()]


def run_browser(command, pdf, timeout=90, stderr=subprocess.DEVNULL):
    """Wait for a stable candidate, not an indefinitely lingering browser UI."""
    try:
        with subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=stderr,
                              start_new_session=True) as process:
            deadline = time.monotonic() + timeout
            previous_size = None
            stable_since = None
            try:
                while time.monotonic() < deadline:
                    size = complete_pdf(pdf)
                    if size is not None:
                        if size != previous_size:
                            stable_since = time.monotonic()
                        elif time.monotonic() - stable_since >= .5:
                            if process.poll() not in (None, 0):
                                raise CheckError("Browser exited unsuccessfully; no output was published.")
                            return
                    else:
                        stable_since = None
                    previous_size = size
                    if process.poll() is not None and size is None:
                        raise CheckError("Browser produced no completed PDF; no output was published.")
                    time.sleep(.1)
                raise CheckError("Browser PDF production timed out; no output was published.")
            finally:
                # A separate session and fresh profile isolate this invocation.
                # Never search for or stop the user's shared browser. Cleanup is
                # best effort: a process that exited between poll and kill may
                # report ProcessLookupError or PermissionError on macOS.
                if process.poll() is None:
                    for signal_number in (signal.SIGTERM, signal.SIGKILL):
                        try:
                            os.killpg(process.pid, signal_number)
                        except (ProcessLookupError, PermissionError):
                            pass
                        try:
                            process.wait(timeout=2)
                            break
                        except subprocess.TimeoutExpired:
                            continue
                    else:
                        try:
                            process.kill()
                        except (ProcessLookupError, PermissionError, OSError):
                            pass
    except (OSError, subprocess.SubprocessError) as error:
        raise CheckError("Browser rendering failed; no output was published.") from error


def render_html(source, output, paper="a4", max_pages=1, expected_text=(),
                posting=None, overlap_policy="strict", explicit_browser=None,
                replace=False, no_sandbox=False, ordered_text=(), strict_ordered_text=False):
    output = Path(os.path.abspath(Path(output).expanduser()))
    if any(component.is_symlink() for component in (output,) + tuple(output.parents)):
        raise CheckError("Output paths must not follow symlinked files or directories; use a canonical destination.")
    if output.suffix.lower() != ".pdf":
        raise CheckError("Output must be a non-symlink PDF path.")
    if output.exists() and not replace:
        raise CheckError("Output already exists; use --replace only for an intentional replacement.")
    if output.exists() and (not output.is_file() or output.stat().st_nlink != 1):
        raise CheckError("Output must be an ordinary, non-linked file.")
    if type(max_pages) is not int or not 1 <= max_pages <= 30:
        raise CheckError("Choose an explicit page limit between 1 and 30.")
    source = validate_source(source, paper)
    if no_sandbox and os.environ.get("CI", "").lower() != "true":
        raise CheckError("Disabling the browser sandbox requires an explicitly isolated CI runner (CI=true).")
    browser = browser_path(explicit_browser)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="cv-witness-render-") as temporary:
        directory = Path(temporary)
        html_path = directory / "source.html"
        pdf_path = directory / "candidate.pdf"
        html_path.write_text(source, encoding="utf-8")
        command = browser_command(browser, html_path, pdf_path, directory / "browser-profile", no_sandbox)
        run_browser(command, pdf_path)
        report = validate_pdf(pdf_path, paper, max_pages, expected_text, posting,
                              overlap_policy, source_html=source, ordered_text=ordered_text,
                              strict_ordered_text=strict_ordered_text)
        if not report["passed"]:
            raise CheckFailure(report)
        # Layout gate: verify date right-alignment, heading-gap consistency and
        # bullet left edges from the rendered PDF's bbox output. The delivery
        # gate (verify_layout.py) additionally enforces vertical page fill.
        try:
            from cv_checks import extract_pdf_text as _extract_bbox
        except ImportError:
            from scripts.cv_checks import extract_pdf_text as _extract_bbox
        try:
            bbox_text = _extract_bbox(pdf_path, bbox=True)
        except Exception:
            bbox_text = ""
        if not bbox_text:
            report["layout_problems"] = [{"code": "layout_check_unavailable",
                                          "detail": "pdftotext bbox produced no usable output"}]
            raise CheckFailure(report)
        try:
            from cv_layout import (parse_pages, check_layout, LAYOUT_TOLERANCE_PT,
                                   section_headings, right_aligned_dates)
        except ImportError:
            from scripts.cv_layout import (parse_pages, check_layout, LAYOUT_TOLERANCE_PT,
                                           section_headings, right_aligned_dates)
        pages = parse_pages(bbox_text)
        layout_problems = check_layout(
            pages,
            headings=section_headings(expected_text),
            right_aligned=right_aligned_dates(pages, section_headings(expected_text)),
            tolerance=LAYOUT_TOLERANCE_PT,
        )
        if layout_problems:
            report["layout_problems"] = layout_problems
            raise CheckFailure(report)
        descriptor, staging = tempfile.mkstemp(prefix=".cv-witness-", suffix=".pdf", dir=output.parent)
        try:
            with os.fdopen(descriptor, "wb") as destination, pdf_path.open("rb") as candidate:
                shutil.copyfileobj(candidate, destination)
                destination.flush()
                os.fsync(destination.fileno())
            if replace:
                os.replace(staging, output)
            else:
                # Publish without clobbering a file created since the initial check.
                os.link(staging, output)
        finally:
            if os.path.exists(staging):
                os.unlink(staging)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input")
    parser.add_argument("output")
    parser.add_argument("paper", nargs="?", choices=("a4", "letter"), default="a4")
    parser.add_argument("--max-pages", type=int, default=1)
    parser.add_argument("--expected-text", action="append", default=[])
    parser.add_argument("--ordered-text", action="append", default=[], help="Extracted text landmarks that must appear in the supplied order")
    parser.add_argument("--strict-ordered-text", action="store_true", help="Require each landmark to be a standalone extracted line")
    parser.add_argument("--posting", help="Selected local posting; runs overlap checks automatically")
    parser.add_argument("--overlap-policy", choices=("strict", "review"), default="strict")
    parser.add_argument("--browser")
    parser.add_argument("--replace", action="store_true")
    parser.add_argument("--no-sandbox", action="store_true", help="Only for an already isolated CI/container")
    args = parser.parse_args(argv)
    try:
        source = checked_source(args.input, args.paper)
        report = render_html(source, args.output, args.paper, args.max_pages, args.expected_text,
                             args.posting, args.overlap_policy, args.browser,
                             args.replace, args.no_sandbox, args.ordered_text,
                             args.strict_ordered_text)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    except CheckFailure as error:
        print(json.dumps(error.report, ensure_ascii=False, indent=2))
        return 1
    except (CheckError, OSError) as error:
        print("render-cv: " + (str(error) if isinstance(error, CheckError) else "Local output operation failed."), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
