#!/usr/bin/env python3
"""Role-fit audit: map a posting's requirements to evidence in a master CV.

Segments a posting into individual requirements (bullets first, then sentences
from requirement-style prose), classifies each into broad categories, and
checks which requirement terms actually appear in the master document. Every
verdict is lexical triage, not a truth verdict or an ATS score: a matched term
means the master document mentions it, and a missing term is a question to
verify, never a reason to add an unsupported claim.

Usage:
    python3 scripts/role_fit_audit.py posting.txt foundation.md --output report.json
    python3 scripts/role_fit_audit.py posting.txt foundation.md --report

Exit codes:
    0 - audit complete without gaps
    1 - audit complete with gaps (still reports)
    2 - input or tool error
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

# Broad requirement categories. A requirement may belong to several at once;
# the categories only describe, they never prove that evidence exists.
CATEGORY_SCHEMAS = {
    "software": {
        "label": "Software Engineering",
        "patterns": [
            r"python", r"c\+\+", r"\bjava\b", r"kotlin", r"javascript", r"typescript",
            r"git\b", r"ci/cd", r"continuous integration", r"api\b", r"rest\b",
            r"micro-?service", r"object-oriented", r"compiler", r"runtime",
            r"framework", r"linux", r"shell", r"bash", r"powershell", r"sql\b",
            r"programming",
            r"postgres", r"react", r"flutter", r"embedded software",
        ],
    },
    "ml": {
        "label": "Machine Learning & AI",
        "patterns": [
            r"machine learning", r"\bml\b", r"artificial intelligence", r"\bai\b",
            r"llm\b", r"large language model", r"deep learning", r"neural",
            r"model", r"training", r"inference", r"pytorch", r"tensorflow",
            r"rag\b", r"retrieval", r"agent", r"prompt", r"dataset", r"evaluation",
            r"cuda", r"triton", r"kernel", r"quantiz",
        ],
    },
    "hardware": {
        "label": "Hardware & Architecture",
        "patterns": [
            r"hardware", r"digital", r"\bhdl\b", r"systemverilog", r"verilog",
            r"vhdl", r"fpga", r"\bgpu\b", r"\bcpu\b", r"\bnpu\b", r"\bsoc\b",
            r"silicon", r"\brtl\b", r"computer architecture", r"microarchitecture",
            r"synthesis", r"static timing", r"place and route", r"low-power",
            r"\bppa\b", r"semiconductor", r"\barm\b",
        ],
    },
    "testing": {
        "label": "Testing & Verification",
        "patterns": [
            r"test", r"verification", r"coverage", r"simulation", r"testbench",
            r"formal", r"pytest", r"playwright", r"\bqa\b", r"regression",
            r"debug", r"failure", r"root cause",
        ],
    },
    "data": {
        "label": "Data & Analytics",
        "patterns": [
            r"excel", r"power bi", r"sql\b", r"data analysis", r"data analytics",
            r"kpi\b", r"reporting", r"etl\b", r"pentaho", r"pandas", r"tableau",
            r"dashboard", r"analytics", r"data validation",
        ],
    },
    "operations": {
        "label": "Operations & Reliability",
        "patterns": [
            r"incident", r"uptime", r"99%", r"monitor", r"stability", r"service",
            r"resolution", r"escalation", r"on-call", r"root-cause", r"appdynamics",
            r"mylearning", r"saba", r"\blms\b",
        ],
    },
    "itsm": {
        "label": "ITSM",
        "patterns": [
            r"itil", r"ticketing", r"jira", r"change management", r"service desk",
            r"service request", r"\bsla\b", r"release management", r"it asset",
            r"event management",
        ],
    },
    "automation": {
        "label": "Automation",
        "patterns": [
            r"automation", r"automate", r"pipeline", r"postman", r"newman",
            r"scripting", r"azure devops", r"gitlab", r"github actions",
        ],
    },
    "communication": {
        "label": "Communication & Stakeholders",
        "patterns": [
            r"communication", r"stakeholder", r"presentation", r"cross-functional",
            r"technical and non-technical", r"senior management", r"collaborat",
            r"explain", r"written and verbal",
        ],
    },
    "governance": {
        "label": "Governance & Risk",
        "patterns": [
            r"compliance", r"\brisk\b", r"governance", r"audit", r"regulatory",
            r"policy",
        ],
    },
    "education": {
        "label": "Education & Certification",
        "patterns": [
            r"\bdegree\b", r"master", r"bachelor", r"phd", r"university",
            r"certification", r"certified", r"\baws\b", r"azure",
        ],
    },
    "culture": {
        "label": "Culture & Mindset",
        "patterns": [
            r"structured", r"analytical", r"proactive", r"ownership", r"curious",
            r"prioriti", r"work effectively", r"team", r"collaborat", r"motivat",
        ],
    },
}

# Headings that open a requirements block in prose postings.
REQUIREMENT_HEADING = re.compile(
    r"\b(requirements?|qualifications?|skills?|what you(?:'|’)ll bring|what you bring|"
    r"we(?:'|’)re looking for|we are looking for|your (?:skills|profile|experience|toolbox)|"
    r"who you are|about you|must[- ]haves?|nice to have|desired|preferred|"
    r"experience and skills|minimum qualifications)\b",
    re.IGNORECASE,
)
# Section questions such as "What will your responsibilities be?" are headings,
# not requirements, even though they contain a requirement cue word.
QUESTION_HEADING = re.compile(
    r"^(?:what|who|when|where|why|how)\b[^.]{0,90}\?$",
    re.IGNORECASE,
)
# Headings that end a requirements block.
STOP_HEADING = re.compile(
    r"\b(benefits?|about (?:us|the (?:role|team|company|job|position))|life at|perks|compensation|"
    r"salary|how to apply|application process|hiring process|equal opportunit|privacy|"
    r"locations?|our stories|rewards|what we offer|why (?:join|arm))\b",
    re.IGNORECASE,
)
BOILERPLATE = re.compile(
    r"(apply now|cookie|privacy policy|terms of use|equal opportunit|sign in|log in|"
    r"share this job|back to|follow us|©|all rights reserved|job alerts|"
    r"talent community|saved jobs|view all jobs|already applied)",
    re.IGNORECASE,
)
BULLET = re.compile(r"^\s*(?:[-*•–]|\d+[.)])\s+(.+)$")
LOCATION_LIKE = re.compile(r"^[A-Z][\w .'-]+, [A-Z][\w .'-]+\.?$")
SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9])")
# A prose line with these words is a requirement even without a heading.
REQUIREMENT_CUE = re.compile(
    r"\b(you\s+(?:have|has|must|should|need|can|bring|enjoy|are|were|"
    r"will\s+(?:be\s+)?(?:expected|responsible|working))|"
    r"you(?:'|’)ll\s+(?:bring|need|work)|"
    r"your|degree|experience|knowledge|skills?|ability|proficien|familiar|"
    r"understanding|qualities|must|required|looking for|hold|enjoys?|curious|"
    r"interested|programming|responsibilities)\b",
    re.IGNORECASE,
)
# Marketing and process prose that mentions "you" but is not a requirement.
SKIP_SENTENCE = re.compile(
    r"(we offer|you(?:'|’)ll receive|salary|relocation|visa|sponsorship|perks|benefits|"
    r"join us|apply|10x mindset|equal opportunit|privacy|global graduate conference|"
    r"wellbeing|health|working at arm|rewards package|cookie|"
    r"strong candidates|candidates will|we hire|we(?:'|’)re hiring)",
    re.IGNORECASE,
)
# Low-signal words that should not decide a verdict on their own.
GENERIC_TOKENS = {
    "write", "writing", "analysis", "analyze", "analyse", "automation", "tooling",
    "tools", "pipeline", "pipelines", "code", "coding", "reliable", "clear",
    "complex", "behaviour", "behavior", "investigate", "investigation", "problem",
    "problems", "solution", "solutions", "ideas", "findings", "colleagues",
    "environment", "fast", "paced", "dynamic", "collaborate", "collaboration",
    "innovative", "interested", "passion", "passionate", "motivated", "motivation",
    "opportunity", "opportunities", "learn", "learning", "new", "technologies",
    "technology", "methodologies", "methodology", "principles", "concepts",
    "fundamentals", "systems", "system",
}
NEGATION = re.compile(r"\b(no|not|never|without|none|lack|lacking|missing)\b")

MIN_BULLET_CHARS = 8
MIN_PROSE_CHARS = 20
MAX_REQUIREMENT_CHARS = 320
MAX_REQUIREMENTS = 60

STOPWORDS = {
    "and", "the", "for", "with", "that", "this", "from", "your", "you", "our", "are",
    "will", "have", "has", "had", "can", "able", "ability", "experience", "knowledge",
    "understanding", "skills", "skill", "strong", "good", "excellent", "great", "well",
    "work", "working", "works", "develop", "developing", "development", "build",
    "building", "design", "designing", "using", "use", "used", "field", "related",
    "degree", "master", "bachelor", "phd", "university", "programme", "program", "start",
    "date", "applicants", "individuals", "looking", "team", "teams", "role", "plus",
    "advantage", "qualities", "help", "application", "stand", "out", "hold", "on",
    "track", "by", "the", "a", "an", "or", "of", "in", "to", "is", "be", "as", "at",
    "it", "its", "their", "they", "we", "who", "what", "how", "where", "when", "which",
    "not", "no", "do", "does", "enjoy", "eager", "comfortable", "fast-paced", "dynamic",
}
TECH_SHORT = {
    "ai", "ml", "c", "c++", "c#", "go", "r", "ci", "cd", "ui", "ux", "os", "db",
    "sql", "aws", "gpu", "cpu", "npu", "hdl", "rtl", "fpga", "soc", "api", "llm",
    "rag", "arm", "qa", "kpi", "etl", "lms", "sla",
}
# A term counts as evidence when the master document says the same thing in
# another spelling. Absence of a synonym never proves absence of the skill.
SYNONYMS = {
    "ml": ("machine learning",),
    "ai": ("artificial intelligence",),
    "llm": ("large language model",),
    "ci/cd": ("continuous integration", "gitlab", "github actions", "azure devops"),
    "postgres": ("postgresql",),
    "postgresql": ("postgres",),
    "degree": ("m.s.", "b.a.", "master", "bachelor", "university"),
    "master": ("m.s.",),
    "oop": ("object-oriented", "object oriented"),
    "microservice": ("microservices", "micro-service"),
    "rest": ("rest",),
    "powershell": ("powershell",),
    "gitlab": ("gitlab",),
    "pytorch": ("pytorch", "torch"),
    "sklearn": ("scikit-learn",),
}


def read_text(path: str) -> str:
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"File not found: {path}")
    return p.read_text(encoding="utf-8", errors="replace")


def normalize(text: str) -> str:
    return " ".join(text.casefold().split())


def split_sentences(text: str) -> list[str]:
    return [part.strip() for part in SENTENCE_SPLIT.split(text) if part.strip()]


def usable_requirement(text: str, minimum: int) -> bool:
    if not minimum <= len(text) <= MAX_REQUIREMENT_CHARS:
        return False
    if BOILERPLATE.search(text):
        return False
    if text.lower().startswith(("http", "www")):
        return False
    if len(text) <= 45 and LOCATION_LIKE.match(text):
        return False
    return bool(re.search(r"[A-Za-z]", text))


def extract_requirement_blocks(posting: str) -> list[dict]:
    """Split a posting into individual requirements.

    Every bullet outside boilerplate is kept; prose is kept only inside a
    requirement-style section. The whole posting is never returned as one
    requirement: a posting with no recognisable requirements yields [].
    """
    blocks: list[dict] = []
    seen: set[str] = set()
    in_requirements = False

    def add(text: str, section: str, minimum: int) -> None:
        text = " ".join(text.split())
        key = normalize(text)
        if key in seen or not usable_requirement(text, minimum):
            return
        seen.add(key)
        blocks.append({"text": text, "section": section})

    for raw in posting.splitlines():
        line = raw.strip()
        if not line:
            continue
        if len(line) <= 90 and QUESTION_HEADING.search(line):
            continue
        if len(line) <= 90 and not line.endswith("."):
            if REQUIREMENT_HEADING.search(line):
                in_requirements = True
                continue
            if STOP_HEADING.search(line):
                in_requirements = False
                continue
        bullet = BULLET.match(line)
        if bullet:
            add(bullet.group(1), "bullets", MIN_BULLET_CHARS)
            continue
        if not line.endswith(":") and (
            in_requirements or REQUIREMENT_CUE.search(line)
        ) and not SKIP_SENTENCE.search(line):
            for sentence in split_sentences(line):
                # Apply the cue per sentence: one marketing sentence on a line
                # must not drag every other sentence into the requirement list.
                if in_requirements or (
                    REQUIREMENT_CUE.search(sentence)
                    and not SKIP_SENTENCE.search(sentence)
                ):
                    add(sentence, "prose", MIN_PROSE_CHARS)
        if len(blocks) >= MAX_REQUIREMENTS:
            break
    return blocks[:MAX_REQUIREMENTS]


def classify_requirement(text: str) -> list[str]:
    lowered = text.casefold()
    categories = [
        key for key, schema in CATEGORY_SCHEMAS.items()
        if any(re.search(pattern, lowered) for pattern in schema["patterns"])
    ]
    return categories or ["general"]


def tokens(text: str) -> list[str]:
    found = re.findall(r"[a-z0-9][a-z0-9+#./-]*", text.casefold())
    result = []
    for token in found:
        token = token.strip(".-/")
        if token in STOPWORDS:
            continue
        if len(token) < 3 and token not in TECH_SHORT:
            continue
        if token not in result:
            result.append(token)
    return result


def occurrences(term: str, text: str):
    """Non-negated occurrences of a term as whole words."""
    pattern = re.compile(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])")
    for match in pattern.finditer(text):
        window = text[max(0, match.start() - 50):match.start()]
        if not NEGATION.search(window):
            yield match


def has_evidence(token: str, foundation_text: str, foundation_tokens: set[str]) -> bool:
    if token in foundation_tokens and any(occurrences(token, foundation_text)):
        return True
    for phrase in SYNONYMS.get(token, ()):
        if any(occurrences(phrase, foundation_text)):
            return True
    return False


def count_evidence(pattern: str, text: str) -> int:
    """Category evidence that ignores negated mentions such as 'no hardware'."""
    count = 0
    for match in re.finditer(pattern, text):
        window = text[max(0, match.start() - 50):match.start()]
        if not NEGATION.search(window):
            count += 1
    return count


def audit(posting_path: str, foundation_path: str) -> dict:
    posting = read_text(posting_path)
    foundation_text = normalize(read_text(foundation_path))
    foundation_tokens = set(tokens(foundation_text))
    blocks = extract_requirement_blocks(posting)

    report = {
        "posting": Path(posting_path).name,
        "foundation": Path(foundation_path).name,
        "requirement_count": len(blocks),
        "requirements": [],
        "summary": {"total": len(blocks), "matched": 0, "partial": 0, "gap": 0},
        "note": (
            "Lexical triage only: a matched term means the master document mentions it, "
            "not that the requirement is fully satisfied. Review every partial and gap."
        ),
    }
    if not blocks:
        report["warning"] = (
            "No requirements recognised. The posting may be image-only, a fragment, "
            "or phrased without bullets/requirement headings."
        )
        return report
    if len(blocks) < 3:
        report["warning"] = (
            f"Only {len(blocks)} requirement(s) recognised; check that the posting text "
            "is complete before trusting the summary."
        )

    for index, block in enumerate(blocks, start=1):
        categories = classify_requirement(block["text"])
        requirement_tokens = tokens(block["text"])
        matched = [
            token for token in requirement_tokens
            if has_evidence(token, foundation_text, foundation_tokens)
        ]
        missing = [token for token in requirement_tokens if token not in matched]
        category_evidence = {
            key: sum(
                count_evidence(pattern, foundation_text)
                for pattern in CATEGORY_SCHEMAS[key]["patterns"]
            )
            for key in categories if key in CATEGORY_SCHEMAS
        }
        key_tokens = [token for token in requirement_tokens if token not in GENERIC_TOKENS]
        scored = key_tokens or requirement_tokens
        matched_key = [token for token in matched if token in scored]
        coverage = len(matched_key) / len(scored) if scored else 0.0
        if scored:
            if matched_key and coverage >= 0.5:
                verdict = "matched"
            elif matched_key:
                verdict = "partial"
            else:
                verdict = "gap"
        else:
            # Only generic or soft wording: category evidence is the fallback.
            verdict = "matched" if any(category_evidence.values()) else "gap"

        report["requirements"].append({
            "id": index,
            "text": block["text"],
            "section": block["section"],
            "categories": categories,
            "verdict": verdict,
            "matched_terms": matched,
            "missing_terms": missing,
            "coverage": round(coverage, 2),
            "category_evidence": {
                key: count for key, count in category_evidence.items() if count
            },
        })
        report["summary"][verdict] += 1
    return report


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Audit a job posting's requirements against a master CV."
    )
    parser.add_argument("posting", help="Path to the posting text file")
    parser.add_argument("foundation", help="Path to the master CV (foundation.md)")
    parser.add_argument("--output", help="Path to write the JSON report")
    parser.add_argument("--report", action="store_true", help="Print a readable summary")
    args = parser.parse_args()

    try:
        report = audit(args.posting, args.foundation)
    except Exception as error:  # noqa: BLE001 - CLI boundary reports any input failure
        print(f"role-fit-audit: {error}", file=sys.stderr)
        return 2

    if args.output:
        try:
            Path(args.output).write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
        except OSError as error:
            print(f"role-fit-audit: cannot write {args.output}: {error}", file=sys.stderr)
            return 2

    if args.report:
        summary = report["summary"]
        print(f"=== Role-fit audit: {report['posting']} ===")
        print(f"Requirements found: {summary['total']}")
        print(f"  matched:   {summary['matched']}")
        print(f"  partial:   {summary['partial']}")
        print(f"  gap:       {summary['gap']}")
        if report.get("warning"):
            print(f"  warning:   {report['warning']}")
        print()
        for requirement in report["requirements"]:
            print(f"[{requirement['id']}] ({requirement['verdict']}) "
                  f"[{', '.join(requirement['categories'])}]")
            print(f"    {requirement['text'][:140]}")
            if requirement["matched_terms"]:
                print(f"    matched: {', '.join(requirement['matched_terms'][:8])}")
            if requirement["missing_terms"]:
                print(f"    missing: {', '.join(requirement['missing_terms'][:8])}")
        print()
        print("Note: " + report["note"])
        print("Verdict: ", end="")
        if summary["total"] == 0:
            print("NO REQUIREMENTS RECOGNISED")
        elif summary["matched"] == summary["total"]:
            print("PASS")
        elif summary["gap"]:
            print("REVIEW REQUIRED")
        else:
            print("PARTIAL")

    return 0 if report["summary"]["gap"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
