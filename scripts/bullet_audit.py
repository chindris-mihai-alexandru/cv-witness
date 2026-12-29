#!/usr/bin/env python3
"""Bullet audit: check CV bullets for the Action + Metric + Tool pattern.

Recruiters and AI screeners look for evidence, not duties: what you did (action),
at what scale (metric), with what (tool). A bullet that lacks any of the three is
a duty statement, not evidence. This script flags those bullets so they can be
rewritten before submission.

The check is lexical. It reports candidates for review; it does not judge meaning.

Usage:
    python3 scripts/bullet_audit.py CV.pdf
    python3 scripts/bullet_audit.py CV.pdf --json
    python3 scripts/bullet_audit.py CV.pdf --min-words 8

Exit codes:
    0 - every bullet has all three elements (or no bullets found)
    1 - at least one bullet is missing an element
    2 - input or tool error
"""

from __future__ import annotations

import argparse
import json
import re
import sys

try:
    from cv_checks import CheckError, read_text as _shared_read_text
except ImportError:  # package import (tests import scripts.*)
    from scripts.cv_checks import CheckError, read_text as _shared_read_text


class BulletAuditError(Exception):
    """Raised for input or tool failures."""


# Action verbs that signal owned work rather than exposure.
ACTION_VERBS = {
    "accelerated", "achieved", "added", "aligned", "applied", "automated", "built", "created",
    "cut", "delivered", "deployed", "designed", "developed", "directed", "drove", "eliminated",
    "enabled", "engineered", "established", "evaluated", "executed", "expanded", "generated", "grew",
    "headed", "implemented", "improved", "increased", "integrated", "introduced", "kept",
    "launched", "led", "learned", "maintained", "managed", "migrated", "modernized",
    "negotiated", "optimised", "optimized", "owned", "pioneered", "produced", "programmed",
    "prototyped", "raised", "reduced", "refactored", "released", "replaced", "resolved",
    "revamped", "scaled", "shipped", "simplified", "solved", "streamlined", "supported",
    "trained", "validated", "verified", "wrote", "acted", "covered", "coordinated", "tracked",
    "monitored", "mentored", "documented", "tested", "audited", "hardened", "instrumented",
    "measured", "published", "configured", "completed", "extended",
}

DUTY_VERBS = {
    "assisted", "collaborated", "contributed", "helped", "participated",
    "responsible", "worked", "supported", "provided", "used", "utilised",
    "utilized", "involved", "handled", "dealt", "performed", "served", "spent",
    "familiar", "exposure", "various", "several", "multiple", "duties", "included",
    "including", "daily", "regular", "routine",
}

METRIC_RE = re.compile(
    r"(\d[\d,.]*\s*%|\d[\d,.]*\s*(?:x|k|m|thousand|million|billion)"
    r"|\b\d[\d,]*\b|\b(?:above|below|over|under|up\s+to|at\s+least|more\s+than|"
    r"less\s+than|no\s+more\s+than)\s+\d|\d\+)"
)

TOOL_RE = re.compile(
    r"\b(?:Python|JavaScript|TypeScript|Java|C\+\+|C#|Go|Golang|Rust|Ruby|PHP|"
    r"Kotlin|Swift|R|SQL|NoSQL|PostgreSQL|MySQL|MongoDB|Redis|Elasticsearch|"
    r"AWS|Azure|GCP|Docker|Kubernetes|Terraform|Ansible|Jenkins|GitLab|GitHub|"
    r"CI/CD|Kafka|RabbitMQ|GraphQL|REST|gRPC|React|Vue|Angular|Next\.js|"
    r"Node\.js|FastAPI|Django|Flask|Spring|"
    r"\.NET|Linux|Bash|PowerShell|"
    r"Prometheus|Grafana|Datadog|Splunk|AppDynamics|Sentry|New\s+Relic|"
    r"Terraform|Helm|OCM|Open\s+Cloud\s+Mesh|Azure\s+DevOps|Postman|Newman|"
    r"Jira|Confluence|Figma|SAP|Pentaho|IPFS|Stripe|AdalFlow|Pydantic|"
    r"Hugging\s+Face|Gradio|ChromaDB|LightGBM|Diffusers|scikit-learn|Scikit-learn|"
    r"OpenRouter|Streamlit)\b",
    re.I,
)


def read_text(path: str) -> str:
    # Shared bounded extraction: a failing pdftotext is an error (exit 2),
    # never a silent empty text that would false-pass the audit.
    try:
        text = _shared_read_text(path)
    except CheckError as e:
        raise BulletAuditError(str(e)) from e
    if str(path).lower().endswith(".pdf") and not text.strip():
        # A blank or image-only PDF extracts to nothing; auditing that as
        # "no bullets found" would false-pass an unreadable CV.
        raise BulletAuditError("PDF extracted to no text (blank or image-only input?)")
    return text


# Block kinds whose bullets must follow the three-bullet contract.
CONTRACT_BLOCK_KINDS = ("role-sub", "project")


