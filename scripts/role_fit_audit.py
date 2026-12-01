#!/usr/bin/env python3
"""Role-fit audit: map each posting requirement to verified evidence in foundation.md.

Parses a job posting into structured requirements, classifies each into a
requirement category, then matches each category against the candidate's
verified experience (foundation.md). Emits a structured report:

  matched       - evidence found for this requirement
  partial       - related evidence found but not a direct match
  gap           - no verified evidence for this requirement

Usage:
    python3 scripts/role_fit_audit.py posting.txt foundation.md --output report.json
    python3 scripts/role_fit_audit.py posting.txt foundation.md --report

Exit codes:
    0 - audit complete (verdicts reported)
    1 - audit completed with gaps (still reports)
    2 - input or tool error
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

# Requirement category taxonomy. Each category maps to a set of evidence
# keywords that, when found in foundation.md, count as supporting evidence.
CATEGORY_SCHEMAS = {
    "operations": {
        "label": "Operations",
        "description": "Service stability, incident resolution, uptime, monitoring",
        "keywords": [
            r"incident", r"uptime", r"99%", r"monitor", r"stability", r"service",
            r"resolution", r"escalation", r"on-call", r"root-cause", r"rc a",
            r"appdynamics", r"sie portal", r"mylearning", r"saba", r"lms",
        ],
    },
    "itsm": {
        "label": "ITSM",
        "description": "Ticketing, ITSM principles, change and problem management",
        "keywords": [
            r"itil", r"ticketing", r"jira", r"change management", r"problem",
            r"service desk", r"service request", r"sla", r"service level",
            r"change enablement", r"release", r"release management",
            r"configuration", r"it asset", r"event management",
        ],
    },
    "data": {
        "label": "Data & Analytics",
        "description": "Data analysis, reporting, KPIs, BI, data tooling",
        "keywords": [
            r"excel", r"power bi", r"sql", r"powerpoint", r"data analysis",
            r"data analytics", r"kpi", r"reporting", r"etl", r"data workflow",
            r"pentaho", r"php", r"pandas", r"tableau", r"dashboard",
            r"trend", r"analytics", r"data validation",
        ],
    },
    "automation": {
        "label": "Automation & AI",
        "description": "Process automation, AI, LLM agents, CI/CD automation",
        "keywords": [
            r"automation", r"ai", r"llm", r"agent", r"rag", r"machine learning",
            r"ci/cd", r"gitlab", r"azure devops", r"pipeline", r"postman",
            r"newman", r"scripting", r"pentaho", r"python", r"adalflow",
            r"langchain", r"chromadb", r"openrouter",
        ],
    },
    "stakeholder": {
        "label": "Stakeholder & Communication",
        "description": "Communication, presentation, stakeholder management",
        "keywords": [
            r"communication", r"stakeholder", r"presentation", r"present",
            r"cross-functional", r"cross functional", r"technical and non-",
            r"technical and non-technical", r"technical and business",
            r"senior management", r"management", r"stakeholders",
        ],
    },
    "governance": {
        "label": "Governance & Risk",
        "description": "Compliance, risk assessment, ITSM governance",
        "keywords": [
            r"compliance", r"risk", r"risk assessment", r"safe", r"governance",
            r"governance", r"audit", r"control", r"policy", r"regulatory",
        ],
    },
    "education": {
        "label": "Education & Certification",
        "description": "Degree, certification, formal training",
        "keywords": [
            r"degree", r"master", r"bachelor", r"university", r"technical",
            r"software engineering", r"economic informatics", r"certification",
            r"aws", r"azure", r"cloud practitioner", r"ai practitioner",
            r"quantic", r"cluj-napoca",
        ],
    },
    "culture": {
        "label": "Culture & Mindset",
        "description": "Soft skills, structured mindset, ownership, proactivity",
        "keywords": [
            r"structured", r"analytical", r"proactive", r"ownership",
            r"take ownership", r"manage multiple", r"priorities", r"prioritiz",
            r"structured, analytical", r"work effectively", r"team", r"collaborat",
            r"communication", r"presentation",
        ],
    },
}

# Requirement types parsed from the posting, with keyword hints for each.
REQUIREMENT_TYPES = {
    "roadmap": {
        "keywords": [
            r"stability roadmap", r"change quality", r"resilience",
            r"operational risk", r"prevent incidents", r"reduce risk",
        ],
        "categories": ["operations", "governance"],
    },
    "monitoring": {
        "keywords": [
            r"monitor and analyze", r"infrastructure and service performance",
            r"identify trends", r"risks and potential issues",
            r"before they impact",
        ],
        "categories": ["operations", "data"],
    },
    "incident_change": {
        "keywords": [
            r"incident, problem and change management lifecycle",
            r"root cause analysis", r"preventive actions", r"coordinate",
        ],
        "categories": ["itsm", "operations"],
    },
    "data_analytics": {
        "keywords": [
            r"data analytics", r"patterns and improvement opportunities",
            r"kpi", r"build meaningful kpis", r"translate operational insights",
            r"concrete actions",
        ],
        "categories": ["data"],
    },
    "ai_automation": {
        "keywords": [
            r"ai and automation", r"improve monitoring", r"incident resolution",
            r"change delivery", r"service efficiency",
        ],
        "categories": ["automation"],
    },
    "continuous_improvement": {
        "keywords": [
            r"continuous service improvement", r"optimizing processes",
            r"reducing manual effort", r"drive continuous",
        ],
        "categories": ["operations", "automation"],
    },
    "project_management": {
        "keywords": [
            r"manage improvement initiatives end-to-end", r"scope, milestones",
            r"dependencies and stakeholders", r"successful delivery",
        ],
        "categories": ["stakeholder", "education"],
    },
    "communication": {
        "keywords": [
            r"communicate insights", r"service performance and improvement",
            r"technical and non-technical", r"technical and business",
            r"senior management",
        ],
        "categories": ["stakeholder"],
    },
    "degree_requirements": {
        "keywords": [
            r"degree in technology", r"experience in it operations",
            r"service management or process improvement",
        ],
        "categories": ["education"],
    },
    "itsm_governance": {
        "keywords": [
            r"incident and change management", r"incident coordination",
            r"change risk assessment", r"itsm governance",
        ],
        "categories": ["itsm", "governance"],
    },
    "data_skills": {
        "keywords": [
            r"data analytics skills", r"excel", r"power bi", r"sql",
            r"build kpis", r"actionable recommendations",
        ],
        "categories": ["data"],
    },
    "itil_certification": {
        "keywords": [
            r"itil 4 foundation", r"motivation to obtain it",
            r"it service management principles",
        ],
        "categories": ["education", "itsm"],
    },
    "project_coordination": {
        "keywords": [
            r"cross-functional projects", r"improvement initiatives",
            r"fast-paced", r"manage multiple priorities",
        ],
        "categories": ["culture", "stakeholder"],
    },
    "communication_stakeholder": {
        "keywords": [
            r"strong communication", r"presentation", r"stakeholder management",
            r"technical and business teams",
        ],
        "categories": ["stakeholder"],
    },
    "structured_analytical": {
        "keywords": [
            r"structured, analytical and proactive mind",
            r"manage multiple priorities",
        ],
        "categories": ["culture"],
    },
    "advantage_skills": {
        "keywords": [
            r"strong advantage", r"servicenow", r"ai or automation tools",
            r"observability/aiops", r"agile/scrum",
        ],
        "categories": ["automation"],
    },
}


def read_text(path: str) -> str:
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"File not found: {path}")
    return p.read_text(encoding="utf-8", errors="replace")


def extract_requirement_blocks(posting: str) -> list[dict]:
    """Split the posting's 'What you do' and 'What you bring' sections into
    individual requirements (one bullet-like sentence per requirement)."""
    blocks = []
    # Split into sections (blank-line separated)
    sections = re.split(r"\n\s*\n", posting)
    current_section = None
    in_target = False
    for section in sections:
        section = section.strip()
        if not section:
            continue
        section_match = re.match(
            r"^(What you do|What you bring|About Allianz Technology|To Recruitment Agencies).*$",
            section,
            re.IGNORECASE,
        )
        if section_match:
            current_section = section
            in_target = section_match.group(1) in ("What you do", "What you bring")
            continue
        # Only extract bullets from What you do / What you bring
        if in_target:
            # Within a target section, split on newlines to handle bullet lists
            # that are single-spaced (bullets separated by \n only, not blank lines).
            # Skip header-like and footer lines.
            for bullet in section.split("\n"):
                bullet = bullet.strip()
                if not bullet:
                    continue
                if re.match(r"^[A-Z][A-Z\s/&()-]{3,}$", bullet):
                    continue
                if re.match(r"^[A-Z][a-z]+ \d+.*", bullet):
                    continue
                if bullet.startswith(("Find us", "To Recruitment", "Share the", "Sign up", "I agree", "Privacy",
                                     "We Recommend", "Jobs in", "Full-Time", "Allianz logo", "Let's care",
                                     "Open Jobs", "Allianz Colleagues", "FAQ", "Allianz.com", "Inside Allianz",
                                     "Explore Allianz", "Who We Are", "Life at Allianz", "Your Benefits",
                                     "Find Your Place", "Allianz in the US", "Your Journey", "Job Fields",
                                     "Application Tips", "Legal", "Credits", "Privacy Notice", "Terms of Use",
                                     "Accessibility", "© Allianz")):
                    continue
                if bullet.startswith(("http", "www", "LinkedIn", "Hugging")):
                    continue
                blocks.append({"text": bullet, "section": current_section, "type": None, "categories": []})
    return blocks


def classify_requirement(block: dict) -> list[str]:
    """Classify a requirement block into one or more category keys."""
    text = block["text"].lower()
    categories = set()
    for key, schema in REQUIREMENT_TYPES.items():
        for pattern in schema["keywords"]:
            if re.search(pattern, text):
                categories.add(key)
                break
    if not categories:
        # Default to operations for anything IT-operations related
        categories.add("operations")
    return sorted(categories)


def find_evidence(foundation_path: str, categories: list[str]) -> dict:
    """Search foundation.md for evidence matching the given categories."""
    foundation_text = read_text(foundation_path).lower()
    found = {}
    for cat in categories:
        schema = CATEGORY_SCHEMAS.get(cat)
        if not schema:
            continue
        evidence = []
        for keyword in schema["keywords"]:
            if re.search(keyword, foundation_text):
                evidence.append(keyword)
        found[cat] = {
            "label": schema["label"],
            "evidence_found": evidence,
            "count": len(evidence),
        }
    return found


def classify_requirement_type(block: dict) -> str:
    """Classify a requirement block into a requirement type key."""
    text = block["text"].lower()
    for key, schema in REQUIREMENT_TYPES.items():
        for pattern in schema["keywords"]:
            if re.search(pattern, text):
                return key
    return "other"


def audit(posting_path: str, foundation_path: str) -> dict:
    posting = read_text(posting_path)
    blocks = extract_requirement_blocks(posting)
    if not blocks:
        # Fallback: treat the whole posting as one block
        blocks = [{"text": posting, "section": "unknown"}]

    report = {
        "posting": Path(posting_path).name,
        "foundation": Path(foundation_path).name,
        "requirement_count": len(blocks),
        "requirements": [],
        "summary": {
            "total": len(blocks),
            "matched": 0,
            "partial": 0,
            "gap": 0,
        },
    }

    for i, block in enumerate(blocks):
        req_type = classify_requirement_type(block)
        block["type"] = req_type
        categories = classify_requirement(block)
        block["categories"] = categories

        # Find evidence for each category
        evidence = find_evidence(foundation_path, categories)

        # Determine verdict
        total_cats = len(categories)
        cats_with_evidence = sum(
            1 for cat, info in evidence.items()
            if info["count"] > 0 and cat in categories
        )
        if total_cats == 0:
            verdict = "gap"
        elif cats_with_evidence == total_cats:
            verdict = "matched"
        else:
            verdict = "partial"

        # Build the requirement record
        requirement = {
            "id": i + 1,
            "text": block["text"],
            "section": block["section"],
            "type": req_type,
            "categories": categories,
            "verdict": verdict,
            "evidence": {
                cat: info for cat, info in evidence.items() if info["count"] > 0
            },
        }
        report["requirements"].append(requirement)

        # Update summary
        if verdict == "matched":
            report["summary"]["matched"] += 1
        elif verdict == "partial":
            report["summary"]["partial"] += 1
        else:
            report["summary"]["gap"] += 1

    return report


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Audit a job posting's requirements against verified CV evidence."
    )
    ap.add_argument("posting", help="Path to the posting text file (.txt)")
    ap.add_argument("foundation", help="Path to foundation.md (the verified master resume)")
    ap.add_argument("--output", help="Path to write the JSON report")
    ap.add_argument(
        "--report",
        action="store_true",
        help="Print a human-readable summary to stdout",
    )
    args = ap.parse_args()

    try:
        report = audit(args.posting, args.foundation)
    except Exception as error:
        print(f"role-fit-audit: {error}", file=sys.stderr)
        return 2

    if args.output:
        try:
            with open(args.output, "w", encoding="utf-8") as f:
                json.dump(report, f, ensure_ascii=False, indent=2)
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
        print()
        for req in report["requirements"]:
            print(f"[{req['id']}] ({req['verdict']}) [{', '.join(req['categories'])}]")
            print(f"    {req['text'][:100]}")
            if req["evidence"]:
                cats = ", ".join(
                    f"{cat}: {info['count']}e"
                    for cat, info in req["evidence"].items()
                )
                print(f"    evidence: {cats}")
        print()
        print("Verdict: ", end="")
        if summary["matched"] == summary["total"]:
            print("PASS")
        elif summary["gap"] > 0:
            print("REVIEW REQUIRED")
        else:
            print("PARTIAL")

    return 0 if report["summary"]["gap"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
