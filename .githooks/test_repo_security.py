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
from functools import lru_cache
from pathlib import Path

# ---------------------------------------------------------------- scanners

# Canonical synthetic/demo markers: a match co-occurring with any of these
# is fixture or documentation context, not a live leak. Convention for ALL
# replacement text and fixture naming: use words from this list so synthetic
# data self-identifies everywhere (tree, history, tests, docs).
# Deliberately absent: 'test' — test files are exactly where real fixture
# leaks happen; marking them synthetic would blind the scanner.
_SYNTHETIC_MARKERS = (
    "example", "sample", "demo", "dummy", "placeholder", "mock", "fake",
    "synthetic", "fixture",
)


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


def _fuzzy_ci_regex(term: str) -> str:
    """Case-insensitive blocklist body: alphanumeric characters must appear in
    order, while separators may appear, change, or vanish between them."""
    return "[^a-zA-Z0-9]?".join(
        re.escape(ch) for ch in term.strip() if ch.isalnum()
    )


@lru_cache(maxsize=256)
def _blocklist_pattern(term: str) -> re.Pattern:
    """Compile one owner-local blocklist term as a bounded token pattern.
    The term itself is never embedded in shared tooling or reported back."""
    body = _fuzzy_ci_regex(term)
    if not body:
        return re.compile(r"a^")  # can never match: start-of-string after a literal
    return re.compile(
        rf"(?<![A-Za-z0-9]){body}(?![A-Za-z0-9])",
        re.IGNORECASE,
    )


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
        # Only explicit synthetic/placeholder markers are safe. Ordinary
        # infrastructure words such as "server" or "hostname" are not proof
        # that a host is fictional.
        if (
            any(marker in host for marker in _SYNTHETIC_MARKERS)
            or "your-" in host
            or "<" in host
        ):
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

    # Canonical detection is by data class (keys, IPs, emails, paths,
    # secrets) so the suite protects anyone. Owner-local blocklists are a
    # supplemental inverse layer for private identifiers that cannot be
    # derived structurally; terms live only in never-committed local files
    # and are never printed in findings.
    for term in blocklist:
        if _blocklist_pattern(term).search(line):
            findings.append(f"{filepath}:{lineno}: local PII blocklist entry")
            break

    return findings


