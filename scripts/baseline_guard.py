#!/usr/bin/env python3
"""Warn when the current CV.pdf is no longer the candidate-approved baseline.

A tailored PDF saved as CV.pdf can silently become the format baseline for the
next application, carrying the previous role line and emphasis into a new CV.
This read-only guard compares the identity line of CV.pdf with the preserved
approved baseline (CV-approved-baseline.pdf by default) and reports drift.

It never edits files and never prints CV text beyond the short role line.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

if __package__:
    from .cv_checks import CheckError, read_text
else:
    from cv_checks import CheckError, read_text

DEFAULT_DIR = Path.home() / "Downloads" / "Career"


def identity_lines(text):
    """Return (name, role) from the first two non-empty extracted lines."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return None, None
    name = re.sub(r"\s+", " ", lines[0])
    role = re.sub(r"\s+", " ", lines[1]) if len(lines) > 1 else None
    return name, role


def check(cv_path, approved_path=None):
    """Build an advisory report. Missing approved file is not a failure."""
    cv_path = Path(cv_path).expanduser()
    result = {"cv": str(cv_path), "name": None, "role": None,
              "approved": None, "approved_role": None,
              "drift": None, "recommendation": None, "error": None}
    try:
        name, role = identity_lines(read_text(cv_path))
    except (CheckError, OSError) as error:
        result["error"] = str(error)
        return result
    result["name"], result["role"] = name, role
    if approved_path is None:
        result["recommendation"] = (
            "No approved baseline path supplied; confirm the design reference "
            "with the candidate before tailoring.")
        return result
    approved_path = Path(approved_path).expanduser()
    result["approved"] = str(approved_path)
    if not approved_path.is_file():
        result["recommendation"] = (
            f"Approved baseline not found at {approved_path}; ask the candidate "
            "which file is the design reference.")
        return result
    try:
        _, approved_role = identity_lines(read_text(approved_path))
    except (CheckError, OSError) as error:
        result["error"] = str(error)
        return result
    result["approved_role"] = approved_role
    drift = bool(role and approved_role and role != approved_role)
    result["drift"] = drift
    result["recommendation"] = (
        "CV.pdf identity differs from the approved baseline; use the approved "
        "file as the design reference and confirm with the candidate."
        if drift else "CV.pdf identity matches the approved baseline.")
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cv", default=str(DEFAULT_DIR / "CV.pdf"),
                        help="current CV file (default: ~/Downloads/Career/CV.pdf)")
    parser.add_argument("--approved", default=str(DEFAULT_DIR / "CV-approved-baseline.pdf"),
                        help="candidate-approved baseline file")
    args = parser.parse_args(argv)
    json.dump(check(args.cv, args.approved), sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
