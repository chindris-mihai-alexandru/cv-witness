"""Posting liveness gate: check a job posting URL before tailoring a CV.

Ported in spirit from career-ops (career-ops-hq/career-ops), whose liveness
gate stops a full evaluation on a dead link: a 404, expired or closed posting
must never consume a tailored CV, report and delivery checks.

Classification:
- live: HTTP 200, the expected role title appears on the page, the final URL
  still points at the posting, no closure phrase, and no application deadline
  that has already passed
- expired: HTTP 200 with an explicit application deadline before today (the form
  may still accept input; the candidate decides, but this is never "live")
- dead: HTTP 404/410, a closure phrase on a non-200 page, or the site
  redirected away from the posting path (typical for closed Greenhouse jobs)
- suspicious: everything else; the candidate decides, the script never guesses

Some ATS platforms (notably Phenom career sites) ship both an active job view
and a hidden "has been filled" template in the same HTML. Closure phrases are
read from visible text only; when the page embeds an `atsStatus`, that field
decides (Open / On hold / Closed) and a past `postEndDate` is treated as expired.

Usage:
    python3 scripts/check_posting_liveness.py <url> \
        [--expect "Role Title"] [--timeout 20] [--json]

Exit 0 for live, 1 for dead/suspicious, 2 for tool errors. JavaScript-rendered
boards can hide closure notices from this check: a suspicious verdict on a
board you know renders client-side means verify in a browser before tailoring.
"""

import argparse
import datetime as _dt
import json
from html.parser import HTMLParser
import html as _html
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

if __package__:
    from .html_hidden import hidden_in_attrs
else:
    from html_hidden import hidden_in_attrs

CLOSURE_PHRASES = (
    "no longer accepting applications",
    "this job is no longer available",
    "this position has been filled",
    "position is no longer open",
    "the job you are looking for is no longer open",
    "job posting has expired",
    "this job is closed",
    "we are no longer hiring",
    "requisition has been closed",
    "posting is closed",
    "not accepting applications",
    "no longer open",
    "applications are closed",
    "the vacancy is no longer published",
    "ogłoszenie wygasło",
    "deze vacature is niet meer gepubliceerd",
    "oferta cerrada",
)
TRANSIENT_STATUSES = {429, 500, 502, 504}

# A job noun within 60 chars of "has been filled" is closure; "form has been
# filled out" is a candidate completing an application, not a closed req.
FILLED_RE = re.compile(
    r"\b(job|position|role|vacancy|requisition|opportunity)\b[^.!?\n]{0,60}"
    r"\bhas been filled\b(?!\s+out)", re.I)

VOID_TAGS = frozenset(("area", "base", "br", "col", "embed", "hr", "img",
                       "input", "link", "meta", "param", "source", "track", "wbr"))


