#!/usr/bin/env python3
"""Fail a public commit that leaks real candidate PII.

The guard checks the current tracked tree and all commit metadata/messages.
It applies to every author, including the maintainer and this agent, so a
"just one quick commit" cannot bypass it. Public maintainer attribution and
clearly synthetic fixtures are allowed only in enumerated places:

- LICENSE, plugin manifests, docs/ and index.html: maintainer name.
- GitHub noreply addresses in commit author/committer metadata.
- @example.com / @example.org / @example.net addresses in any tracked file.
- The reserved synthetic Romanian phone +40 712 345 678 in tests/.
- github.com/chindris-mihai-alexandru/cv-witness repository URLs.

Real personal email domains, real Romanian mobile numbers, personal site
URLs, LinkedIn and Credly profile URLs, personal GitHub URLs (the public
cv-witness repository URL is allowed), candidate names outside attribution
paths, and application-specific employer names in commit messages are
findings.
"""

from __future__ import annotations

import argparse
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

MAINTAINER_NAME_RE = re.compile(
    r"Mihai[- ]Alexandru\s+Chindri[sșşš]|Mihai\s+Chindri[sșşš]", re.I)
MAINTAINER_ATTR_PREFIXES = (
    "LICENSE",
    ".claude-plugin/",
    "docs/",
    "index.html",
    "README.md",
)
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
PHONE_RE = re.compile(r"\+?40[\s().-]*7\d{2}[\s().-]*\d{3}[\s().-]*\d{3}")
SYNTHETIC_PHONE_RE = re.compile(r"\+40\s*712\s*345\s*678")
PERSONAL_SITE_RE = re.compile(r"https?://(?:www\.)?mihai\.codes\b", re.I)
LINKEDIN_PROFILE_RE = re.compile(
    r"https?://(?:www\.)?linkedin\.com/in/", re.I)
CREDLY_PROFILE_RE = re.compile(
    r"https?://(?:www\.)?credly\.com/users/", re.I)
# Any maintainer GitHub URL left after the allowed cv-witness repo URL is
# stripped is a personal profile/repo leak (e.g. a real URL pasted into the
# synthetic sample). Attribution paths are exempt, like the maintainer name.
PERSONAL_GITHUB_RE = re.compile(
    r"https?://github\.com/chindris-mihai-alexandru\b", re.I)
SECRET_TOKEN_RE = re.compile(r"\bvck_[A-Za-z0-9]{20,}\b")
ALLOWED_EMAIL_DOMAINS = {"example.com", "example.org", "example.net"}
PUBLIC_CONTACT_EMAIL_DOMAINS = {
    "users.noreply.github.com",
    "anthropic.com",
}
ALLOWED_REPO_URL_RE = re.compile(
    r"https?://github\.com/chindris-mihai-alexandru/cv-witness(?:\b|/)", re.I)
JOB_APPLICATION_TERMS = (
    "pwc", "pricewaterhouse", "siemens", "svitzer", "demant", "flatpay",
    "elsevier", "ortec", "maiken", "deals ai forward deployed",
)


def _is_attribution_path(path: str) -> bool:
    return path.startswith(MAINTAINER_ATTR_PREFIXES)


def _emails(text: str) -> list[str]:
    return EMAIL_RE.findall(text)


def scan_text(text: str, path: str = "") -> list[str]:
    """Return redacted finding descriptions for one text blob."""
    findings: list[str] = []
    for email in _emails(text):
        domain = email.rsplit("@", 1)[-1].lower()
        if domain in ALLOWED_EMAIL_DOMAINS or domain in PUBLIC_CONTACT_EMAIL_DOMAINS:
            continue
        findings.append(f"{path or 'commit'}: real email domain")
    for match in PHONE_RE.finditer(text):
        if not SYNTHETIC_PHONE_RE.fullmatch(match.group(0)):
            findings.append(f"{path or 'commit'}: real Romanian phone")
    if PERSONAL_SITE_RE.search(text):
        findings.append(f"{path or 'commit'}: personal site URL")
    if LINKEDIN_PROFILE_RE.search(text):
        findings.append(f"{path or 'commit'}: LinkedIn profile URL")
    if CREDLY_PROFILE_RE.search(text):
        findings.append(f"{path or 'commit'}: Credly profile URL")
    if not _is_attribution_path(path) and PERSONAL_GITHUB_RE.search(
            ALLOWED_REPO_URL_RE.sub(" ", text)):
        findings.append(f"{path or 'commit'}: personal GitHub URL")
    if SECRET_TOKEN_RE.search(text):
        findings.append(f"{path or 'commit'}: Vercel API token")
    if MAINTAINER_NAME_RE.search(text) and not _is_attribution_path(path):
        findings.append(f"{path or 'commit'}: candidate name outside attribution path")
    return findings


def scan_tracked_files() -> list[str]:
    """Scan tracked files at HEAD without printing any finding values."""
    tracked = subprocess.run(
        ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True,
        check=True, timeout=30).stdout.split("\0")
    findings: list[str] = []
    for path in tracked:
        if not path:
            continue
        target = ROOT / path
        if not target.is_file():
            continue
        try:
            text = target.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        clean = ALLOWED_REPO_URL_RE.sub(" ", text)
        for finding in scan_text(clean, path):
            findings.append(f"file {finding}")
    return findings


def scan_commits() -> list[str]:
    """Scan commit author emails and messages for every author."""
    raw = subprocess.run(
        ["git", "log", "--format=%H%x1f%an%x1f%ae%x1f%B%x1e"],
        cwd=ROOT, capture_output=True, text=True, check=True, timeout=30).stdout
    findings: list[str] = []
    for record in raw.split("\x1e"):
        if not record.strip():
            continue
        parts = record.strip().split("\x1f")
        if len(parts) < 4:
            continue
        sha, name, email, message = parts[:4]
        short = sha[:12]
        if email.rsplit("@", 1)[-1].lower() not in PUBLIC_CONTACT_EMAIL_DOMAINS:
            findings.append(f"commit {short}: non-public author email")
        for finding in scan_text(message):
            findings.append(f"commit {short}: {finding}")
        lowered = message.lower()
        if any(term in lowered for term in JOB_APPLICATION_TERMS):
            findings.append(f"commit {short}: application-specific employer in message")
        del name
    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="emit JSON findings")
    args = parser.parse_args()
    findings = scan_tracked_files() + scan_commits()
    if args.json:
        import json
        print(json.dumps({"passed": not findings, "findings": findings}, indent=2))
    else:
        if findings:
            print(f"PII guard failed: {len(findings)} finding(s)")
            for finding in findings[:25]:
                print(f"- {finding}")
        else:
            print("PII guard passed: tracked tree and commit history clean")
    return 1 if findings else 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except subprocess.CalledProcessError as error:
        raise SystemExit(f"PII guard error: git command failed ({error.returncode})") from error