def _bullet_lists_for_kind(source_html: str, kind: str) -> list[str]:
    """Find contract bullet lists in either supported template shape."""
    escaped = re.escape(kind)
    lists = [match.group(1) for match in re.finditer(
        rf'<ul class="{escaped}"[^>]*>(.*?)</ul>', source_html, re.DOTALL)]
    # The approved house template wraps a plain <ul> in <div class="kind">.
    # Find the first following <ul>...</ul> rather than relying on the first
    # </div>, because project blocks contain nested divs.
    for opening in re.finditer(rf'<div class="{escaped}"[^>]*>', source_html):
        tail = source_html[opening.end():]
        bullet_list = re.search(r"<ul[^>]*>(.*?)</ul>", tail, re.DOTALL)
        if bullet_list:
            lists.append(bullet_list.group(1))
    return lists


def count_block_bullets(source_html: str, kind: str) -> list[dict]:
    """Count <li> bullets inside every contract block of an HTML CV source.

    The rendered PDF text layer cannot reliably group bullets under their role
    or project heading, so the HTML template (the authoring input) is the
    deterministic ground truth for the bullet-count contract.
    """
    blocks = []
    for i, content in enumerate(_bullet_lists_for_kind(source_html, kind), start=1):
        blocks.append({"kind": kind, "index": i,
                       "bullets": len(re.findall(r"<li>", content))})
    return blocks


def check_exact_word_counts(source_html: str, words: int) -> list[dict]:
    """Return role/project bullets whose word count differs from `words`."""
    violations = []
    for kind in CONTRACT_BLOCK_KINDS:
        for content in _bullet_lists_for_kind(source_html, kind):
            for index, li in enumerate(re.findall(r"<li>(.*?)</li>", content, re.S), start=1):
                text = re.sub(r"<[^>]+>", " ", li)
                count = len(" ".join(text.split()).split())
                if count != words:
                    violations.append({"kind": kind, "bullet": index,
                                       "words": count, "expected": words})
    return violations


def check_three_bullet_contract(source_html: str, min_bullets: int = 3,
                                max_bullets: int | None = None) -> list[dict]:
    """Return contract violations (blocks not within [min_bullets, max]).

    The house rule (verified with the user's own Wonsulting practice and the
    REA of their approved CVs) is exactly three evidence bullets per role and
    per project. min_bullets floors the count; max_bullets (default = min)
    caps it. Reads only the template's own <ul class="role-sub"> and
    <ul class="project"> blocks.
    """
    if max_bullets is None:
        max_bullets = min_bullets
    violations = []
    for kind in CONTRACT_BLOCK_KINDS:
        for block in count_block_bullets(source_html, kind):
            n = block["bullets"]
            if n < min_bullets or n > max_bullets:
                violations.append({**block, "min": min_bullets, "max": max_bullets})
    return violations


def find_bullets(cv: str) -> list[str]:
    """Extract bullet lines from a CV text layer.

    Consecutive indented lines are separate bullets, so split the buffer on
    sentence boundaries before appending.
    """
    raw_lines = cv.split("\n")
    bullets: list[str] = []
    buffer = ""
    in_scope = False

    def flush():
        nonlocal buffer
        if buffer and in_scope:
            cleaned = re.sub(r"^[ \t•·▪‣·*-]+\s*", "", buffer)
            # Split the buffer into individual bullets on sentence boundaries
            # (period/exclamation/question followed by whitespace + capital letter).
            for piece in re.split(r"(?<=[.!?])\s+(?=[A-Z(])", cleaned):
                words = piece.split()
                if len(words) >= 4:
                    bullets.append(words[0].strip() + " " + " ".join(words[1:]))
        buffer = ""

    for line in raw_lines:
        indented = line.startswith((" ", "\t", "  "))
        stripped = line.strip()

        # Only audit bullets in the experience / projects sections. The header
        # (name + contact) and the certifications list are indented too, but
        # they are not evidence bullets. Flush the pending bullet BEFORE the
        # heading changes scope, or the last out-of-scope bullet would leak in.
        is_heading = bool(re.fullmatch(r"[A-Z][A-Z\s/&()-]{3,}", stripped))
        if is_heading:
            flush()
            in_scope = bool(re.search(r"EXPERIENCE|PROJECT", stripped, re.I))

        if not stripped:
            flush()
            continue

        if indented:
            buffer = f"{buffer} {stripped}".strip()
        else:
            # Headings, dates, employer names, summary and skills lines sit at
            # the left margin and are not bullets.
            flush()

    flush()
    return bullets


def bullets_from_source_html(source_html: str) -> list[str]:
    """Return exact <li> bullets from contract blocks in authoring HTML.

    PDF text extraction can merge consecutive indented bullets into one string.
    When the HTML source is supplied it is the deterministic ground truth for
    both bullet count and wording, so use it for the lexical audit too.
    """
    import html as html_module
    bullets = []
    for kind in CONTRACT_BLOCK_KINDS:
        for content in _bullet_lists_for_kind(source_html, kind):
            for li in re.findall(r"<li>(.*?)</li>", content, re.DOTALL):
                text = html_module.unescape(re.sub(r"<[^>]+>", " ", li))
                text = " ".join(text.split())
                if text:
                    bullets.append(text)
    return bullets