def _should_skip(filepath: str) -> bool:
    name = Path(filepath).name
    if name in ("package-lock.json", "yarn.lock", "pnpm-lock.yaml"):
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

    def test_local_blocklist_matches_separator_and_case_variants(self):
        """Owner-local blocklist terms are supplemental inverse controls: match
        structural separator/case variants without embedding any real term here."""
        findings = _scan_line(
            "sample.txt",
            1,
            "Contact SAMPLE_HANDLE before syncing sample-handle fixtures.",
            ["sample-handle"],
            [],
        )
        self.assertTrue(
            any("local PII blocklist" in finding for finding in findings),
            "configured local blocklist terms must be enforced",
        )

    def test_local_blocklist_does_not_match_inside_larger_tokens(self):
        findings = _scan_line(
            "sample.txt",
            1,
            "xsample-handlex and sample-handlex must not token-match.",
            ["sample-handle"],
            [],
        )
        self.assertEqual([], findings)

    def test_punctuation_only_blocklist_term_never_matches(self):
        findings = _scan_line(
            "sample.txt",
            1,
            "ordinary text with separators --- and punctuation",
            ["---"],
            [],
        )
        self.assertEqual([], findings)

    def test_tailnet_server_word_is_not_a_synthetic_marker(self):
        """A real-looking host containing the ordinary word 'server' is still
        private infrastructure; only explicit synthetic markers are safe."""
        findings = _scan_line(
            "sample.txt",
            1,
            "ssh alpha-server.tailnet" + ".ts.net",
            [],
            [],
        )
        self.assertTrue(
            any("tailnet hostname" in finding for finding in findings),
            "ordinary infrastructure words must not exempt tailnet hosts",
        )

    def test_explicitly_marked_tailnet_hostname_is_synthetic(self):
        findings = _scan_line(
            "sample.txt",
            1,
            "ssh host.example.tailnet.ts.net",
            [],
            [],
        )
        self.assertEqual([], findings)

    def test_security_scanner_files_are_not_scan_exempt(self):
        self.assertFalse(_should_skip(".githooks/test_repo_security.py"))
        self.assertFalse(_should_skip(".githooks/check-pii.py"))

    def test_generic_hostname_words_are_not_synthetic_markers(self):
        self.assertFalse(_is_synthetic_shape("ssh hostname.ts.net"))
        self.assertFalse(_is_synthetic_shape("ssh username.ts.net"))

    def test_executable_script_guard_is_discovered(self):
        self.assertTrue(
            callable(
                getattr(
                    RepoSecurityTests,
                    "test_no_executable_scripts_with_hardcoded_hosts",
                    None,
                )
            ),
            "script-host guard must be a unittest method, not nested dead code",
        )

    def test_scanner_source_has_no_configured_private_identifiers(self):
        """Shared enforcement tooling must not embed the private identities it
        is meant to quarantine. The exact terms are never printed."""
        source = Path(__file__).read_text(encoding="utf-8", errors="ignore").lower()
        count = sum(
            1
            for term in _load_blocklist()
            if term.lower() and term.lower() in source
        )
        self.assertEqual(
            0,
            count,
            "scanner source embeds locally blocklisted private identifier(s)",
        )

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


    def test_git_history_has_no_sensitive_classes(self):
        """Reachable history must not carry sensitive data classes in any blob.

        Scrubbing the working tree does not reach history: every commit that
        added or removed a sensitive blob still serves it to anyone who
        clones. Verification scanning only HEAD misses this — a merge can
        even re-anchor pre-scrub lineage as a second parent and silently
        re-publish everything.

        Detection is by data class (tailnet/LAN IPs, ts.net hosts, private
        keys, consumer emails, user-home paths) — never person-specific
        keywords — so the suite protects any project and any author.
        Remediation is history surgery (git filter-repo plus severing
        contaminated merge parents), never another commit on top.
        """
        if not _git("rev-list", "--all", "--count").strip().isdigit():
            self.skipTest("not a git repository")
        # POSIX-ERE shapes (valid as Python regex too) mirroring the line
        # scanner's classes. Pickaxe finds candidate commits cheaply; only
        # those commits' diffs are scanned in detail.
        class_patterns = {
            "tailnet IP": r"100\.(6[4-9]|[789][0-9]|1[01][0-9]|12[0-7])\.[0-9]{1,3}\.[0-9]{1,3}",
            "tailnet hostname": r"[a-z0-9-]+\.[a-z0-9-]+\.ts\.net",
            "PEM private key": r"BEGIN [A-Z ]*PRIVATE KEY",
            "user-home path": r"/(Users|home)/[a-zA-Z0-9_.-]+/",
        }
        allowlist = _load_allowlist()
        findings = []
        blocklist: list = []  # detection is class-based; no keyword lists
        for label, rx in class_patterns.items():
            candidates = [c.strip() for c in
                          _git("log", "--all", "--pickaxe-regex", f"-S{rx}",
                               "--format=%H").splitlines() if c.strip()][:40]
            for commit in candidates:
                diff = _git("show", "--format=", "--unified=0", commit)
                current_file, lineno = "", 0
                for line in diff.splitlines():
                    if line.startswith("+++ b/"):
                        current_file = line[6:]
                    elif line.startswith("@@ "):
                        mm = re.search(r"\+(\d+)", line)
                        lineno = int(mm.group(1)) if mm else 0
                    elif line.startswith(("+", "-")) and not line.startswith(("+++", "---")):
                        if not current_file or _should_skip(current_file):
                            continue
                        content = line[1:]
                        if any(a.search(content) for a in allowlist):
                            continue
                        if _is_synthetic_shape(content):
                            continue
                        # judgment unified with the working-tree scanner: same
                        # classes, same placeholder logic, no divergent reimplementation
                        for hit in _scan_line(current_file, lineno, content, blocklist, allowlist):
                            if hit not in findings and len(findings) < 10:
                                findings.append(f"{hit} (at {commit[:8]})")
                        lineno += 1
        self.assertEqual([], findings[:10],
                         "sensitive data reachable in git history — needs filter-repo surgery, not a scrub commit")


def _is_synthetic_shape(line: str) -> bool:
    """Documentation/test placeholders are not leaks: RFC 5737 IPs, example
    domains, obvious placeholder hosts and paths."""
    low = line.lower()
    # A synthetic marker anywhere on the line marks fixture/documentation
    # context — real infrastructure references do not co-occur with them.
    if any(m in low for m in _SYNTHETIC_MARKERS):
        return True
    return any(t in low for t in (
        "192.0.2.", "198.51.100.", "203.0.113.",  # RFC 5737 TEST-NET
        "100.64.0.0/10",                            # the CGNAT range spec itself
        "your-", "<user", "<host",
        "/users/user", "/home/user",
    ))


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
