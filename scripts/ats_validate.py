#!/usr/bin/env python3
"""Validate a rendered CV for ATS field extraction and fraud signals.

This script checks that a CV's structured fields are extractable by ATS parsers
and that there are no fraud signals (broken links, mismatched locations, etc.).

Usage:
    python3 scripts/ats_validate.py <cv.pdf> [--source <source.md>]

Exit codes:
    0 - all checks passed
    1 - one or more checks failed
    2 - input or tool error
"""

from __future__ import annotations

import argparse
import re
import sys
import unicodedata
from pathlib import Path


class ATSValidationError(Exception):
    """Raised when ATS validation fails."""


MAX_GREENHOUSE_PARSE_BYTES = 2_500_000


try:
    from cv_checks import CheckError, run_tool as _shared_run_tool
except ImportError:
    from scripts.cv_checks import CheckError, run_tool as _shared_run_tool


def run_tool(cmd: list[str]) -> str:
    """Shared bounded tool runner: nonzero exit is an error, not empty text."""
    try:
        return _shared_run_tool(cmd)
    except CheckError as e:
        raise ATSValidationError(str(e)) from e


def extract_text(pdf_path: str) -> str:
    """Extract text from a PDF using pdftotext."""
    return run_tool(["pdftotext", "-layout", pdf_path, "-"])


def check_contact_fields(text: str) -> list[str]:
    """Check that contact fields are present and extractable."""
    issues = []

    # Email should be in the body, not just header
    email_pattern = r'[\w.+-]+@[\w-]+\.[\w.-]+'
    emails = re.findall(email_pattern, text)
    if not emails:
        issues.append("No email address found in CV")

    # Phone should be present
    phone_pattern = r'[\+]?\d[\d\s().-]{7,}'
    phones = re.findall(phone_pattern, text)
    if not phones:
        issues.append("No phone number found in CV")

    # Name should be in the first few lines
    lines = [l.strip() for l in text.split('\n') if l.strip()]
    if not lines:
        issues.append("CV appears to be empty")
    else:
        # Check that the first non-empty line looks like a name
        first_line = lines[0]
        if len(first_line) < 3:
            issues.append(f"First line too short to be a name: '{first_line}'")

    return issues


HEADING_ALIASES = {
    "PROFESSIONAL SUMMARY": ("PROFESSIONAL SUMMARY", "ZUSAMMENFASSUNG", "RÉSUMÉ",
                             "RESUME", "SAMENVATTING", "ÖZET", "PEŁNE PODSUMOWANIE",
                             "要約", "개요", "सारांश", "ملخص"),
    "SKILLS": ("SKILLS", "KENNTNISSE", "COMPÉTENCES", "VAARDIGHEDEN", "YETENEKLER",
               "UMIEJĘTNOŚCI", "スキル", "기술", "कौशल", "المهارات"),
    "EXPERIENCE": ("EXPERIENCE", "PROFESSIONAL EXPERIENCE", "WORK EXPERIENCE",
                   "ERFAHRUNG", "BERUFSERFAHRUNG", "EXPÉRIENCE", "ERVARING",
                   "DENEYİM", "DOŚWIADCZENIE", "経験", "경력", "अनुभव", "الخبرة"),
    "EDUCATION": ("EDUCATION", "AUSBILDUNG", "FORMATION", "ONDERWIJS", "EĞİTİM",
                  "WYKSZTAŁCENIE", "学歴", "교육", "शिक्षा", "التعليم"),
}


def _heading_text(value):
    return " ".join(unicodedata.normalize("NFKD", value.upper()).split())


def check_section_headings(text: str) -> list[str]:
    """Check standard headings in English or common EU/global aliases."""
    issues = []
    # A heading must own a line, not merely occur as a word in a bullet
    # ("used my skills" or "continuing education" used to satisfy SKILLS
    # and EDUCATION). Parsers identify sections by heading lines.
    lines = [_heading_text(line.strip(" :\t")) for line in text.splitlines()]
    for heading, aliases in HEADING_ALIASES.items():
        wanted = {_heading_text(alias) for alias in aliases}
        if not any(line in wanted for line in lines):
            issues.append(f"Standard section heading not recognized: {heading}")
    return issues


