"""Extract links from uploaded resumes and safely fetch structured context.

Supports embedded hyperlinks in .docx (XML relationships + headers/footers),
.pdf (URI annotations), Markdown links, and visible URLs / bare domains.
Fetches public web pages, link hubs (e.g. Linktree — with bounded 1-hop
follow into publications/projects), GitHub profiles, and linked PDFs while
enforcing SSRF checks on every request and redirect.
"""

from __future__ import annotations

import io
import ipaddress
import json
import logging
import re
import socket
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from html import unescape
from typing import Any
from urllib.parse import urljoin, urlparse, urlunparse

import httpx

from app.services.jobsources.htmltext import html_to_text

log = logging.getLogger(__name__)

_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
_TIMEOUT = 10.0
_MAX_BYTES = 2_000_000
_MAX_REDIRECTS = 5
_MAX_HUB_SUBLINKS = 8
_MAX_SNIPPET_CHARS = 500
_MAX_SUMMARY_CHARS = 1_600
_MAX_CONTEXT_CHARS = 4_000

_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")

# Sites that block unauthenticated scraping or require login — saved on the
# profile for reference, but skipped cleanly during enrichment.
_AUTH_WALLED_HOSTS = {
    "linkedin.com",
    "facebook.com",
    "fb.com",
    "instagram.com",
    "tiktok.com",
    "x.com",
    "twitter.com",
}

# Known bio/link-hub domains whose primary value is their outbound link list.
_LINK_HUB_HOSTS = {
    "linktr.ee",
    "beacons.ai",
    "bento.me",
    "bio.link",
    "carrd.co",
    "taplink.cc",
    "solo.to",
    "campsite.bio",
    "allmylinks.com",
    "lnk.bio",
    "linkin.bio",
    "hoo.be",
    "msha.ke",
}

# Scholarly / publication / portfolio domains prioritized when following hub links.
_HIGH_SIGNAL_HOSTS = (
    "doi.org",
    "pubmed.ncbi.nlm.nih.gov",
    "ncbi.nlm.nih.gov",
    "pmc.ncbi.nlm.nih.gov",
    "scholar.google.",
    "orcid.org",
    "arxiv.org",
    "biorxiv.org",
    "medrxiv.org",
    "researchgate.net",
    "nature.com",
    "sciencedirect.com",
    "springer.com",
    "wiley.com",
    "ieee.org",
    "plos.org",
    "frontiersin.org",
    "mdpi.com",
    "cell.com",
    "nejm.org",
    "jamanetwork.com",
    "thelancet.com",
    "github.com",
    "gitlab.com",
    "medium.com",
    "substack.com",
    "zenodo.org",
    "figshare.com",
    "osf.io",
)

_GITHUB_RESERVED = {
    "features",
    "enterprise",
    "topics",
    "collections",
    "trending",
    "events",
    "sponsors",
    "pricing",
    "login",
    "signup",
    "join",
    "about",
    "orgs",
    "settings",
    "notifications",
    "explore",
    "marketplace",
    "search",
}

# Boilerplate URL fragments inside bio/hub pages (legal, auth, platform CTAs).
_HUB_NOISE_PATH_RE = re.compile(
    r"/(?:s/|legal|privacy|terms|cookie|login|signup|register|pricing|help|"
    r"support|about|report|trust|blog|careers|app|download|marketplace)(?:/|$)",
    re.IGNORECASE,
)