class _VisibleText(HTMLParser):
    """Collect text outside comments, scripts, styles and hidden subtrees."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.chunks = []

    def handle_starttag(self, tag, attrs):
        if tag in VOID_TAGS:
            return
        hidden = hidden_in_attrs(attrs) or tag in ("script", "style")
        self.stack.append((tag, hidden))

    def handle_startendtag(self, tag, attrs):
        pass

    def handle_endtag(self, tag):
        if tag in VOID_TAGS:
            return
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                return
        self.stack.clear()

    def handle_data(self, data):
        if not any(hidden for _, hidden in self.stack):
            self.chunks.append(data)


def visible_text(body):
    """Text a reader sees. Hidden 'expired job' templates must not count as closure."""
    parser = _VisibleText()
    try:
        parser.feed(body)
        parser.close()
    except Exception:
        return body
    return " ".join(parser.chunks)


def embedded_job_state(body, req_id=None):
    """Read an ATS state embedded in a JS-rendered job page, when present.

    Phenom-style boards ship both an active view and a hidden 'has been filled'
    template, so raw closure phrases are unreliable. Their embedded job object
    carries the authoritative `atsStatus` and `postEndDate`. Returns a dict or
    None when the page has no such object.
    """
    statuses = list(re.finditer(r'"atsStatus":"([^"]+)"', body))
    if not statuses:
        return None
    if req_id:
        anchor = body.find('"reqId":"%s"' % req_id)
        if anchor < 0:
            anchor = body.find('"jobId":"%s"' % req_id)
        if anchor >= 0:
            status = min(statuses, key=lambda match: abs(match.start() - anchor))
        else:
            status = statuses[0]
    else:
        status = statuses[0]
    window = body[max(0, status.start() - 4000):status.end() + 4000]
    end = re.search(r'"postEndDate":"([^"]*)"', window)
    return {"ats_status": status.group(1).strip(),
            "post_end_date": end.group(1).strip() if end else ""}


def req_id_from_url(url):
    match = re.search(r"/(?:job|jobs)/(\d+)", url)
    return match.group(1) if match else None


def iso_deadline(value, today):
    """Parse an ISO date/time deadline; return (date, detail) or (None, None)."""
    if not value:
        return None, None
    try:
        deadline = _dt.date.fromisoformat(value[:10])
    except ValueError:
        return None, None
    return deadline, "deadline %s (%s)" % (deadline.isoformat(),
                                           "PASSED" if deadline < today else "open")


def closure_detail(text):
    """Return a closure detail, or None. Question forms are not closure."""
    lowered = normalize(text)
    for phrase in CLOSURE_PHRASES:
        for match in re.finditer(re.escape(phrase), lowered):
            tail = lowered[match.end():match.end() + 12]
            if tail.lstrip().startswith("?"):
                continue
            return "closure phrase: %s" % phrase
    if FILLED_RE.search(text):
        return "closure phrase: job/position has been filled"
    return None


def find_deadline(text, today=None):
    """Extract an explicit application deadline date, if the page states one.

    Only deadline/apply-by phrasing counts. A yearless date resolves to the
    current year unless that would be more than 60 days in the past, in which
    case next year is used (a January deadline seen in November is next year).
    Returns (date, raw_match) or (None, None).
    """
    today = today or _dt.date.today()
    pattern = re.compile(
        r"(?:deadline(?:\s+for\s+(?:applying|applications))?|apply\s+by|"
        r"applications?\s+close)\s*(?:is|:|by)?\s*"
        r"([A-Z][a-z]+|\d{1,2})\.?\s+(\d{1,2})(?:st|nd|rd|th)?"
        r"(?:,?\s+(\d{4}))?", re.I)
    months = {name.lower(): index for index, name in enumerate(
        ("January", "February", "March", "April", "May", "June", "July",
         "August", "September", "October", "November", "December"), 1)}
    for match in pattern.finditer(text):
        month = months.get(match.group(1).lower())
        if not month:
            continue
        day, year = int(match.group(2)), match.group(3)
        if not 1 <= day <= 31:
            continue
        for candidate_year in ([int(year)] if year else
                               [today.year, today.year + 1]):
            try:
                deadline = _dt.date(candidate_year, month, day)
            except ValueError:
                continue
            if year or deadline >= today - _dt.timedelta(days=60):
                return deadline, match.group(0)
    return None, None


def normalize(text):
    return " ".join(text.split()).lower()


OPEN_STATES = frozenset(("open", "published", "active"))
CLOSED_STATES = frozenset(("closed", "filled", "cancelled", "canceled",
                           "withdrawn", "expired"))


def classify(status, body, final_url, requested_url, expected, today=None,
             deadline_text=None, closure_text=None, job_state=None):
    today = today or _dt.date.today()
    state = job_state or {}
    ats = normalize(state.get("ats_status", ""))
    detailed = closure_detail(closure_text if closure_text is not None else body)
    if detailed:
        if ats in OPEN_STATES:
            return "suspicious", "closure text conflicts with ATS status %s" % ats
        return ("dead" if status != 200 else "suspicious"), detailed
    if ats in CLOSED_STATES:
        return "dead", "ATS status: %s" % state.get("ats_status", "")
    if status in TRANSIENT_STATUSES:
        return "suspicious", "transient HTTP %d; retry later, never expired" % status
    if status in (404, 410):
        return "dead", "HTTP %d" % status

    normalized_body = normalize(_html.unescape(body))
    if expected and normalize(expected) not in normalized_body:
        return ("suspicious", "expected role title '%s' not found on the page"
                % expected)

    requested_path = re.sub(r"^https?://[^/]+", "", requested_url).split("?")[0]
    final_path = re.sub(r"^https?://[^/]+", "", final_url).split("?")[0]
    if requested_path != "/" and final_path != requested_path:
        return ("suspicious", "redirected from %s to %s"
                % (requested_path, final_path))

    if ats and ats not in OPEN_STATES:
        return "suspicious", "ATS status: %s; confirm with the employer" % state.get("ats_status", "")

    if status == 200:
        deadline, _ = find_deadline(deadline_text or body, today=today)
        detail = None
        if deadline:
            detail = "HTTP 200, expected content present, deadline %s (%s)" % (
                deadline.isoformat(), "PASSED" if deadline < today else "open")
        elif state.get("post_end_date"):
            deadline, iso_detail = iso_deadline(state["post_end_date"], today)
            if deadline:
                detail = "HTTP 200, expected content present, %s" % iso_detail
        if deadline:
            if deadline < today:
                return "expired", detail
            return "live", detail
        return "live", "HTTP 200, expected content present"
    return "suspicious", "HTTP %d" % status


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", help="Job posting URL to check")
    parser.add_argument("--expect", default="",
                        help="Role title the live page should contain")
    parser.add_argument("--timeout", type=int, default=20,
                        help="Seconds before the check gives up (default 20)")
    parser.add_argument("--deadline", default="",
                        help="Deadline text read from a browser-rendered page, "
                             "e.g. 'November 20th'; JS-rendered boards can hide "
                             "it from the raw HTML fetch")
    parser.add_argument("--json", action="store_true",
                        help="Print a structured verdict instead of one text line")
    args = parser.parse_args(argv)

    parsed = urllib.parse.urlsplit(args.url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        print("check-posting-liveness: expected an http(s) URL, got %r" % args.url,
              file=sys.stderr)
        return 2

    verdict = detail = None
    state = None
    try:
        request = urllib.request.Request(
            args.url,
            headers={"User-Agent": "cv-witness liveness check",
                     "Accept": "text/html"})
        with urllib.request.urlopen(request, timeout=args.timeout) as response:
            status = response.status
            final_url = response.geturl()
            body = response.read(1024 * 1024).decode("utf-8", errors="replace")
    except urllib.error.HTTPError as error:
        status = error.code
        final_url = getattr(error, "url", None) or args.url
        body = error.read(1024 * 1024).decode("utf-8", errors="replace")
    except ValueError as error:
        print("check-posting-liveness: invalid URL (%s)" % error, file=sys.stderr)
        return 2
    except (OSError, urllib.error.URLError) as error:
        verdict, detail, state = "suspicious", "could not reach the posting (%s)" % error, None
        body = ""
    else:
        body = body

    if verdict is None:
        deadline_text = ("deadline for applying is " + args.deadline) if args.deadline else None
        state = embedded_job_state(body, req_id_from_url(final_url))
        verdict, detail = classify(status, body, final_url, args.url, args.expect,
                                   deadline_text=deadline_text,
                                   closure_text=visible_text(body), job_state=state)

    if args.json:
        print(json.dumps({"verdict": verdict, "detail": detail,
                          "ats_status": (state or {}).get("ats_status"),
                          "post_end_date": (state or {}).get("post_end_date") or None}))
    else:
        print("%s: %s" % (verdict, detail))
    return 0 if verdict == "live" else 1


if __name__ == "__main__":
    raise SystemExit(main())
