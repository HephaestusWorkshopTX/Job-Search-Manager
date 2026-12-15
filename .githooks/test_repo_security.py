#!/usr/bin/env python3
"""Repo security & PII test suite — canonical copy lives in the workspace at
Projects/.devin/tools/test_repo_security.py and is vendored into each repo at
.githooks/test_repo_security.py by setup-pii-guards.sh. Sync FROM canonical;
never fork per-repo.

Modes:
  (default)      Run the full unittest suite.
  --staged       Scan only staged diff lines (pre-commit hook use). Exit 1 on findings.
  --scan-all     Scan all tracked files only. Exit 1 on findings.

Stdlib only. Optional local blocklist: .pii-blocklist (gitignored) or
~/.config/pii-blocklist.txt — one literal phrase per line, case-insensitive
substring match (for private org names, machine aliases, etc).

Optional per-repo allowlist: .githooks/security-allowlist — one regex per
line; matching lines are exempt from file-content scanning. Use sparingly and
review in PRs — it is a hole by design.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

# ---------------------------------------------------------------- scanners

_SYNTHETIC_LOCAL = {
    "alex", "alex.rivera", "alice", "bob", "candidate", "demo", "example",
    "friend", "jane", "jane.doe", "john", "john.doe", "me", "mom", "noreply",
    "no-reply", "recruiter", "sender", "test", "user", "hiring", "team",
}
_SYNTHETIC_HANDLES = {
    "alex", "alexrivera", "alice", "bob", "demo", "example", "jane", "janedoe",
    "john", "johndoe", "test", "user", "x",
}

_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+?1[-.\s]?)?(?:\((\d{3})\)|(\d{3}))[-.\s](\d{3})[-.\s](\d{4})(?!\d)"
)
_TAILSCALE_IP_RE = re.compile(
    r"\b100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}\b"
)
_RFC1918_RE = re.compile(
    r"\b(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b"
)
# RFC 5737 documentation ranges are fine.
_DOC_IP_RE = re.compile(r"\b(?:192\.0\.2|198\.51\.100|203\.0\.113)\.\d{1,3}\b")
_TS_NET_RE = re.compile(r"\b[a-z0-9-]+\.[a-z0-9-]+\.ts\.net\b", re.IGNORECASE)
_PRIVATE_PATH_RE = re.compile(
    r"(?:/mnt/(?!c/?\b)[A-Za-z0-9_.-]+/"
    r"|/Users/(?!user\b|example\b)[A-Za-z0-9_.-]+/"
    r"|/home/(?!user\b|example\b|runner\b)[A-Za-z0-9_.-]+/)"
)
_CONSUMER_EMAIL_RE = re.compile(
    r"\b([A-Za-z0-9._%+-]+)@(gmail|yahoo|icloud|hotmail|outlook|protonmail|me)\.com\b",
    re.IGNORECASE,
)
_PERSONAL_URL_RE = re.compile(
    r"\b(?:linkedin\.com/in|linktr\.ee)/([A-Za-z0-9._-]+)", re.IGNORECASE
)
_PRIVKEY_RE = re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY")
# Well-known secret token shapes.
_SECRET_RES = [
    re.compile(r"\bghp_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bgho_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"\bAIza[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bAKIA[A-Z0-9]{16}\b"),
    re.compile(r"\byou-[A-Za-z0-9_-]{20,}\b"),
]
# password = "literal" style assignments with a real value (not placeholder/env).
_SECRET_ASSIGN_RE = re.compile(
    r"(?i)(?:password|passwd|secret|api[_-]?key|token)\s*[:=]\s*['\"]([^'\"\s,][^'\"]{7,})['\"]"
)
_SECRET_PLACEHOLDER_RE = re.compile(
    r"(?i)^(changeme|placeholder|example|test|dummy|fake|redacted|none|null|"
    r"your[-_ ].*|<.*>|\$\{.*\}|\$.*|x+"
    r"|[A-Z][A-Z0-9_]{5,}"                  # env-var names: EXPO_PUBLIC_KAVITA_PASSWORD
    r"|[a-z][a-z0-9]*(?:_[a-z0-9]+)+"       # snake_case identifiers: folio_google_books_api_key
    r"|(?:password|test|secret|token|key|demo|example|pass)[\w-]*"  # joke fixtures: password1
    r")$"
)

_SKIP_SUFFIXES = {
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".svg", ".pdf", ".docx", ".ttf",
    ".woff", ".woff2", ".db", ".pyc", ".pem", ".key", ".sqlite", ".sqlite3",
}
# Binary docs carry unscannable content — flagged by a dedicated test instead.
_BINARY_DOC_SUFFIXES = {".pdf", ".docx", ".xlsx", ".doc", ".pptx"}


def _load_blocklist() -> list[str]:
    terms: list[str] = []
    for path in (Path(".pii-blocklist"), Path.home() / ".config" / "pii-blocklist.txt"):
        if not path.is_file():
            continue
        for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if line and not line.startswith("#"):
                terms.append(line)
    return terms


def _load_allowlist() -> list[re.Pattern]:
    path = Path(".githooks/security-allowlist")
    if not path.is_file():
        return []
    out = []
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            out.append(re.compile(line))
    return out


def _scan_line(filepath: str, lineno: int, line: str, blocklist: list[str],
               allowlist: list[re.Pattern]) -> list[str]:
    if any(rx.search(line) for rx in allowlist):
        return []
    findings: list[str] = []

    for m in _PHONE_RE.finditer(line):
        area = m.group(1) or m.group(2)
        exch = m.group(3)
        if area == "555" or exch == "555":
            continue
        findings.append(f"{filepath}:{lineno}: non-555 phone number '{m.group(0)}'")

    for m in _TAILSCALE_IP_RE.finditer(line):
        if line[m.start(): m.end() + 3] == "100.64.0.0/10":
            continue
        findings.append(f"{filepath}:{lineno}: Tailscale/CGNAT IP '{m.group(0)}'")

    for m in _RFC1918_RE.finditer(line):
        findings.append(f"{filepath}:{lineno}: private LAN IP '{m.group(0)}'")

    for m in _TS_NET_RE.finditer(line):
        host = m.group(0).lower()
        # obvious documentation placeholders are fine
        if any(t in host for t in ("your-", "example", "<", "machine.", "hostname", "server")) and "frankenstein" not in host:
            continue
        findings.append(f"{filepath}:{lineno}: tailnet hostname '{m.group(0)}'")

    for m in _PRIVATE_PATH_RE.finditer(line):
        parts = [p2 for p2 in m.group(0).split("/") if p2]
        variable = parts[-1] if parts else ""
        if not re.search(r"[A-Za-z0-9]", variable):
            continue  # '/Users/.../' style placeholders
        findings.append(f"{filepath}:{lineno}: private host path '{m.group(0)}'")

    for m in _CONSUMER_EMAIL_RE.finditer(line):
        if m.group(1).lower() not in _SYNTHETIC_LOCAL:
            findings.append(f"{filepath}:{lineno}: consumer email '{m.group(0)}'")

    for m in _PERSONAL_URL_RE.finditer(line):
        handle = m.group(1).lower().rstrip(".,;)")
        if handle and handle not in _SYNTHETIC_HANDLES and not handle.startswith("<"):
            findings.append(f"{filepath}:{lineno}: personal profile URL '{m.group(0)}'")

    if _PRIVKEY_RE.search(line):
        findings.append(f"{filepath}:{lineno}: PEM private key material")

    for rx in _SECRET_RES:
        for m in rx.finditer(line):
            findings.append(f"{filepath}:{lineno}: secret-shaped token '{m.group(0)[:14]}…'")

    for m in _SECRET_ASSIGN_RE.finditer(line):
        if not _SECRET_PLACEHOLDER_RE.match(m.group(1)):
            findings.append(f"{filepath}:{lineno}: hardcoded credential assignment")

    low = line.lower()
    for term in blocklist:
        if term.lower() in low:
            findings.append(f"{filepath}:{lineno}: matched PII blocklist entry")

    return findings


def _should_skip(filepath: str) -> bool:
    name = Path(filepath).name
    if name in ("check-pii.py", "test_repo_security.py", "package-lock.json",
                "yarn.lock", "pnpm-lock.yaml"):
        return True
    return Path(filepath).suffix.lower() in _SKIP_SUFFIXES


def _git(*args: str) -> str:
    proc = subprocess.run(["git", *args], capture_output=True, text=True, check=False)
    return proc.stdout


def scan_text_lines(filepath: str, lines, blocklist, allowlist) -> list[str]:
    out: list[str] = []
    for lineno, line in enumerate(lines, start=1):
        out.extend(_scan_line(filepath, lineno, line, blocklist, allowlist))
    return out


def scan_all_tracked() -> list[str]:
    blocklist, allowlist = _load_blocklist(), _load_allowlist()
    files = [p for p in _git("ls-files", "-z").split("\0") if p]
    findings: list[str] = []
    for filepath in files:
        if _should_skip(filepath):
            continue
        path = Path(filepath)
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        findings.extend(scan_text_lines(filepath, text.splitlines(), blocklist, allowlist))
    return findings


def scan_staged() -> list[str]:
    blocklist, allowlist = _load_blocklist(), _load_allowlist()
    out = _git("-c", "core.quotepath=false", "diff", "--cached", "--unified=0", "--no-color")
    findings: list[str] = []
    current_file, current_line = "", 0
    for raw in out.splitlines():
        if raw.startswith("+++ b/"):
            current_file = raw[6:]
        elif raw.startswith("@@ "):
            m = re.search(r"\+(\d+)", raw)
            current_line = int(m.group(1)) if m else 0
        elif raw.startswith("+") and not raw.startswith("+++"):
            if current_file and not _should_skip(current_file):
                findings.extend(
                    _scan_line(current_file, current_line, raw[1:], blocklist, allowlist)
                )
            current_line += 1
    return findings


# ---------------------------------------------------------------- test suite

class RepoSecurityTests(unittest.TestCase):
    """Run in the repo root. CI-safe except where noted."""

    def test_tracked_files_have_no_pii_or_private_infra(self):
        findings = scan_all_tracked()
        self.assertEqual([], findings[:50], f"{len(findings)} finding(s)")

    def test_no_private_keys_or_certs_tracked(self):
        files = _git("ls-files").splitlines()
        bad = [f for f in files if re.search(r"(?i)(^|/)([^/]*\.)?(key|privkey|private)(\.pem)?$|\.(pem|key|p12|pfx)$", f)
               and "example" not in f.lower() and "test" not in f.lower()]
        self.assertEqual([], bad, "private key / cert files must not be committed — gitignore + regenerate locally")

    def test_no_env_or_runtime_files_tracked(self):
        files = _git("ls-files").splitlines()
        bad = []
        for f in files:
            name = Path(f).name.lower()
            if name in (".env",) or (name.startswith(".env.") and "example" not in name and "template" not in name):
                bad.append(f)
            elif re.search(r"\.(db|sqlite|sqlite3|db-journal)$", f):
                bad.append(f)
        self.assertEqual([], bad, "runtime/env files must be gitignored, never committed")

    def test_no_unscannable_binary_documents_tracked(self):
        """PDFs/docx/xlsx cannot be scanned for PII — they are a blind spot.
        Keep them out of repos unless explicitly allowlisted in the test."""
        files = _git("ls-files").splitlines()
        bad = [f for f in files
               if Path(f).suffix.lower() in _BINARY_DOC_SUFFIXES
               and not f.startswith(("docs/fixtures/", "tests/fixtures/", "backend/tests/fixtures/"))]
        self.assertEqual([], bad, "binary documents are unscannable — remove or move to an approved fixtures dir")

    def test_env_examples_use_placeholders_only(self):
        files = [f for f in _git("ls-files").splitlines()
                 if re.search(r"\.env\.example$|\.env\.template$|env\.example$", f)]
        violations = []
        for f in files:
            for lineno, raw in enumerate(Path(f).read_text().splitlines(), 1):
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, val = line.partition("=")
                val = val.strip().strip('"').strip("'")
                if not val:
                    continue
                if re.search(r"(?i)example|placeholder|your[-_ ]|<|changeme|xxx|^\$", val):
                    continue
                if re.fullmatch(r"(?i)(true|false|null|none|debug|info|warn|error|development|production|test)", val):
                    continue
                if re.fullmatch(r"[\d]{2,5}", val):  # plain ports ok
                    continue
                # Only flag values with sensitive shapes — enum-ish single
                # words (standalone, sqlite, debug) are legitimate examples.
                if val.startswith("/"):
                    continue  # filesystem paths are covered by the path rules, not token shape
                sensitive = (
                    _TAILSCALE_IP_RE.search(val) or _RFC1918_RE.search(val)
                    or _TS_NET_RE.search(val) or _PRIVATE_PATH_RE.search(val)
                    or re.search(r"[a-z0-9-]+\.(?:com|net|org|io|dev|co)\b", val, re.I)
                    or re.search(r"/(?:mnt|home|Users)/", val)
                    or re.fullmatch(r"[A-Za-z0-9+/=_-]{20,}", val)  # token-shaped
                )
                if not sensitive:
                    continue
                violations.append(f"{f}:{lineno}: {key.strip()} has a real-looking value")
        self.assertEqual([], violations[:20], ".env.example values must be placeholders")

    def test_gitignore_covers_sensitive_paths(self):
        gi = Path(".gitignore")
        self.assertTrue(gi.is_file(), ".gitignore missing")
        text = gi.read_text()
        missing = [pat for pat in (".env",) if not re.search(rf"^\s*{re.escape(pat)}\b", text, re.M)]
        self.assertEqual([], missing, ".gitignore must cover .env (and ideally data/, *.db, certs/)")

    def test_githooks_present(self):
        hook = Path(".githooks/pre-commit")
        self.assertTrue(hook.is_file(), ".githooks/pre-commit missing — run setup-pii-guards.sh")

    def test_hookspath_enabled_locally(self):
        if os.environ.get("CI"):
            self.skipTest("hooksPath is a local-clone property")
        out = _git("config", "core.hooksPath").strip()
        self.assertEqual(".githooks", out,
                         "pre-commit hook not enabled — run: git config core.hooksPath .githooks")

    def test_commit_messages_have_no_infra_leaks(self):
        """Commit messages are public too — scan them for infra/secret shapes."""
        log = _git("log", "-200", "--format=%s%n%b%x00")
        findings = []
        for entry in log.split("\0"):
            for line in entry.splitlines():
                if _TAILSCALE_IP_RE.search(line) or _TS_NET_RE.search(line) or _PRIVKEY_RE.search(line):
                    findings.append(line.strip()[:80])
                    break
        self.assertEqual([], findings[:10], "commit messages leak infra details")

    def test_no_executable_scripts_with_hardcoded_hosts(self):
        """Deploy/backup scripts often embed user@host — they must use env/args."""
        findings = []
        for f in _git("ls-files").splitlines():
            if not f.endswith((".sh", ".bash")):
                continue
            try:
                text = Path(f).read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for lineno, line in enumerate(text.splitlines(), 1):
                if re.search(r"\b(?:ssh|scp|rsync)\s+[^#]*[a-z]+@[a-z0-9.-]+", line) and "${" not in line and '"' not in line.split("@")[0]:
                    findings.append(f"{f}:{lineno}: hardcoded user@host in script")
                if _TAILSCALE_IP_RE.search(line) or _TS_NET_RE.search(line):
                    findings.append(f"{f}:{lineno}: hardcoded tailnet address in script")
        self.assertEqual([], findings[:10], "parameterize hosts via env vars or args")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--staged", action="store_true", help="scan staged diff only (pre-commit)")
    parser.add_argument("--scan-all", action="store_true", help="scan tracked files only")
    args, remainder = parser.parse_known_args()

    if args.staged or args.scan_all:
        findings = scan_staged() if args.staged else scan_all_tracked()
        if findings:
            print("Repo security scan findings:", file=sys.stderr)
            for f in findings[:60]:
                print(f"  - {f}", file=sys.stderr)
            return 1
        return 0

    unittest_args = [sys.argv[0], *remainder]
    result = unittest.TextTestRunner(verbosity=1).run(
        unittest.TestLoader().loadTestsFromTestCase(RepoSecurityTests)
    )
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
