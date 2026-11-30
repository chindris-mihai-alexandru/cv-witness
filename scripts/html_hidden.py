"""Shared hidden-content signals for posting text checks.

The posting-integrity scan and the liveness gate must agree on what "hidden"
means. Keeping the patterns here avoids two drifting copies and lets both
recognise the hidden expired-job templates shipped by Phenom career sites.
"""

import re

HIDDEN_STYLE = re.compile(
    r"display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0(?:\.0+)?\b|"
    r"font-size\s*:\s*0(?:px|pt|em|rem)?\b|color\s*:\s*transparent|"
    r"clip\s*:|position\s*:\s*absolute[^;]*left\s*:\s*-?\d{3,}", re.I)
HIDDEN_ATTR = re.compile(r"\b(?:hidden|aria-hidden\s*=\s*['\"]true['\"])\b", re.I)
HIDDEN_CLASSES = frozenset(("phw-d-none",))
HIDDEN_CLASS_ATTR = re.compile(
    r"\bclass\s*=\s*[\"'][^\"']*\b(?:%s)\b[^\"']*[\"']" % "|".join(HIDDEN_CLASSES), re.I)


def hidden_in_attr_text(attrs):
    """True when raw HTML attribute text marks an element as hidden."""
    return bool(HIDDEN_STYLE.search(attrs) or HIDDEN_ATTR.search(attrs)
                or HIDDEN_CLASS_ATTR.search(attrs))


def hidden_in_attrs(attrs, void_tags=()):
    """True for a dict of parsed HTML attributes (HTMLParser style)."""
    values = dict(attrs)
    if values.get("hidden") is not None:
        return True
    if str(values.get("aria-hidden", "")).lower() == "true":
        return True
    classes = (values.get("class") or "").split()
    if any(name in HIDDEN_CLASSES for name in classes):
        return True
    return bool(HIDDEN_STYLE.search(values.get("style") or ""))
