#!/usr/bin/env python3
"""Optional Hunter.io lead lookup: domain search, email finder, verification.

Read-only. The API key comes from HUNTER_API_KEY, HUNTER_API_KEY_FILE or
~/.cv-witness/hunter.key and is sent only in the X-API-KEY header. It is never
printed, written or placed in a URL. Results contain personal contact data:
keep them private and treat them as leads, not verified contacts.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
import urllib.error
import urllib.parse
import urllib.request

try:
    from cv_checks import CheckError, read_http_bytes, read_http_text
except ImportError:  # package import (tests import scripts.*)
    from scripts.cv_checks import CheckError, read_http_bytes, read_http_text
from pathlib import Path

BASE_URL = "https://api.hunter.io/v2"
DEFAULT_KEY_PATH = "~/.cv-witness/hunter.key"
DOMAIN_RE = re.compile(
    r"^(?=.{1,253}$)(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _redact(text, secret):
    """Keep a credential out of every error path."""
    text = str(text)
    return text.replace(secret, "[redacted]") if secret else text


def resolve_api_key(key_file=None, environ=None):
    """Return (key, error). The environment wins over a key file."""
    env = os.environ if environ is None else environ
    key = (env.get("HUNTER_API_KEY") or "").strip()
    if key:
        return key, None
    path = Path(key_file or env.get("HUNTER_API_KEY_FILE") or DEFAULT_KEY_PATH).expanduser()
    if not path.exists():
        return None, f"Hunter API key not configured; set HUNTER_API_KEY or write {path}"
    try:
        if os.name == "posix" and path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
            return None, f"{path} is accessible by other users; run chmod 600 {path}"
        key = path.read_text(encoding="utf-8").strip()
    except OSError as error:
        return None, f"cannot read {path}: {error.strerror or error}"
    if not key:
        return None, f"{path} is empty"
    return key, None


def normalize_domain(value):
    domain = value.strip().lower().rstrip(".")
    if "://" in domain or "/" in domain or "@" in domain:
        raise ValueError("pass a bare domain such as example.com, not a URL or email")
    if not DOMAIN_RE.match(domain):
        raise ValueError(f"invalid domain: {value}")
    return domain


def normalize_email(value):
    email = value.strip()
    if not EMAIL_RE.match(email):
        raise ValueError(f"invalid email: {value}")
    return email


def _api_error(status, body, api_key):
    detail = ""
    try:
        payload = json.loads(body)
    except (json.JSONDecodeError, TypeError):
        payload = None
    errors = payload.get("errors") if isinstance(payload, dict) else None
    if isinstance(errors, list) and errors:
        detail = "; ".join(
            str(item.get("details") or item.get("id") or item)
            for item in errors if isinstance(item, dict))
    if not detail:
        detail = (body or "").strip()[:200] or "request failed"
    hint = {401: " (check the API key)", 403: " (rate limit)",
            429: " (usage limit; wait or upgrade)"}.get(status, "")
    return _redact(f"Hunter HTTP {status}{hint}: {detail}", api_key)


def _request(endpoint, params, api_key, timeout=30):
    """GET one endpoint. Returns (payload, credits, error); never the key."""
    query = urllib.parse.urlencode(
        {key: value for key, value in params.items() if value not in (None, "")})
    url = f"{BASE_URL}/{endpoint}" + (f"?{query}" if query else "")
    request = urllib.request.Request(url, headers={
        "Accept": "application/json",
        "X-API-KEY": api_key,
        "User-Agent": "cv-witness-hunter/1.0",
    })
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = read_http_text(response)
            credits = {
                "used": response.headers.get("X-Credits-Used"),
                "unit": response.headers.get("X-Credits-Unit"),
            }
    except CheckError:
        return None, None, "Hunter response exceeds the size limit"
    except urllib.error.HTTPError as error:
        try:
            body = read_http_text(error, limit=65536)
        except CheckError:
            body = ""
        error.close()
        return None, None, _api_error(error.code, body, api_key)
    except urllib.error.URLError as error:
        return None, None, _redact(f"network error: {error.reason}", api_key)
    except (TimeoutError, OSError) as error:
        return None, None, _redact(f"request failed: {error}", api_key)
    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        return None, None, _redact(
            f"Hunter returned non-JSON: {body[:200]}", api_key)
    if not isinstance(payload, dict):
        return None, None, "Hunter returned an unexpected JSON payload"
    if credits["used"] is None:
        credits = None
    return payload, credits, None


def _email_record(item):
    return {
        "value": item.get("value"),
        "type": item.get("type"),
        "provenance": item.get("provenance"),
        "confidence": item.get("confidence"),
        "first_name": item.get("first_name"),
        "last_name": item.get("last_name"),
        "position": item.get("position"),
        "department": item.get("department"),
        "seniority": item.get("seniority"),
        "linkedin": item.get("linkedin"),
        "verification": (item.get("verification") or {}).get("status"),
    }


def domain_search(domain, api_key, limit=10, department=None, seniority=None,
                  email_type=None, timeout=30):
    """List the addresses Hunter has found for one domain."""
    domain = normalize_domain(domain)
    payload, credits, error = _request(
        "domain-search",
        {"domain": domain, "limit": limit, "department": department,
         "seniority": seniority, "type": email_type},
        api_key, timeout)
    if error:
        return {"domain": domain, "emails": [], "credits": credits, "error": error}
    data = payload.get("data") or {}
    meta = payload.get("meta") or {}
    return {
        "domain": data.get("domain") or domain,
        "organization": data.get("organization"),
        "pattern": data.get("pattern"),
        "results": meta.get("results"),
        "emails": [_email_record(item) for item in data.get("emails") or []
                   if isinstance(item, dict)],
        "credits": credits,
        "error": None,
    }


def email_finder(domain, first_name, last_name, api_key, timeout=30):
    """Find the most likely address for one person at a domain."""
    domain = normalize_domain(domain)
    first_name = first_name.strip()
    last_name = last_name.strip()
    if not first_name or not last_name:
        raise ValueError("first and last name are required")
    payload, credits, error = _request(
        "email-finder",
        {"domain": domain, "first_name": first_name, "last_name": last_name},
        api_key, timeout)
    if error:
        return {"domain": domain, "email": None, "credits": credits, "error": error}
    data = payload.get("data") or {}
    return {
        "domain": data.get("domain") or domain,
        "first_name": data.get("first_name") or first_name,
        "last_name": data.get("last_name") or last_name,
        "email": data.get("email"),
        "score": data.get("score"),
        "position": data.get("position"),
        "company": data.get("company"),
        "verification": (data.get("verification") or {}).get("status"),
        "credits": credits,
        "error": None,
    }


def verify_email(email, api_key, timeout=30):
    """Check deliverability signals for one address."""
    email = normalize_email(email)
    payload, credits, error = _request(
        "email-verifier", {"email": email}, api_key, timeout)
    if error:
        return {"email": email, "credits": credits, "error": error}
    data = payload.get("data") or {}
    return {
        "email": data.get("email") or email,
        "status": data.get("status"),
        "result": data.get("result"),
        "score": data.get("score"),
        "disposable": data.get("disposable"),
        "webmail": data.get("webmail"),
        "accept_all": data.get("accept_all"),
        "mx_records": data.get("mx_records"),
        "smtp_check": data.get("smtp_check"),
        "sources": len(data.get("sources") or []),
        "credits": credits,
        "error": None,
    }


def _parser():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--api-key-file",
        help=f"private key file (default: $HUNTER_API_KEY_FILE or {DEFAULT_KEY_PATH})")
    parser.add_argument("--timeout", type=float, default=30)
    commands = parser.add_subparsers(dest="command", required=True)

    search = commands.add_parser("domain-search", help="list addresses published for a domain")
    search.add_argument("domain")
    search.add_argument("--limit", type=int, default=10)
    search.add_argument("--department")
    search.add_argument("--seniority", choices=("junior", "senior", "executive"))
    search.add_argument("--type", choices=("personal", "generic"))

    finder = commands.add_parser("email-finder", help="find one person's likely address")
    finder.add_argument("domain")
    finder.add_argument("--first", required=True)
    finder.add_argument("--last", required=True)

    verify = commands.add_parser("verify", help="check deliverability signals for one address")
    verify.add_argument("email")
    return parser


def main(argv=None):
    args = _parser().parse_args(argv)
    api_key, error = resolve_api_key(args.api_key_file)
    if error:
        print(json.dumps({"error": error}), file=sys.stderr)
        return 2
    try:
        if args.command == "domain-search":
            result = domain_search(
                args.domain, api_key, limit=args.limit, department=args.department,
                seniority=args.seniority, email_type=args.type, timeout=args.timeout)
        elif args.command == "email-finder":
            result = email_finder(
                args.domain, args.first, args.last, api_key, timeout=args.timeout)
        else:
            result = verify_email(args.email, api_key, timeout=args.timeout)
    except ValueError as error:
        print(json.dumps({"error": str(error)}), file=sys.stderr)
        return 2
    json.dump(result, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0 if result.get("error") is None else 1


if __name__ == "__main__":
    raise SystemExit(main())
