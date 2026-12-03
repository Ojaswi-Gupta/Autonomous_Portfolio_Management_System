"""Validate commit messages against strict Yubi Challenge Git governance rules."""

from __future__ import annotations

import argparse
import re
import subprocess
import sys

FORBIDDEN_WORDS = {"phase", "stage", "step"}
BARE_CONVENTIONAL_PREFIX_RE = re.compile(
    r"^(feat|fix|chore|docs|test|refactor|revert)$",
    re.IGNORECASE,
)
COLON_CONVENTIONAL_PREFIX_RE = re.compile(
    r"^(feat|fix|chore|docs|test|refactor|build|ci|perf|style|revert)(\([^)]+\))?:",
    re.IGNORECASE,
)


def validate_commit_message(message: str) -> list[str]:
    """Return a list of rule violations for a single commit subject line."""
    errors: list[str] = []
    subject = message.strip().splitlines()[0] if message.strip() else ""
    if not subject:
        return ["Commit message is empty."]

    words = subject.split()
    if not (5 <= len(words) <= 6):
        errors.append(f"Expected 5 to 6 whitespace-delimited words, got {len(words)}: {subject!r}")

    if re.search(r"[0-9]", subject):
        errors.append(f"Digits (0-9) are forbidden in commit messages: {subject!r}")

    lowered_words = {re.sub(r"[^a-z]", "", w.lower()) for w in words}
    forbidden_found = sorted(FORBIDDEN_WORDS & lowered_words)
    if forbidden_found:
        errors.append(f"Forbidden workflow words {forbidden_found} found in: {subject!r}")

    first_word = words[0]
    if (
        BARE_CONVENTIONAL_PREFIX_RE.match(first_word)
        or COLON_CONVENTIONAL_PREFIX_RE.match(first_word)
        or ":" in first_word
    ):
        errors.append(f"Conventional commit prefix forbidden: {first_word!r} in {subject!r}")

    return errors


def audit_git_log() -> int:
    """Validate every commit subject in git log."""
    proc = subprocess.run(
        ["git", "log", "--format=%H %s"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        print("No git commits to audit or git log failed.", file=sys.stderr)
        return 1

    failures = 0
    for line in proc.stdout.strip().splitlines():
        if not line.strip():
            continue
        sha, _, subject = line.partition(" ")
        errs = validate_commit_message(subject)
        if errs:
            failures += 1
            print(f"[FAIL] {sha[:8]}: {subject}")
            for err in errs:
                print(f"  - {err}")
        else:
            print(f"[OK]   {sha[:8]}: {subject}")

    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate APMS commit message rules.")
    parser.add_argument("message", nargs="?", help="Commit message subject to validate.")
    parser.add_argument(
        "--audit-git-log",
        action="store_true",
        help="Audit all commits in the current repository history.",
    )
    args = parser.parse_args()

    if args.audit_git_log:
        return audit_git_log()

    if not args.message:
        parser.error("Provide a commit message or pass --audit-git-log.")

    errors = validate_commit_message(args.message)
    if errors:
        for err in errors:
            print(f"[FAIL] {err}", file=sys.stderr)
        return 1

    print(f"[OK] Valid commit message: {args.message.strip()!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
