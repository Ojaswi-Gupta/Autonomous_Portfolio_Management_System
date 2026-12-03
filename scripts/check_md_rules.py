"""Validate repository Markdown artifacts and strict <=800-word SUBMISSION.md schema."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

REQUIRED_SUBMISSION_SECTIONS = [
    "1. Problem Definition",
    "2. Solution Approach with usecase",
    "3. User Interface Design",
    "4. System Architecture & Technical Approach",
    "5. Invariants, Concurrency & Edge Conditions",
    "6. Empirical Benchmarks & Performance Metrics",
    "7. Trade-Off Analysis & Scalability Limits",
    "8. AI Assistance Audit Log (Mandatory)",
]

REQUIRED_HEADER_PREFIXES = [
    "Submission Header: Problem 5 – Autonomous Portfolio Management System",
    "Candidate Name: Ojaswi Gupta",
    "Institution & Roll Identifier: Vellore Institute of Technology, Amaravati |",
    "GitHub Repository Link:",
    "Target Commit Hash:",
]

PLACEHOLDER_PATTERNS = [
    "[ROLL_NUMBER]",
    "[PENDING_COMMIT_SHA]",
    "[EXACT_7_TO_40_CHAR_SHA]",
    "[ASK_ME_OR_KEEP_PLACEHOLDER_UNTIL_PROVIDED]",
]


def count_words(text: str) -> int:
    """Count whitespace-delimited words in a Markdown file."""
    return len(text.split())


def validate_submission(mode: str) -> list[str]:
    """Validate SUBMISSION.md structure, word limit, and placeholders."""
    errors: list[str] = []
    sub_path = ROOT / "SUBMISSION.md"
    if not sub_path.exists():
        return ["Missing required file: SUBMISSION.md"]

    text = sub_path.read_text(encoding="utf-8")
    if not text.strip():
        return ["SUBMISSION.md is empty."]

    for prefix in REQUIRED_HEADER_PREFIXES:
        if prefix not in text:
            errors.append(f"SUBMISSION.md missing header prefix: {prefix!r}")

    for section in REQUIRED_SUBMISSION_SECTIONS:
        if section not in text:
            errors.append(f"SUBMISSION.md missing required section: {section!r}")

    words = count_words(text)
    if words > 800:
        errors.append(f"SUBMISSION.md exceeds 800-word hard limit ({words} words).")

    if mode == "final":
        for token in PLACEHOLDER_PATTERNS:
            if token in text:
                errors.append(f"SUBMISSION.md still contains unresolved placeholder {token!r}")
        hash_match = re.search(r"Target Commit Hash:\s*`?([0-9a-f]{7,40})`?", text)
        if not hash_match:
            errors.append(
                "SUBMISSION.md Target Commit Hash must be a valid 7-40 char lowercase hex SHA."
            )

    return errors


def validate_required_docs(mode: str) -> list[str]:
    """Verify presence and non-empty content of required Markdown documentation."""
    errors: list[str] = []
    if mode == "draft":
        required = ["README.md", "SUBMISSION.md", "AI_AUDIT_LOG.md"]
    else:
        required = [
            "README.md",
            "SUBMISSION.md",
            "ARCHITECTURE.md",
            "COMPLIANCE.md",
            "RUNBOOK.md",
            "AI_AUDIT_LOG.md",
        ]

    for filename in required:
        path = ROOT / filename
        if not path.exists():
            errors.append(f"Missing required documentation file: {filename}")
        elif not path.read_text(encoding="utf-8").strip():
            errors.append(f"Documentation file is empty: {filename}")

    if mode in {"strict-except-submission", "final"}:
        readme_text = (ROOT / "README.md").read_text(encoding="utf-8")
        if "make run" not in readme_text or "docker compose" not in readme_text:
            errors.append("README.md must document one-command `make run` and `docker compose`.")

    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate APMS Markdown rules.")
    parser.add_argument(
        "--mode",
        choices=["draft", "strict-except-submission", "final"],
        default="draft",
        help="Validation strictness mode.",
    )
    args = parser.parse_args()

    errors = validate_required_docs(args.mode) + validate_submission(args.mode)
    sub_words = (
        count_words((ROOT / "SUBMISSION.md").read_text(encoding="utf-8"))
        if (ROOT / "SUBMISSION.md").exists()
        else 0
    )

    if errors:
        for err in errors:
            print(f"[FAIL] {err}", file=sys.stderr)
        print(f"SUBMISSION.md word count: {sub_words}/800", file=sys.stderr)
        return 1

    print(
        f"[OK] Markdown validation passed (mode={args.mode}, SUBMISSION.md={sub_words}/800 words)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