_MD_LINK_RE = re.compile(r"\[([^\]]{1,120})\]\((https?://[^)\s]+)\)")
_FULL_URL_RE = re.compile(r"(?<![(\w])https?://[^\s<>\"'()]+", re.IGNORECASE)
_BARE_DOMAIN_RE = re.compile(
    r"(?<![@\w/.-])"
    r"(?:www\.)?"
    r"([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    r"(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*"
    r"\.(?:com|org|edu|gov|net|io|dev|me|co|ee|so|ai|app|bio|page|info|uk|ca))"
    r"(/[^\s<>\"'()|•·,;]*)?",
    re.IGNORECASE,
)
_EMAIL_BEFORE_RE = re.compile(r"[\w.+-]+@$")
_TRAILING_PUNCT = ".,;:!?)]}>'\""

_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_META_TAG_RE = re.compile(r"<meta\b[^>]+>", re.IGNORECASE)
_ATTR_RE = re.compile(
    r'([a-zA-Z_:][-a-zA-Z0-9_:.]*)\s*=\s*(?:"([^"]*)"|\'([^\']*)\'|([^\s>]+))'
)
_NEXT_DATA_RE = re.compile(
    r'<script[^>]+id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>',
    re.IGNORECASE | re.DOTALL,
)
_ANCHOR_RE = re.compile(
    r'<a\b[^>]*href\s*=\s*(?:"([^"]+)"|\'([^\']+)\')[^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)
_TAG_STRIP_RE = re.compile(r"<[^>]+>")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _base_host(host: str) -> str:
    h = (host or "").lower().strip(".")
    if h.startswith("www."):
        h = h[4:]
    return h


def _is_auth_walled(url: str) -> bool:
    host = _base_host(urlparse(url).hostname or "")
    return any(host == d or host.endswith("." + d) for d in _AUTH_WALLED_HOSTS)


def _is_link_hub(url: str) -> bool:
    host = _base_host(urlparse(url).hostname or "")
    return any(host == d or host.endswith("." + d) for d in _LINK_HUB_HOSTS)


def _is_linkedin_profile(url: str) -> bool:
    parsed = urlparse(url)
    host = _base_host(parsed.hostname or "")
    return (host == "linkedin.com" or host.endswith(".linkedin.com")) and (
        "/in/" in parsed.path.lower() or parsed.path.strip("/") == ""
    )


def _is_high_signal_url(url: str) -> bool:
    host = _base_host(urlparse(url).hostname or "")
    return any(h in host for h in _HIGH_SIGNAL_HOSTS) or url.lower().endswith(".pdf")


def normalize_url(raw: str) -> str | None:
    """Clean and canonicalize an HTTP(S) URL. Returns None if invalid/non-web."""
    s = (raw or "").strip().rstrip(_TRAILING_PUNCT)
    if not s:
        return None
    low = s.lower()
    if low.startswith(("mailto:", "tel:", "javascript:", "data:", "#")):
        return None
    if not low.startswith(("http://", "https://")):
        s = "https://" + s
    try:
        parsed = urlparse(s)
    except ValueError:
        return None
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return None
    host = parsed.hostname.lower()
    if "." not in host or host in ("localhost", "example.com", "example.org"):
        if host == "localhost" or "." not in host:
            return None
    # Drop fragments and normalize scheme/host casing; preserve path & query.
    netloc = host
    if parsed.port and not (
        (parsed.scheme == "http" and parsed.port == 80)
        or (parsed.scheme == "https" and parsed.port == 443)
    ):
        netloc = f"{host}:{parsed.port}"
    path = parsed.path or ""
    if path == "/":
        path = ""
    return urlunparse((parsed.scheme, netloc, path, "", parsed.query, ""))


def _url_key(url: str) -> str:
    """Deduplication key ignoring scheme and leading www. + trailing slash."""
    parsed = urlparse(url)
    host = _base_host(parsed.hostname or "")
    path = parsed.path.rstrip("/")
    query = f"?{parsed.query}" if parsed.query else ""
    return f"{host}{path}{query}".lower()


def _default_label(url: str) -> str:
    host = _base_host(urlparse(url).hostname or "")
    mapping = {
        "linkedin.com": "LinkedIn",
        "linktr.ee": "Linktree",
        "github.com": "GitHub",
        "gitlab.com": "GitLab",
        "orcid.org": "ORCID",
        "scholar.google.com": "Google Scholar",
        "researchgate.net": "ResearchGate",
        "pubmed.ncbi.nlm.nih.gov": "PubMed",
        "beacons.ai": "Beacons",
        "bento.me": "Bento",
        "carrd.co": "Portfolio",
        "medium.com": "Medium",
        "substack.com": "Substack",
    }
    if host in mapping:
        return mapping[host]
    for domain, label in mapping.items():
        if host.endswith("." + domain):
            return label
    return host or url


def _clean_label(raw_label: str | None, url: str) -> str:
    label = " ".join((raw_label or "").split()).strip(" -|•·:")
    if not label or len(label) < 2:
        return _default_label(url)
    # If the anchor text is just the raw URL itself, use the prettier default label.
    if _url_key(normalize_url(label) or "") == _url_key(url):
        return _default_label(url)
    return label[:80]


# ─── Multi-format link extraction ─────────────────────────────────────


def _extract_docx_links(data: bytes) -> list[dict[str, str]]:
    """Extract embedded external hyperlinks + anchor text from a .docx zip."""
    found: list[dict[str, str]] = []
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        return found

    with archive:
        names = set(archive.namelist())
        xml_parts = [
            n
            for n in names
            if n == "word/document.xml"
            or (n.startswith("word/header") and n.endswith(".xml"))
            or (n.startswith("word/footer") and n.endswith(".xml"))
        ]
        for part in sorted(xml_parts):
            base = part.rsplit("/", 1)[-1]
            rels_path = f"word/_rels/{base}.rels"
            if rels_path not in names:
                continue
            rid_to_url: dict[str, str] = {}
            try:
                rels_root = ET.fromstring(archive.read(rels_path))
            except ET.ParseError:
                continue
            for rel in rels_root:
                rel_type = rel.attrib.get("Type", "")
                target = rel.attrib.get("Target", "")
                rid = rel.attrib.get("Id", "")
                if rid and target and rel_type.endswith("/hyperlink"):
                    norm = normalize_url(target)
                    if norm:
                        rid_to_url[rid] = norm
            if not rid_to_url:
                continue

            # Match <w:hyperlink r:id="..."> anchor text when available.
            seen_rids: set[str] = set()
            try:
                doc_root = ET.fromstring(archive.read(part))
                for elem in doc_root.iter():
                    if not elem.tag.endswith("}hyperlink"):
                        continue
                    rid = next(
                        (v for k, v in elem.attrib.items() if k.endswith("}id") or k == "id"),
                        "",
                    )
                    if rid not in rid_to_url:
                        continue
                    seen_rids.add(rid)
                    anchor = "".join(
                        t.text or "" for t in elem.iter() if t.tag.endswith("}t")
                    )
                    url = rid_to_url[rid]
                    found.append({"url": url, "label": _clean_label(anchor, url)})
            except ET.ParseError:
                pass

            # Any remaining hyperlink rels without an explicit <w:hyperlink> anchor.
            for rid, url in rid_to_url.items():
                if rid not in seen_rids:
                    found.append({"url": url, "label": _default_label(url)})
    return found


def _extract_pdf_links(data: bytes) -> list[dict[str, str]]:
    """Extract URI annotations from PDF pages via pypdf."""
    found: list[dict[str, str]] = []
    try:
        from pypdf import PdfReader
    except ImportError:
        return found
    try:
        reader = PdfReader(io.BytesIO(data))
    except Exception:
        return found
    for page in reader.pages:
        annots = page.get("/Annots") or []
        for ref in annots:
            try:
                annot = ref.get_object()
                action = annot.get("/A")
                if action is None:
                    continue
                action_obj = action.get_object() if hasattr(action, "get_object") else action
                uri = action_obj.get("/URI")
                if uri:
                    norm = normalize_url(str(uri))
                    if norm:
                        found.append({"url": norm, "label": _default_label(norm)})
            except Exception:
                continue
    return found


def extract_links_from_text(text: str | None) -> list[dict[str, str]]:
    """Extract Markdown links, full URLs, and bare domains from plain text."""
    if not text:
        return []
    found: list[dict[str, str]] = []
    seen: set[str] = set()

    def _add(raw_url: str, label: str | None = None) -> None:
        norm = normalize_url(raw_url)
        if not norm:
            return
        key = _url_key(norm)
        if key in seen:
            return
        seen.add(key)
        found.append({"url": norm, "label": _clean_label(label, norm)})

    for m in _MD_LINK_RE.finditer(text):
        _add(m.group(2), m.group(1))
    for m in _FULL_URL_RE.finditer(text):
        _add(m.group(0))
    for m in _BARE_DOMAIN_RE.finditer(text):
        start = m.start()
        prefix = text[max(0, start - 40) : start]
        if _EMAIL_BEFORE_RE.search(prefix):
            continue
        domain = m.group(1)
        path = m.group(2) or ""
        # Require either a path (e.g. linktr.ee/user, github.com/user) or a
        # known web/portfolio prefix like www. so stray prose like "node.js"
        # or "v2.com" isn't misread as a link.
        if not path and not m.group(0).lower().startswith("www."):
            continue
        _add(m.group(0))
    return found


def extract_resume_links(
    filename: str | None,
    data: bytes | None,
    text: str | None,
) -> list[dict[str, str]]:
    """Extract deduplicated web links from a resume file and its plain text.

    Embedded hyperlinks (.docx rels / .pdf annotations) come first because
    they preserve hidden destination URLs behind labels like "Publications".
    """
    candidates: list[dict[str, str]] = []
    ext = filename.rsplit(".", 1)[-1].lower() if filename and "." in filename else ""
    if data:
        if ext == "docx":
            candidates.extend(_extract_docx_links(data))
        elif ext == "pdf":
            candidates.extend(_extract_pdf_links(data))
    candidates.extend(extract_links_from_text(text))

    deduped: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in candidates:
        url = normalize_url(item.get("url", ""))
        if not url:
            continue
        key = _url_key(url)
        if key in seen:
            continue
        seen.add(key)
        deduped.append({"url": url, "label": _clean_label(item.get("label"), url)})
    return deduped


# ─── SSRF-safe HTTP fetcher ───────────────────────────────────────────


def _is_disallowed_ip(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return True
    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        return True
    if isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT_NET:
        return True
    return False


def validate_public_url(url: str) -> str:
    """Validate URL scheme and ensure DNS resolves only to public IPs.

    Raises ValueError on unsafe/private/unresolvable URLs.
    """
    norm = normalize_url(url)
    if not norm:
        raise ValueError("Invalid URL")
    parsed = urlparse(norm)
    host = parsed.hostname or ""
    if not host:
        raise ValueError("Missing hostname")
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ValueError(f"Could not resolve host '{host}'") from exc
    if not infos:
        raise ValueError(f"No DNS records for '{host}'")
    for info in infos:
        ip_str = info[4][0]
        if _is_disallowed_ip(ip_str):
            raise ValueError(f"Blocked non-public address for '{host}'")
    return norm


def _safe_get(
    url: str,
    *,
    accept: str = "text/html,application/xhtml+xml,application/pdf;q=0.9,*/*;q=0.8",
) -> tuple[str, str, bytes]:
    """Fetch a public URL with redirect validation and a strict byte cap.

    Returns (final_url, content_type, body_bytes).
    """
    current = validate_public_url(url)
    headers = {"User-Agent": _UA, "Accept": accept}
    with httpx.Client(headers=headers, timeout=_TIMEOUT, follow_redirects=False) as client:
        for _ in range(_MAX_REDIRECTS + 1):
            with client.stream("GET", current) as resp:
                if resp.status_code in (301, 302, 303, 307, 308):
                    location = resp.headers.get("location")
                    if not location:
                        raise ValueError(f"Redirect without Location ({resp.status_code})")
                    current = validate_public_url(urljoin(current, location))
                    continue
                resp.raise_for_status()
                ctype = (resp.headers.get("content-type") or "").lower()
                chunks: list[bytes] = []
                total = 0
                for chunk in resp.iter_bytes():
                    total += len(chunk)
                    if total > _MAX_BYTES:
                        chunks.append(chunk[: _MAX_BYTES - (total - len(chunk))])
                        break
                    chunks.append(chunk)
                return current, ctype, b"".join(chunks)
    raise ValueError("Too many redirects")


# ─── HTML / citation / link-hub / PDF / GitHub extractors ─────────────


def _parse_html_meta(html: str) -> dict[str, list[str]]:
    """Parse <meta> tags into a lowercase key -> values dictionary."""
    meta: dict[str, list[str]] = {}
    for m in _META_TAG_RE.finditer(html):
        attrs: dict[str, str] = {}
        for am in _ATTR_RE.finditer(m.group(0)):
            key = am.group(1).lower()
            val = am.group(2) if am.group(2) is not None else (
                am.group(3) if am.group(3) is not None else (am.group(4) or "")
            )
            attrs[key] = unescape(val).strip()
        name = (attrs.get("name") or attrs.get("property") or "").lower()
        content = attrs.get("content") or ""
        if name and content:
            meta.setdefault(name, []).append(content)
    return meta


def _html_title(html: str, meta: dict[str, list[str]]) -> str:
    for key in ("citation_title", "og:title", "dc.title", "twitter:title"):
        if meta.get(key):
            return " ".join(meta[key][0].split())[:180]
    m = _TITLE_RE.search(html)
    if m:
        return " ".join(unescape(_TAG_STRIP_RE.sub("", m.group(1))).split())[:180]
    return ""


def _citation_summary(meta: dict[str, list[str]]) -> str | None:
    """Build a crisp bibliographic line if scholarly citation_* meta tags exist."""
    title = (meta.get("citation_title") or [""])[0].strip()
    if not title:
        return None
    journal = (
        meta.get("citation_journal_title")
        or meta.get("citation_conference_title")
        or meta.get("citation_publisher")
        or [""]
    )[0].strip()
    date = (
        meta.get("citation_publication_date")
        or meta.get("citation_date")
        or meta.get("citation_online_date")
        or [""]
    )[0].strip()
    year = date[:4] if len(date) >= 4 and date[:4].isdigit() else date
    doi = (meta.get("citation_doi") or [""])[0].strip()
    desc = (
        meta.get("citation_abstract")
        or meta.get("description")
        or meta.get("og:description")
        or [""]
    )[0].strip()

    parts = [f"Publication: {title}"]
    venue = ", ".join(p for p in (journal, year) if p)
    if venue:
        parts.append(f"({venue})")
    if doi:
        parts.append(f"DOI: {doi}")
    line = " ".join(parts)
    if desc and desc.lower() != title.lower():
        clean_desc = " ".join(desc.split())[:300]
        line = f"{line} — {clean_desc}"
    return line


def _extract_next_data_links(html: str, page_url: str) -> list[dict[str, str]]:
    """Extract {title, url} items from Next.js __NEXT_DATA__ hydration JSON
    (used by Linktree and similar bio-link platforms)."""
    m = _NEXT_DATA_RE.search(html)
    if not m:
        return []
    try:
        payload = json.loads(m.group(1))
    except json.JSONDecodeError:
        return []

    found: list[dict[str, str]] = []
    seen: set[str] = set()
    page_host = _base_host(urlparse(page_url).hostname or "")

    def _walk(node: Any) -> None:
        if isinstance(node, dict):
            raw_url = node.get("url") or node.get("href")
            raw_title = node.get("title") or node.get("label") or node.get("name")
            if isinstance(raw_url, str) and isinstance(raw_title, str) and raw_url.strip():
                norm = normalize_url(raw_url)
                if norm:
                    target_host = _base_host(urlparse(norm).hostname or "")
                    if target_host != page_host and not _HUB_NOISE_PATH_RE.search(urlparse(norm).path):
                        key = _url_key(norm)
                        if key not in seen:
                            seen.add(key)
                            found.append({"url": norm, "label": _clean_label(raw_title, norm)})
            for val in node.values():
                if isinstance(val, (dict, list)):
                    _walk(val)
        elif isinstance(node, list):
            for item in node:
                if isinstance(item, (dict, list)):
                    _walk(item)

    _walk(payload)
    return found


def _extract_anchor_links(html: str, page_url: str) -> list[dict[str, str]]:
    """Extract meaningful external <a href> links from an HTML page."""
    found: list[dict[str, str]] = []
    seen: set[str] = set()
    page_host = _base_host(urlparse(page_url).hostname or "")
    for m in _ANCHOR_RE.finditer(html):
        href = unescape(m.group(1) or m.group(2) or "").strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        resolved = normalize_url(urljoin(page_url, href))
        if not resolved:
            continue
        target_host = _base_host(urlparse(resolved).hostname or "")
        if target_host == page_host:
            continue
        if _HUB_NOISE_PATH_RE.search(urlparse(resolved).path):
            continue
        text = " ".join(unescape(_TAG_STRIP_RE.sub(" ", m.group(3))).split())
        if not text or len(text) < 2:
            continue
        key = _url_key(resolved)
        if key in seen:
            continue
        seen.add(key)
        found.append({"url": resolved, "label": _clean_label(text, resolved)})
    return found


def _extract_pdf_snippet(data: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError:
        return ""
    try:
        reader = PdfReader(io.BytesIO(data))
        pages = [p.extract_text() or "" for p in reader.pages[:2]]
        text = " ".join(" ".join(pages).split())
        return text[:_MAX_SNIPPET_CHARS]
    except Exception:
        return ""


def _fetch_github_profile(url: str) -> dict[str, Any] | None:
    """Fetch public profile bio + top repositories for a GitHub user URL."""
    parsed = urlparse(url)
    host = _base_host(parsed.hostname or "")
    if host != "github.com":
        return None
    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) != 1 or parts[0].lower() in _GITHUB_RESERVED:
        return None
    username = parts[0]
    try:
        _, _, u_body = _safe_get(
            f"https://api.github.com/users/{username}",
            accept="application/vnd.github+json",
        )
        user_data = json.loads(u_body.decode("utf-8", errors="replace"))
        _, _, r_body = _safe_get(
            f"https://api.github.com/users/{username}/repos?sort=updated&per_page=8",
            accept="application/vnd.github+json",
        )
        repos_data = json.loads(r_body.decode("utf-8", errors="replace"))
    except Exception as exc:
        log.info("GitHub API fetch fell back to HTML for %s: %s", username, exc)
        return None

    if not isinstance(repos_data, list):
        return None
    bio = str(user_data.get("bio") or "").strip() if isinstance(user_data, dict) else ""
    name = str(user_data.get("name") or username).strip() if isinstance(user_data, dict) else username
    sublinks: list[dict[str, Any]] = []
    lines: list[str] = []
    if bio:
        lines.append(bio)
    for repo in repos_data:
        if not isinstance(repo, dict) or repo.get("fork"):
            continue
        rname = str(repo.get("name") or "").strip()
        rurl = str(repo.get("html_url") or "").strip()
        rdesc = str(repo.get("description") or "").strip()
        lang = str(repo.get("language") or "").strip()
        if not rname:
            continue
        meta_bits = ", ".join(b for b in (lang, rdesc) if b)
        snippet = f"{rname}: {meta_bits}" if meta_bits else rname
        lines.append(f"- {snippet}")
        if rurl:
            sublinks.append(
                {
                    "url": rurl,
                    "label": rname,
                    "title": rname,
                    "snippet": meta_bits[:300],
                    "status": "done",
                }
            )
    return {
        "title": f"{name} (GitHub)",
        "summary": "\n".join(lines)[:_MAX_SUMMARY_CHARS],
        "sublinks": sublinks[:_MAX_HUB_SUBLINKS],
    }


def _fetch_single_page(url: str) -> tuple[str, str, str]:
    """Fetch a leaf page (HTML or PDF) and return (title, snippet, final_url)."""
    final_url, ctype, body = _safe_get(url)
    if "application/pdf" in ctype or final_url.lower().endswith(".pdf"):
        snippet = _extract_pdf_snippet(body)
        return "", snippet, final_url
    html = body.decode("utf-8", errors="replace")
    meta = _parse_html_meta(html)
    title = _html_title(html, meta)
    citation = _citation_summary(meta)
    if citation:
        return title, citation[:_MAX_SNIPPET_CHARS], final_url
    desc = (meta.get("description") or meta.get("og:description") or [""])[0].strip()
    body_text = " ".join(html_to_text(html).split())
    if desc and len(desc) >= 40:
        snippet = desc
    elif body_text:
        snippet = body_text
    else:
        snippet = title
    return title, " ".join(snippet.split())[:_MAX_SNIPPET_CHARS], final_url


def fetch_link_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """Fetch and enrich a single link dict. Never raises; records status/error."""
    out = dict(entry)
    url = normalize_url(str(out.get("url") or ""))
    if not url:
        out["status"] = "error"
        out["error"] = "Invalid URL"
        return out
    out["url"] = url
    out["label"] = _clean_label(out.get("label"), url)

    if _is_auth_walled(url):
        out["status"] = "skipped"
        out["error"] = None
        out["title"] = out.get("title") or out["label"]
        out.setdefault("summary", "")
        out["note"] = "Sign-in required — saved on profile, skipped during fetch"
        out["fetched_at"] = _now_iso()
        return out

    # GitHub user profile shortcut for crisp repository context.
    gh = _fetch_github_profile(url)
    if gh is not None:
        out["status"] = "done"
        out["error"] = None
        out["title"] = gh["title"]
        if not out.get("user_edited"):
            out["summary"] = gh["summary"]
        out["sublinks"] = gh["sublinks"]
        out["fetched_at"] = _now_iso()
        return out

    try:
        final_url, ctype, body = _safe_get(url)
    except Exception as exc:
        out["status"] = "error"
        out["error"] = str(exc)[:240]
        out["fetched_at"] = _now_iso()
        return out

    if "application/pdf" in ctype or final_url.lower().endswith(".pdf"):
        snippet = _extract_pdf_snippet(body)
        out["status"] = "done" if snippet else "error"
        out["error"] = None if snippet else "Could not extract text from PDF"
        out["title"] = out.get("label") or "PDF Document"
        if not out.get("user_edited"):
            out["summary"] = snippet
        out["sublinks"] = []
        out["fetched_at"] = _now_iso()
        return out

    html = body.decode("utf-8", errors="replace")
    meta = _parse_html_meta(html)
    title = _html_title(html, meta) or out["label"]
    out["title"] = title

    # Check for link-hub structure (Linktree __NEXT_DATA__ or external link list).
    hub_links = _extract_next_data_links(html, final_url)
    if not hub_links and _is_link_hub(final_url):
        hub_links = _extract_anchor_links(html, final_url)

    if hub_links:
        # Prioritize scholarly/publication/portfolio links, skip auth-walled social sites.
        ordered = sorted(
            hub_links,
            key=lambda item: (
                0 if _is_high_signal_url(item["url"]) else 1,
                1 if _is_auth_walled(item["url"]) else 0,
            ),
        )
        sublinks: list[dict[str, Any]] = []
        summary_lines: list[str] = []
        desc = (meta.get("description") or meta.get("og:description") or [""])[0].strip()
        if desc and "linktree" not in desc.lower():
            summary_lines.append(" ".join(desc.split())[:240])

        followed = 0
        for sub in ordered:
            s_url = sub["url"]
            s_label = sub["label"]
            if _is_auth_walled(s_url):
                sublinks.append(
                    {
                        "url": s_url,
                        "label": s_label,
                        "title": s_label,
                        "snippet": "",
                        "status": "skipped",
                    }
                )
                continue
            if followed < _MAX_HUB_SUBLINKS:
                followed += 1
                try:
                    s_title, s_snippet, _ = _fetch_single_page(s_url)
                    sublinks.append(
                        {
                            "url": s_url,
                            "label": s_label,
                            "title": s_title or s_label,
                            "snippet": s_snippet,
                            "status": "done",
                        }
                    )
                    detail = s_snippet or s_title or s_label
                    if s_label.lower() not in detail.lower():
                        summary_lines.append(f"- {s_label}: {detail}")
                    else:
                        summary_lines.append(f"- {detail}")
                except Exception as exc:
                    log.info("Sublink fetch failed for %s: %s", s_url, exc)
                    sublinks.append(
                        {
                            "url": s_url,
                            "label": s_label,
                            "title": s_label,
                            "snippet": "",
                            "status": "error",
                        }
                    )
                    summary_lines.append(f"- {s_label} ({s_url})")
            else:
                sublinks.append(
                    {
                        "url": s_url,
                        "label": s_label,
                        "title": s_label,
                        "snippet": "",
                        "status": "pending",
                    }
                )
                summary_lines.append(f"- {s_label} ({s_url})")

        out["status"] = "done"
        out["error"] = None
        out["sublinks"] = sublinks
        if not out.get("user_edited"):
            out["summary"] = "\n".join(summary_lines)[:_MAX_SUMMARY_CHARS]
        out["fetched_at"] = _now_iso()
        return out

    # Standard web page (personal portfolio, publication page, ORCID, etc.)
    citation = _citation_summary(meta)
    desc = (meta.get("description") or meta.get("og:description") or [""])[0].strip()
    body_text = " ".join(html_to_text(html).split())
    if citation:
        summary = citation
    elif desc and body_text and desc[:40].lower() not in body_text[:120].lower():
        summary = f"{desc}\n{body_text}"
    else:
        summary = desc or body_text
    summary = summary.strip()[:_MAX_SUMMARY_CHARS]

    out["status"] = "done" if summary else "error"
    out["error"] = None if summary else "Page returned no readable text"
    out["sublinks"] = []
    if not out.get("user_edited") and summary:
        out["summary"] = summary
    out["fetched_at"] = _now_iso()
    return out


# ─── Profile merge & downstream context formatting ────────────────────


def merge_resume_links(
    existing: list[dict[str, Any]] | None,
    extracted: list[dict[str, str]],
    extra_urls: list[tuple[str, str]] | None = None,
) -> list[dict[str, Any]]:
    """Merge newly extracted links into existing profile links.

    Preserves user preferences (`enabled`, custom `summary` when `user_edited`),
    previously fetched content for unchanged URLs, and manually added links.
    """
    by_key: dict[str, dict[str, Any]] = {}
    order: list[str] = []

    for item in existing or []:
        if not isinstance(item, dict) or not item.get("url"):
            continue
        norm = normalize_url(str(item["url"]))
        if not norm:
            continue
        key = _url_key(norm)
        copy = dict(item)
        copy["url"] = norm
        by_key[key] = copy
        if key not in order:
            order.append(key)

    def _upsert(url: str, label: str, source: str) -> None:
        norm = normalize_url(url)
        if not norm:
            return
        key = _url_key(norm)
        if key in by_key:
            # Refresh label only if current label was a bare domain fallback.
            cur = by_key[key]
            if not cur.get("label"):
                cur["label"] = _clean_label(label, norm)
            return
        by_key[key] = {
            "url": norm,
            "label": _clean_label(label, norm),
            "source": source,
            "enabled": True,
            "status": "skipped" if _is_auth_walled(norm) else "pending",
            "title": None,
            "summary": "",
            "sublinks": [],
            "fetched_at": None,
            "error": None,
            "note": (
                "Sign-in required — saved on profile, skipped during fetch"
                if _is_auth_walled(norm)
                else None
            ),
            "user_edited": False,
        }
        order.append(key)

    for item in extracted:
        _upsert(item.get("url", ""), item.get("label", ""), "resume")
    for raw_url, label in extra_urls or []:
        if raw_url and raw_url.strip():
            _upsert(raw_url, label, "profile")

    return [by_key[k] for k in order]


def populate_profile_urls(profile: Any, links: list[dict[str, Any]]) -> bool:
    """Fill empty linkedin_url / portfolio_url fields on UserProfile from links.

    Never overwrites values the user already entered. Returns True if changed.
    """
    changed = False
    for item in links:
        url = str(item.get("url") or "").strip()
        if not url:
            continue
        if _is_linkedin_profile(url):
            if not (profile.linkedin_url or "").strip():
                profile.linkedin_url = url
                changed = True
        else:
            if not (profile.portfolio_url or "").strip():
                # Prefer link hubs (Linktree, etc.) first, then any portfolio/code link.
                if _is_link_hub(url):
                    profile.portfolio_url = url
                    changed = True
    if not (profile.portfolio_url or "").strip():
        for item in links:
            url = str(item.get("url") or "").strip()
            if url and not _is_linkedin_profile(url):
                profile.portfolio_url = url
                changed = True
                break
    return changed


def format_linked_context(profile: Any, max_chars: int = _MAX_CONTEXT_CHARS) -> str:
    """Render enabled fetched link summaries into a concise prompt/scoring block.

    Returns "" when no enabled links have usable extracted context.
    """
    links = getattr(profile, "resume_links", None) or []
    sections: list[str] = []
    for item in links:
        if not isinstance(item, dict) or not item.get("enabled", True):
            continue
        summary = str(item.get("summary") or "").strip()
        if not summary:
            continue
        label = str(item.get("label") or item.get("title") or item.get("url") or "Link").strip()
        url = str(item.get("url") or "").strip()
        header = f"{label} ({url}):" if url else f"{label}:"
        sections.append(f"{header}\n{summary}")
    if not sections:
        return ""
    joined = "\n\n".join(sections)
    if len(joined) > max_chars:
        joined = joined[: max_chars - 1].rstrip() + "…"
    return joined
