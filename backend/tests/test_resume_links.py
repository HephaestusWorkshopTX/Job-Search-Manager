"""Tests for resume link extraction, SSRF-safe fetching, profile sync, and
downstream prompt/scoring integration."""

from __future__ import annotations

import io
import json
import zipfile
from unittest.mock import patch

import pytest

from app.models import UserProfile
from app.services import resume_links as svc
from app.services.ai.prompts import render_prompt
from app.services.resume import augment_resume_text


def _make_docx_with_links() -> bytes:
    """Build a minimal valid .docx containing an embedded body hyperlink,
    a header hyperlink, and a bare domain in plain text."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            "<w:body>"
            "<w:p><w:r><w:t>Alex Rivera</w:t></w:r></w:p>"
            '<w:p><w:hyperlink r:id="rIdLinktree"><w:r><w:t>Publications &amp; Links</w:t></w:r></w:hyperlink></w:p>'
            "<w:p><w:r><w:t>Contact: alex@example.com | github.com/alexrivera</w:t></w:r></w:p>"
            "</w:body></w:document>",
        )
        zf.writestr(
            "word/_rels/document.xml.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rIdLinktree" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" '
            'Target="https://linktr.ee/alexrivera" TargetMode="External"/>'
            '<Relationship Id="rIdMail" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" '
            'Target="mailto:alex@example.com" TargetMode="External"/>'
            "</Relationships>",
        )
        zf.writestr(
            "word/header1.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:hdr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<w:p><w:hyperlink r:id="rIdLi"><w:r><w:t>LinkedIn</w:t></w:r></w:hyperlink></w:p>'
            "</w:hdr>",
        )
        zf.writestr(
            "word/_rels/header1.xml.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rIdLi" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" '
            'Target="https://www.linkedin.com/in/alexrivera" TargetMode="External"/>'
            "</Relationships>",
        )
    return buf.getvalue()


def test_extract_docx_embedded_and_text_links():
    data = _make_docx_with_links()
    text = "Alex Rivera\nPublications & Links\nContact: alex@example.com | github.com/alexrivera"
    links = svc.extract_resume_links("AlexRivera_Resume.docx", data, text)

    urls = {item["url"]: item["label"] for item in links}
    assert urls["https://linktr.ee/alexrivera"] == "Publications & Links"
    assert urls["https://www.linkedin.com/in/alexrivera"] == "LinkedIn"
    assert urls["https://github.com/alexrivera"] == "GitHub"
    # mailto: and bare email addresses must never be extracted as web links.
    assert not any("alex@example.com" in u for u in urls)


def test_extract_markdown_and_bare_domains_ignores_emails():
    text = (
        "Email me at person@domain.org or see [My Papers](https://orcid.org/0000-0001-2345-6789)\n"
        "Also linktr.ee/alexrivera and www.alexrivera.dev."
    )
    links = svc.extract_links_from_text(text)
    by_url = {item["url"]: item["label"] for item in links}
    assert by_url["https://orcid.org/0000-0001-2345-6789"] == "My Papers"
    assert by_url["https://linktr.ee/alexrivera"] == "Linktree"
    assert by_url["https://www.alexrivera.dev"] == "alexrivera.dev"
    assert all("domain.org" not in u for u in by_url)


@pytest.mark.parametrize(
    "octets",
    [
        (127, 0, 0, 1),
        (10, 0, 0, 5),
        (169, 254, 169, 254),
        (100, 64, 0, 1),
        (192, 168, 1, 20),
    ],
)
def test_validate_public_url_blocks_private_and_cgnat_ips(octets):
    resolved_ip = ".".join(str(o) for o in octets)
    bad_url = f"http://internal.example.test/{octets[0]}"
    fake_addr = [(2, 1, 6, "", (resolved_ip, 80))]
    with patch("app.services.resume_links.socket.getaddrinfo", return_value=fake_addr):
        with pytest.raises(ValueError):
            svc.validate_public_url(bad_url)


def test_fetch_linktree_follows_publication_citation_and_skips_auth_wall():
    next_data = {
        "props": {
            "pageProps": {
                "links": [
                    {
                        "title": "Clinical Validation of Portable Diagnostics",
                        "url": "https://pubmed.ncbi.nlm.nih.gov/99999999/",
                    },
                    {
                        "title": "LinkedIn Profile",
                        "url": "https://www.linkedin.com/in/alexrivera",
                    },
                ]
            }
        }
    }
    linktree_html = (
        "<html><head><title>Alex Rivera | Linktree</title></head><body>"
        f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(next_data)}</script>'
        "</body></html>"
    ).encode("utf-8")

    pubmed_html = (
        "<html><head>"
        '<meta name="citation_title" content="Clinical Validation of Portable Diagnostics" />'
        '<meta name="citation_journal_title" content="Journal of Biomedical Systems" />'
        '<meta name="citation_publication_date" content="2024-05-12" />'
        '<meta name="citation_doi" content="10.1000/jbs.2024.01" />'
        '<meta name="description" content="Multi-site validation across 400 clinical samples." />'
        "</head><body><p>Abstract text.</p></body></html>"
    ).encode("utf-8")

    def fake_safe_get(url: str, **_kwargs):
        if "linktr.ee" in url:
            return url, "text/html; charset=utf-8", linktree_html
        if "pubmed.ncbi.nlm.nih.gov" in url:
            return url, "text/html; charset=utf-8", pubmed_html
        raise AssertionError(f"Unexpected fetch: {url}")

    with patch("app.services.resume_links._safe_get", side_effect=fake_safe_get):
        enriched = svc.fetch_link_entry(
            {"url": "https://linktr.ee/alexrivera", "label": "Publications", "enabled": True}
        )

    assert enriched["status"] == "done"
    assert "Journal of Biomedical Systems, 2024" in enriched["summary"]
    assert "10.1000/jbs.2024.01" in enriched["summary"]
    assert len(enriched["sublinks"]) == 2
    by_host = {s["url"]: s["status"] for s in enriched["sublinks"]}
    assert by_host["https://pubmed.ncbi.nlm.nih.gov/99999999/"] == "done"
    assert by_host["https://www.linkedin.com/in/alexrivera"] == "skipped"


def test_format_linked_context_and_augment_resume_text():
    profile = UserProfile(
        email="alex@example.com",
        resume_links=[
            {
                "url": "https://linktr.ee/alexrivera",
                "label": "Publications",
                "enabled": True,
                "summary": "- Publication: Portable Diagnostics (JBS, 2024)",
            },
            {
                "url": "https://disabled.example.org/blog",
                "label": "Personal Blog",
                "enabled": False,
                "summary": "Should not appear when disabled",
            },
        ],
    )
    ctx = svc.format_linked_context(profile)
    assert "Portable Diagnostics (JBS, 2024)" in ctx
    assert "Should not appear" not in ctx

    augmented = augment_resume_text(
        "Systems Engineer with Python experience.",
        work_authorization="US citizen",
        confirmed_skills=["FDA 21 CFR Part 11"],
        linked_context=ctx,
    )
    assert "Linked profiles & publications" in augmented
    assert "Portable Diagnostics (JBS, 2024)" in augmented


def test_prompts_render_with_linked_context():
    ctx = "Publications (https://linktr.ee/alexrivera):\n- Portable Diagnostics (JBS, 2024)"
    plan = render_prompt(
        "tailored-plan",
        job_description="JD",
        resume_text="Resume",
        linked_context=ctx,
        gaps_json="[]",
        do_not_claim="(none)",
    )
    assert "Portable Diagnostics (JBS, 2024)" in plan

    letter = render_prompt(
        "cover-letter",
        role="PM",
        company="Sample Health",
        today="December 18, 2026",
        voice_profile="Direct",
        style_rules="(none)",
        do_not_claim="(none)",
        match_context="(none)",
        job_description="JD",
        resume_text="Resume",
        linked_context=ctx,
        style_references="(none)",
        length_limit="one page",
    )
    assert "Portable Diagnostics (JBS, 2024)" in letter


def test_profile_resume_upload_auto_extracts_saves_and_manages_links(client):
    docx_bytes = _make_docx_with_links()

    def fake_fetch(entry: dict) -> dict:
        out = dict(entry)
        if "linkedin.com" in out["url"]:
            out["status"] = "skipped"
            out["summary"] = ""
            return out
        out["status"] = "done"
        out["title"] = f"Title for {out['label']}"
        out["summary"] = f"Extracted publications from {out['url']}"
        out["sublinks"] = []
        return out

    with patch("app.services.resume_links.fetch_link_entry", side_effect=fake_fetch):
        resp = client.post(
            "/api/profile/resume",
            files={
                "file": (
                    "AlexRivera_Resume.docx",
                    docx_bytes,
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
        )
    assert resp.status_code == 200
    body = resp.json()
    # Auto-populated empty contact URL fields on Profile!
    assert body["linkedin_url"] == "https://www.linkedin.com/in/alexrivera"
    assert body["portfolio_url"] == "https://linktr.ee/alexrivera"

    # Background task already ran inside TestClient — verify fetched summaries persisted!
    profile = client.get("/api/profile").json()
    by_url = {item["url"]: item for item in profile["resume_links"]}
    assert by_url["https://linktr.ee/alexrivera"]["status"] == "done"
    assert "Extracted publications" in by_url["https://linktr.ee/alexrivera"]["summary"]
    assert by_url["https://www.linkedin.com/in/alexrivera"]["status"] == "skipped"
    assert by_url["https://github.com/alexrivera"]["status"] == "done"

    # Toggle enabled + edit summary via PATCH /api/profile/links
    patched = client.patch(
        "/api/profile/links",
        json={
            "url": "https://linktr.ee/alexrivera",
            "enabled": False,
            "summary": "Custom curated publication summary",
        },
    )
    assert patched.status_code == 200
    patched_link = next(
        x for x in patched.json()["resume_links"] if x["url"] == "https://linktr.ee/alexrivera"
    )
    assert patched_link["enabled"] is False
    assert patched_link["summary"] == "Custom curated publication summary"
    assert patched_link["user_edited"] is True

    # Add a manual link & delete it
    with patch("app.services.resume_links.fetch_link_entry", side_effect=fake_fetch):
        added = client.post(
            "/api/profile/links",
            json={"url": "https://orcid.org/0000-0001-2345-6789", "label": "ORCID"},
        )
    assert added.status_code == 200
    assert any(
        x["url"] == "https://orcid.org/0000-0001-2345-6789"
        for x in added.json()["resume_links"]
    )

    deleted = client.delete(
        "/api/profile/links",
        params={"url": "https://orcid.org/0000-0001-2345-6789"},
    )
    assert deleted.status_code == 200
    assert all(
        x["url"] != "https://orcid.org/0000-0001-2345-6789"
        for x in deleted.json()["resume_links"]
    )