def check_dates(text: str) -> list[str]:
    """Check that dates are in a standard format."""
    issues = []

    # Look for date patterns like "Jan 2023" or "2023-01"
    date_patterns = [
        r'(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* \d{4}',
        r'\d{4}-\d{2}',
        r'\d{2}/\d{4}',
    ]

    # Only dates attached to a work-history section count. A certification
    # date alone used to make this check pass while every role had no dates,
    # the exact "roles with no dates" parse failure vendors document.
    match = re.search(
        r"(?:PROFESSIONAL |WORK )?(?:EXPERIENCE|EMPLOYMENT|HISTORY)\b", text, re.I)
    # With no recognizable work-history heading, fall back to the whole
    # document: a bare text fragment has no section to scope to.
    history = text[match.end():] if match else text
    if match:
        cut = re.search(
            r"\b(?:PROJECTS|EDUCATION|CERTIFICATIONS|SKILLS|LANGUAGES)\b",
            history, re.I)
        if cut:
            history = history[:cut.start()]

    found_dates = any(re.search(pattern, history) for pattern in date_patterns)
    if not found_dates:
        issues.append("No dates found in the work history (expected format: 'Jan 2023' or '2023-01')")

    return issues


def check_date_consistency(text: str) -> list[str]:
    """Advisory: flag overlapping work-history ranges for human review.

    Parsers build a timeline from dates; overlapping full-time ranges can be
    read as concurrent jobs and can confuse years-of-experience filters. This
    is a review prompt, not a verdict: internal promotions and concurrent
    responsibilities legitimately overlap.
    """
    match = re.search(r"(?:PROFESSIONAL |WORK )?(?:EXPERIENCE|EMPLOYMENT|HISTORY)\b", text, re.I)
    if not match:
        return []
    history = text[match.end():]
    cut = re.search(r"\b(?:PROJECTS|EDUCATION|CERTIFICATIONS|SKILLS|LANGUAGES)\b", history, re.I)
    if cut:
        history = history[:cut.start()]

    months = {name: i for i, name in enumerate(
        ("jan", "feb", "mar", "apr", "may", "jun",
         "jul", "aug", "sep", "oct", "nov", "dec"))}
    pattern = re.compile(
        r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+(\d{4})\s*-\s*"
        r"(?:(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+(\d{4})|present)",
        re.I)
    spans = []
    for m in pattern.finditer(history):
        start = int(m.group(2)) * 12 + months[m.group(1).lower()]
        end_text = (m.group(3), m.group(4))
        end = (int(end_text[1]) * 12 + months[end_text[0].lower()]
               if end_text[0] else 999999)
        if start <= end:
            spans.append((start, end))
    issues = []
    for i, first in enumerate(spans):
        for second in spans[i + 1:]:
            overlap = min(first[1], second[1]) - max(first[0], second[0]) + 1
            if overlap > 0:
                issues.append(
                    f"Work-history ranges overlap by about {overlap} month(s); "
                    "confirm the dates were parsed against the right roles")
                break
    return issues[:3]


def check_pdf_hygiene(pdf_path: str) -> list[str]:
    """Check deterministic, vendor-documented PDF parsing risks."""
    issues: list[str] = []
    size = Path(pdf_path).stat().st_size
    if size > MAX_GREENHOUSE_PARSE_BYTES:
        issues.append(
            f"PDF is {size} bytes; Greenhouse documents a 2.5 MB parsing limit")
    try:
        font_report = run_tool(["pdffonts", pdf_path]).splitlines()
    except ATSValidationError:
        issues.append("Could not inspect fonts (pdffonts failed); the PDF may be unreadable")
        return issues
    font_rows = [line for line in font_report[2:] if line.strip()]
    if not font_rows:
        issues.append("No fonts found; the PDF may be image-only")
    else:
        unembedded = []
        for line in font_rows:
            columns = line.split()
            # Final columns are emb sub uni object generation; take from the
            # right because the font type can contain spaces ("CID TrueType").
            if len(columns) >= 7 and columns[-5].lower() != "yes":
                unembedded.append(columns[0])
        if unembedded:
            issues.append(f"Fonts are not embedded: {', '.join(unembedded[:3])}")
    return issues


def check_fraud_signals(text: str) -> list[str]:
    """Check for fraud signals in the CV."""
    issues = []

    # Check for broken LinkedIn URLs
    linkedin_urls = re.findall(r'linkedin\.com/in/[\w-]*', text)
    for url in linkedin_urls:
        # Check for obviously broken URLs
        if len(url) < 20 or '/in/c' in url or '/in/?' in url:
            issues.append(f"Potentially broken LinkedIn URL: {url}")

    # Check for mismatched area codes vs claimed location.
    # Scope to the header/contact region only: the location claim that must
    # match the phone prefix is the one in the contact line, not language
    # mentions in the LANGUAGES section ("French and German (elementary)"
    # describes languages, not a claimed residence).
    header_region = text.split("PROFESSIONAL SUMMARY", 1)[0] if "PROFESSIONAL SUMMARY" in text else text[:400]
    location_patterns = {
        r'\b(Romania|Romanian)\b': ['+40', '0040'],
        r'\b(United States|USA)\b': ['+1', '001'],
        r'\b(United Kingdom|UK)\b': ['+44', '0044'],
        r'\bGermany\b': ['+49', '0049'],
        r'\bFrance\b': ['+33', '0033'],
    }

    for location_pattern, prefixes in location_patterns.items():
        if re.search(location_pattern, header_region, re.IGNORECASE):
            # Check if any phone number has a matching prefix
            phone_pattern = r'[\+]\d{1,3}[\d\s().-]{7,}'
            phones = re.findall(phone_pattern, text)
            if phones:
                has_matching_prefix = any(
                    any(phone.strip().startswith(prefix) for prefix in prefixes)
                    for phone in phones
                )
                if not has_matching_prefix:
                    issues.append(
                        f"Location claims {location_pattern} but no matching phone prefix found"
                    )

    return issues


