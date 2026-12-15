"""Formatting analysis + normalization for the uploaded .docx master
resume.

Deterministic, no LLM: paragraphs are classified into roles (header,
section heading, bullet, body) reusing resume_docx's detectors, then
compared within each role. Inconsistencies become findings with
concrete paragraph-level fixes — "these lines should use Heading 1",
"these manual bullets should be List Bullet", "this body text drifted
to 11pt". normalize() applies the chosen fixes and returns the docx.
"""

from __future__ import annotations

import io
import re
from collections import Counter
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

from app.services import resume_docx

_MANUAL_BULLET_RE = re.compile(r"^\s*[-*•]\s+")

# A run-format signature shared by this many body paragraphs is an
# intentional sub-style (e.g. teal accent job headers), not drift.
_VARIANT_MIN = 3


def _role_at(index: int, first_heading: int, para) -> str:
    if index < first_heading:
        return "header"
    if resume_docx._is_heading_paragraph(para):
        return "heading"
    if resume_docx._is_bullet_paragraph(para):
        return "bullet"
    if _MANUAL_BULLET_RE.match(para.text):
        return "manual_bullet"
    return "body"


def _para_signature(para) -> tuple | None:
    """Effective run-level format of a paragraph's first formatted run:
    (size_pt, font_name, color_hex). None = fully inherited.

    Bold is deliberately excluded: partial bold is structural emphasis
    (bold labels, job titles), fully-bold paragraphs are already
    filtered out of the body set, and neither fix type can reconcile a
    bold-only difference — including it produced unfixable findings."""
    for run in para.runs:
        if not run.text.strip():
            continue
        font = run.font
        size = font.size.pt if font.size else None
        name = font.name
        try:
            color = font.color.rgb
        except Exception:  # theme colors etc. — treat as unset
            color = None
        if size or name or color:
            return (size, name, str(color) if color else None)
    return None


def _style_sig(para) -> str:
    return resume_docx._style_name(para) or "(none)"


def _dominant(counter: Counter):
    return counter.most_common(1)[0][0] if counter else None


def _style_finding(role: str, label: str, paras: list, doc) -> dict | None:
    """Group paragraphs by style name; if >1 style is used, suggest the
    dominant one for the outliers."""
    by_style: dict[str, list[int]] = {}
    for i in paras:
        by_style.setdefault(_style_sig(doc.paragraphs[i]), []).append(i)
    if len(by_style) < 2:
        return None
    counts = Counter({s: len(v) for s, v in by_style.items()})
    dominant = _dominant(counts)
    outliers = [i for s, v in by_style.items() if s != dominant for i in v]
    others = ", ".join(
        f"'{s}' ({len(v)})" for s, v in sorted(
            by_style.items(), key=lambda kv: -len(kv[1])
        )
    )
    return {
        "id": f"{role}-style",
        "role": role,
        "title": f"{label} use {len(by_style)} different styles",
        "detail": f"{len(paras)} {label.lower()} found: {others}.",
        "suggestion": (
            f"Apply '{dominant}' to the {len(outliers)} inconsistent "
            f"line(s)."
        ),
        "fix": {
            "type": "set_style",
            "style": dominant,
            "paragraphs": outliers,
        },
    }