WORD_NUMBERS = {"one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"}


def has_metric(bullet: str) -> bool:
    """True for a digit/percentage or a spelled-out count."""
    if METRIC_RE.search(bullet):
        return True
    return bool(set(re.findall(r"[a-z]+", bullet.lower())) & WORD_NUMBERS)


def audit_bullet(bullet: str) -> dict:
    """Return the elements present and missing in one bullet."""
    first = re.split(r"[\s,;:()]+", bullet.strip().lower(), maxsplit=1)
    first_word = first[0].strip(".,;:") if first else ""

    has_action = first_word in ACTION_VERBS
    metric = has_metric(bullet)
    has_tool = bool(TOOL_RE.search(bullet))
    has_duty_verb = any(re.search(rf"\b{re.escape(v)}\b", bullet, re.I) for v in DUTY_VERBS)

    missing = []
    if not has_action:
        missing.append("action")
    if not metric:
        missing.append("metric")
    if not has_tool:
        missing.append("tool")

    return {
        "bullet": bullet,
        "first_word": first_word,
        "action": has_action,
        "metric": metric,
        "tool": has_tool,
        "duty_language": has_duty_verb,
        "missing": missing,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Audit CV bullets for Action + Metric + Tool")
    ap.add_argument("cv", help="CV file (PDF or text)")
    ap.add_argument("--json", action="store_true", help="Emit JSON")
    ap.add_argument("--min-words", type=int, default=8,
                    help="Only audit bullets with at least this many words (default 8)")
    ap.add_argument("--source-html", metavar="FILE",
                    help="HTML source of the CV; enforces the exactly-N-bullets contract per role and per project (default min=max=3)")
    ap.add_argument("--bullets", type=int, default=3,
                    help="Bullets required per role/project block (default 3)")
    ap.add_argument("--max-bullets", type=int, default=None,
                    help="Upper bound per block (default: same as --bullets)")
    ap.add_argument("--exact-words", type=int, default=None,
                    help="Require every role/project bullet from --source-html to have this word count")
    args = ap.parse_args()

    src = ""
    violations: list[dict] = []
    if args.source_html:
        try:
            src = read_text(args.source_html)
        except BulletAuditError as e:
            print(f"bullet-audit: {e}", file=sys.stderr)
            return 2
        violations = check_three_bullet_contract(src, args.bullets, args.max_bullets)
        word_count_violations = (check_exact_word_counts(src, args.exact_words)
                                 if args.exact_words is not None else [])
        violations += word_count_violations
        if not args.json:
            print(f"=== BULLET CONTRACT: {len(violations)} block(s) outside "
                  f"{args.bullets}" + ("" if args.max_bullets is None
                                       else f"-{args.max_bullets}") + " bullets ===")
            for v in violations:
                if "bullets" in v:
                    print(f"  {v['kind']} block #{v['index']}: {v['bullets']} bullets")
                else:
                    print(f"  {v['kind']} bullet #{v['bullet']}: {v['words']} words, expected {v['expected']}")

    try:
        cv = read_text(args.cv)
    except BulletAuditError as e:
        print(f"bullet-audit: {e}", file=sys.stderr)
        return 2

    raw_bullets = (bullets_from_source_html(src) if args.source_html
                   else find_bullets(cv))
    bullets = [b for b in raw_bullets if len(b.split()) >= args.min_words]
    audited = [audit_bullet(b) for b in bullets]
    flagged = [a for a in audited if a["missing"]]

    if args.json:
        # One document, whatever combination of checks ran: contract +
        # bullet audit, each key absent when that check could not apply.
        report: dict = {}
        if args.source_html:
            report["contract"] = {"kind": "exact_per_block",
                                  "min": args.bullets,
                                  "max": args.max_bullets or args.bullets,
                                  "violations": [v for v in violations if "bullets" in v]}
            if args.exact_words is not None:
                report["word_count"] = {"kind": "exact_words", "words": args.exact_words,
                                        "violations": word_count_violations}
        if bullets:
            report["summary"] = {"total": len(audited), "flagged": len(flagged)}
            report["bullets"] = audited
        else:
            report["summary"] = {"total": 0, "flagged": 0}
            report["bullets"] = []
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        if not bullets:
            print("No bullets found at the requested length.")
        else:
            print(f"=== BULLET AUDIT: {len(flagged)} of {len(audited)} bullets flagged ===")
            for a in flagged:
                print(f"\n  missing: {', '.join(a['missing'])}")
                print(f"    starts with: '{a['first_word']}'")
                print(f"    {a['bullet'][:160]}")

    return 1 if (flagged or violations) else 0


if __name__ == "__main__":
    sys.exit(main())
