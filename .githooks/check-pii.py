#!/usr/bin/env python3
"""Scan staged changes (--staged) or tracked files (--all) for PII and private
infrastructure leaks before they reach a commit or PR.

Zero third-party dependencies (Python 3 stdlib only). Also honors an optional
gitignored local blocklist at `.pii-blocklist` or `~/.config/pii-blocklist.txt`
(one literal phrase per line, `#` comments ignored) so real personal identifiers
can be blocked without ever committing the blocklist itself.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

# Synthetic local-parts allowed on consumer email domains in test fixtures.
_SYNTHETIC_LOCAL = {
    "alex",
    "alex.rivera",
    "alice",
    "bob",
    "candidate",
    "demo",
    "example",
    "friend",
    "jane",
    "jane.doe",
    "john",
    "john.doe",
    "me",
    "mom",
    "noreply",
    "no-reply",
    "recruiter",
    "sender",
    "test",
    "user",
}

_SYNTHETIC_HANDLES = {
    "alex",
    "alexrivera",
    "alice",
    "bob",
    "demo",
    "example",
    "jane",
    "janedoe",
    "john",
    "johndoe",
    "test",
    "user",
    "x",
}

_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+?1[-.\s]?)?(?:\((\d{3})\)|(\d{3}))[-.\s](\d{3})[-.\s](\d{4})(?!\d)"
)
_TAILSCALE_IP_RE = re.compile(
    r"\b100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}\b"
)
_PRIVATE_PATH_RE = re.compile(
    r"(?:/mnt/[A-Za-z0-9_.-]+/"
    r"|/Users/(?!user\b|example\b)[A-Za-z0-9_.-]+/"
    r"|/home/(?!user\b|example\b|runner\b)[A-Za-z0-9_.-]+/)"
)
_CONSUMER_EMAIL_RE = re.compile(
    r"\b([A-Za-z0-9._%+-]+)@(gmail|yahoo|icloud|hotmail|outlook|protonmail|me)\.com\b",
    re.IGNORECASE,
)
_PERSONAL_URL_RE = re.compile(
    r"\b(?:linkedin\.com/in|linktr\.ee)/([A-Za-z0-9._-]+)",
    re.IGNORECASE,
)

# Files skipped when scanning the full repo (lockfiles, binaries, this script).
_SKIP_PATHS = {
    ".githooks/check-pii.py",
    "frontend/package-lock.json",
}
_SKIP_SUFFIXES = {
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".svg", ".pdf", ".docx", ".ttf",
    ".woff", ".woff2", ".db", ".pyc",
}


def _load_blocklist() -> list[str]:
    terms: list[str] = []
    for path in (
        Path(".pii-blocklist"),
        Path.home() / ".config" / "pii-blocklist.txt",
    ):
        if not path.is_file():
            continue
        for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if line and not line.startswith("#"):
                terms.append(line)
    return terms


def _scan_line(
    filepath: str, lineno: int, line: str, blocklist: list[str]
) -> list[str]:
    findings: list[str] = []

    for m in _PHONE_RE.finditer(line):
        area = m.group(1) or m.group(2)
        exch = m.group(3)
        if area == "555" or exch == "555":
            continue
        findings.append(
            f"{filepath}:{lineno}: non-555 phone number '{m.group(0)}' "
            "(use 555-01xx in fixtures)"
        )

    for m in _TAILSCALE_IP_RE.finditer(line):
        # Allow RFC 6598 CIDR documentation literal (100.64.0.0/10).
        if line[m.start() : m.end() + 3] == "100.64.0.0/10":
            continue
        findings.append(
            f"{filepath}:{lineno}: Tailscale/CGNAT IP '{m.group(0)}' "
            "(keep private IPs out of git)"
        )

    for m in _PRIVATE_PATH_RE.finditer(line):
        findings.append(
            f"{filepath}:{lineno}: private host path '{m.group(0)}'"
        )

    for m in _CONSUMER_EMAIL_RE.finditer(line):
        local = m.group(1).lower()
        if local not in _SYNTHETIC_LOCAL:
            findings.append(
                f"{filepath}:{lineno}: consumer email '{m.group(0)}' "
                "(use @example.com in fixtures)"
            )

    for m in _PERSONAL_URL_RE.finditer(line):
        handle = m.group(1).lower().rstrip(".,;)")
        if handle and handle not in _SYNTHETIC_HANDLES and not handle.startswith("<"):
            findings.append(
                f"{filepath}:{lineno}: personal profile URL '{m.group(0)}' "
                "(use a synthetic handle like alexrivera)"
            )

    low = line.lower()
    for term in blocklist:
        if term.lower() in low:
            findings.append(
                f"{filepath}:{lineno}: matched local PII blocklist entry"
            )

    return findings


def _should_skip(filepath: str) -> bool:
    if filepath in _SKIP_PATHS:
        return True
    return Path(filepath).suffix.lower() in _SKIP_SUFFIXES


def scan_staged(blocklist: list[str]) -> list[str]:
    proc = subprocess.run(
        [
            "git",
            "-c",
            "core.quotepath=false",
            "diff",
            "--cached",
            "--unified=0",
            "--no-color",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    findings: list[str] = []
    current_file = ""
    current_line = 0
    for raw in proc.stdout.splitlines():
        if raw.startswith("+++ b/"):
            current_file = raw[6:]
        elif raw.startswith("@@ "):
            m = re.search(r"\+(\d+)", raw)
            current_line = int(m.group(1)) if m else 0
        elif raw.startswith("+") and not raw.startswith("+++"):
            if current_file and not _should_skip(current_file):
                findings.extend(
                    _scan_line(current_file, current_line, raw[1:], blocklist)
                )
            current_line += 1
    return findings


def scan_all(blocklist: list[str]) -> list[str]:
    proc = subprocess.run(
        ["git", "ls-files", "-z"],
        capture_output=True,
        text=True,
        check=True,
    )
    findings: list[str] = []
    for filepath in (p for p in proc.stdout.split("\0") if p):
        if _should_skip(filepath):
            continue
        path = Path(filepath)
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            findings.extend(_scan_line(filepath, lineno, line, blocklist))
    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description="Check for PII leaks.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--staged", action="store_true", help="Scan staged git diff")
    group.add_argument("--all", action="store_true", help="Scan all tracked files")
    args = parser.parse_args()

    blocklist = _load_blocklist()
    findings = scan_staged(blocklist) if args.staged else scan_all(blocklist)
    if findings:
        print("PII / private-info check failed:", file=sys.stderr)
        for item in findings:
            print(f"  - {item}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