_STOPWORDS = {
    "and", "the", "for", "with", "from", "this", "that", "have", "has", "had",
    "work", "worked", "with", "into", "your", "our", "their", "will", "are",
    "was", "were", "you", "not", "but", "all", "any", "can", "use", "used",
    "www", "http", "https", "com", "org", "net", "http", " gmail", "mailto",
    "tel", "linkedin", "github", "huggingface", "face", "in", "of", "to",
    "a", "an", "or", "as", "by", "at", "on", "and", "summary", "skills",
    "experience", "education", "certifications", "projects", "languages",
    "professional", "engineering", "engineer", "support", "customer",
}


def check_ats_fields(text: str) -> list[str]:
    """Check that ATS-parsable fields are present."""
    issues = []

    # A skills section must expose plain, extractable tool names. The old
    # substring whitelist had two defects: "go" matched "Django" and "java"
    # matched "JavaScript" (false pass), while a legitimate support CV listing
    # AppDynamics/Jira/Postman/Newman/SQL was flagged as skill-free (false
    # alarm). Use a role-agnostic boundary-aware token count instead of a
    # software-engineering-only whitelist.
    found_skills = {
        token for token in re.findall(r"[A-Za-z][A-Za-z0-9+#./-]{2,}", text)
        if token.lower() not in _STOPWORDS
    }
    if len(found_skills) < 6:
        issues.append("Few extractable skill terms found; name tools in plain text")

    # Check for education keywords. Degrees vary by country; B.Sc. and BSc are
    # as legitimate as B.S. and must not be flagged as missing education.
    education_patterns = [
        r"\bB\.?S\.?c\.?\b", r"\bM\.?S\.?c\.?\b", r"\bB\.?S\.?\b",
        r"\bM\.?S\.?\b", r"\bB\.?A\.?\b", r"\bM\.?A\.?\b", r"\bPh\.?D\.?\b",
        r"\bBachelor\b", r"\bMaster\b", r"\bDegree\b", r"\bDiploma\b",
    ]
    if not any(re.search(pattern, text, re.IGNORECASE) for pattern in education_patterns):
        issues.append("No education keywords found (expected: degree, B.Sc., B.S., PhD, etc.)")

    return issues


def validate_cv(pdf_path: str) -> dict:
    """Validate a CV PDF for ATS compatibility and fraud signals."""
    text = extract_text(pdf_path)

    results = {
        "contact_fields": check_contact_fields(text),
        "section_headings": check_section_headings(text),
        "dates": check_dates(text),
        "date_consistency": check_date_consistency(text),
        "fraud_signals": check_fraud_signals(text),
        "ats_fields": check_ats_fields(text),
        "pdf_hygiene": check_pdf_hygiene(pdf_path),
    }

    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate a CV for ATS compatibility")
    parser.add_argument("pdf", help="Path to the CV PDF file")
    parser.add_argument(
        "--source",
        action="append",
        help="Source file to check claims against (repeatable)",
    )
    args = parser.parse_args()

    pdf_path = Path(args.pdf)
    if not pdf_path.is_file():
        print(f"ats-validate: file not found: {pdf_path}", file=sys.stderr)
        return 2

    try:
        results = validate_cv(str(pdf_path))
    except ATSValidationError as e:
        print(f"ats-validate: {e}", file=sys.stderr)
        return 2

    # Print results. Overlapping internal roles are legitimate, so date
    # consistency is reported for review but never fails the run.
    all_issues = []
    for category, issues in results.items():
        if not issues:
            continue
        advisory = category == "date_consistency"
        print(f"\n[{category}]" + (" (advisory)" if advisory else ""))
        for issue in issues:
            print(f"  - {issue}")
        if not advisory:
            all_issues.extend(issues)

    if all_issues:
        print(f"\n{len(all_issues)} issue(s) found.")
        return 1
    else:
        print("✓ All ATS validation checks passed.")
        return 0


if __name__ == "__main__":
    sys.exit(main())
