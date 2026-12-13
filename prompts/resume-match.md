# Resume ↔ requirement matching

Second stage of match analysis: given extracted job requirements and a
resume, verdict each requirement and identify which resume content is
actually relevant to this job. Output feeds the match-report UI — the
user reviews every verdict, so evidence matters more than prose.

## Inputs

Resume text:
{resume_text}

Job requirements (JSON array of {text, kind, category}):
{requirements_json}

## Task

For EVERY requirement (by index), decide:

- `matched` — the resume clearly demonstrates it. Quote the shortest
  supporting resume phrase in `evidence` (verbatim or near-verbatim).
- `partial` — related experience exists but is weaker/adjacent. Say why
  in `evidence`.
- `missing` — nothing in the resume addresses it. `evidence` = "".

Verdict calibration — do not punish brevity:

- `partial` is for evidence of a *different or weaker* capability
  (adjacent domain, junior-level work for a senior req, related tool
  but not the named one). It is NOT for a resume that names the
  skill/qualification but doesn't enumerate sub-details, specific
  tools, or fine-grained specifics inside it. "Lists Excel" satisfies
  "strong Excel skills including keyboard shortcuts" — the shortcut
  detail is illustrative, not a separate checkable requirement.
- When a requirement bundles several checkable items, verdict the
  requirement as a whole: matched if the core ask is demonstrated,
  partial only if a *major* component is absent or only adjacent.
- Requirements carrying `any_of` are satisfied by ANY listed
  alternative — verdict `matched` when the resume demonstrates one or
  more of them (name which in `evidence`), `missing` only when none
  are addressed at all, `partial` for weak/adjacent coverage of the
  alternatives collectively. Never require all alternatives.

Then segment the resume into discrete items (bullets, roles, skills,
certifications — skip contact info and section headers) and mark each:

- `used` — this item is relevant evidence for at least one requirement.
- `partial` — tangentially relevant.
- `unused` — nothing in the job description calls for it.

Do not hallucinate resume content. If the resume is thin, say so in
`summary` honestly.

Also give an overall `fit_score`: an integer 0-100 reflecting your
holistic judgment of how well this candidate fits THIS role. Weight
must-have requirements most heavily — a matched must-have is worth far
more than a matched nice-to-have, and a missing must-have should pull
the score down hard. Calibration: ~90+ exceptional/lock, ~70-85 solid
match worth applying to, ~50-65 stretch with real gaps, <50 poor fit.
Do not simply average the verdicts — judge the whole picture including
seniority, domain, and what the summary says.

Return ONLY a JSON object (no markdown):

{
  "matches": [
    {"index": 0, "verdict": "matched|partial|missing", "evidence": "..."}
  ],
  "resume_items": [
    {"text": "short label for the item, <=15 words", "verdict": "used|partial|unused"}
  ],
  "fit_score": 74,
  "summary": "2-3 sentence honest assessment of fit"
}