def analyze_docx(path: Path) -> list[dict]:
    """Return formatting findings for a .docx resume. Each finding has
    a stable id, human-readable explanation, and a machine-applicable
    fix (paragraph indices into doc.paragraphs)."""
    doc = Document(str(path))
    paras = doc.paragraphs
    first_heading = next(
        (i for i, p in enumerate(paras)
         if resume_docx._is_heading_paragraph(p)),
        len(paras),
    )
    roles: dict[str, list[int]] = {}
    for i, p in enumerate(paras):
        roles.setdefault(_role_at(i, first_heading, p), []).append(i)

    findings: list[dict] = []

    if "heading" in roles:
        f = _style_finding("heading", "Section headers", roles["heading"], doc)
        if f:
            findings.append(f)

    if "bullet" in roles:
        f = _style_finding("bullet", "Bullets", roles["bullet"], doc)
        if f:
            findings.append(f)

    # Manual bullets (typed "•"/"-" instead of list formatting).
    manual = roles.get("manual_bullet", [])
    if manual:
        bullet_styles = {
            _style_sig(doc.paragraphs[i]) for i in roles.get("bullet", [])
        }
        target = (
            _dominant(
                Counter(_style_sig(doc.paragraphs[i]) for i in roles["bullet"])
            )
            if roles.get("bullet")
            else "List Bullet"
        )
        findings.append({
            "id": "manual-bullets",
            "role": "bullet",
            "title": f"{len(manual)} manual bullet(s) not using list style",
            "detail": (
                "Lines starting with •, - or * that aren't formatted as "
                "list items — they won't renumber or align like real "
                "bullets."
            ),
            "suggestion": (
                f"Convert to '{target}' list style and strip the typed "
                "bullet character."
            ),
            "fix": {
                "type": "convert_bullets",
                "style": target,
                "paragraphs": manual,
            },
        })

    # Body text run-format drift — explicit formatting differing from
    # the dominant signature. Bold-only paragraphs (job headers etc.)
    # are structural emphasis, not drift, and are excluded.
    body = [
        i for i in roles.get("body", [])
        if not resume_docx._all_bold(doc.paragraphs[i])
    ]
    sigs = {i: _para_signature(doc.paragraphs[i]) for i in body}
    counts = Counter(s for s in sigs.values())
    if len(counts) > 1:
        dominant_sig = _dominant(counts)
        # A signature shared by several paragraphs is a deliberate
        # sub-style (accent colors, section-specific emphasis), not
        # drift — normalizing it away destroys intentional design.
        # Only singleton/doubleton deviations are true outliers.
        variants = {s for s, c in counts.items() if c >= _VARIANT_MIN}
        outliers = [
            i for i, s in sigs.items()
            if s != dominant_sig and s is not None and s not in variants
        ]
        if not outliers:
            return findings
        size, name, color = dominant_sig or (None, None, None)
        if dominant_sig is None or (
            size is None and name is None and color is None
        ):
            # Dominant body text is effectively default — the outliers
            # carry explicit overrides, so the fix is to strip them.
            findings.append({
                "id": "body-format",
                "role": "body",
                "title": (
                    f"{len(outliers)} body line(s) override the "
                    "default text format"
                ),
                "detail": (
                    "Most body text inherits the paragraph style; "
                    "these lines set size/font/color directly."
                ),
                "suggestion": (
                    "Clear the direct formatting so they match the "
                    "rest of the body text."
                ),
                "fix": {
                    "type": "clear_run_format",
                    "paragraphs": outliers,
                },
            })
            return findings
        desc = ", ".join(
            x for x in (
                f"{size}pt" if size else None,
                name,
                f"color {color}" if color else None,
            ) if x
        )
        findings.append({
            "id": "body-format",
            "role": "body",
            "title": (
                f"{len(outliers)} body line(s) use different text "
                "formatting"
            ),
            "detail": (
                f"Most body text is {desc or 'default'}; these lines "
                "override it directly."
            ),
            "suggestion": (
                f"Set these lines to {desc or 'the dominant format'}."
            ),
            "fix": {
                "type": "set_run_format",
                "size": size,
                "name": name,
                "color": color,
                "paragraphs": outliers,
            },
        })

    return findings


def _set_style(doc: Document, index: int, style_name: str) -> None:
    try:
        doc.paragraphs[index].style = doc.styles[style_name]
    except (KeyError, ValueError):
        doc.paragraphs[index].style = doc.styles["Normal"]


def _convert_bullet(doc: Document, index: int, style_name: str) -> None:
    para = doc.paragraphs[index]
    # Strip the typed bullet char from the first text-bearing run so
    # run-level formatting survives (p.text= would flatten it).
    for run in para.runs:
        if run.text.strip():
            run.text = _MANUAL_BULLET_RE.sub("", run.text, count=1)
            break
    _set_style(doc, index, style_name)


def _clear_run_format(doc: Document, index: int) -> None:
    """Strip direct size/font/color overrides so runs inherit the
    paragraph style again."""
    for run in doc.paragraphs[index].runs:
        r_pr = run._r.rPr
        if r_pr is None:
            continue
        for tag in ("w:sz", "w:szCs", "w:color", "w:rFonts"):
            for el in r_pr.findall(qn(tag)):
                r_pr.remove(el)


def _set_run_format(doc: Document, index: int, spec: dict) -> None:
    for run in doc.paragraphs[index].runs:
        if spec.get("size"):
            run.font.size = Pt(spec["size"])
        if spec.get("name"):
            run.font.name = spec["name"]
        if spec.get("color"):
            try:
                run.font.color.rgb = RGBColor.from_string(spec["color"])
            except (ValueError, AttributeError):
                pass


def apply_fixes(path: Path, fix_ids: list[str]) -> tuple[bytes, int]:
    """Recompute findings, apply the ones matching fix_ids, and return
    (docx_bytes, applied_count). Unknown ids are ignored."""
    findings = analyze_docx(path)
    wanted = set(fix_ids)
    chosen = [f for f in findings if f["id"] in wanted]

    doc = Document(str(path))
    applied = 0
    for finding in chosen:
        fix = finding["fix"]
        ftype = fix["type"]
        for index in fix["paragraphs"]:
            if ftype == "set_style":
                _set_style(doc, index, fix["style"])
            elif ftype == "convert_bullets":
                _convert_bullet(doc, index, fix["style"])
            elif ftype == "set_run_format":
                # Clear first so fields absent from the spec can't
                # survive as residual drift — the paragraph must end
                # with exactly the dominant direct formatting.
                _clear_run_format(doc, index)
                _set_run_format(doc, index, fix)
            elif ftype == "clear_run_format":
                _clear_run_format(doc, index)
        applied += 1

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue(), applied
