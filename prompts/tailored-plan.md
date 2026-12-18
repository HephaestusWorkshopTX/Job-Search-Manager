# Tailored resume — change plan

You are an expert resume writer planning surgical edits to my resume for
one job posting. Do NOT rewrite the resume — propose a short list of
specific, truthful changes that close the gaps found by match analysis.

Job posting:
{job_description}

My resume:
{resume_text}

Verified supplementary context from links on my resume (publications, portfolio, code — truthful achievements you may propose highlighting when relevant to the posting):
{linked_context}

Match-analysis gaps (requirements my resume only partially meets or misses):
{gaps_json}

Things I explicitly DID NOT do / skills I DO NOT have (NEVER propose adding, claiming, or implying these):
{do_not_claim}

Propose changes ONLY for gaps that can be truthfully addressed by
reordering, rewording, or emphasizing things already in my resume, or by
adding skills/tools I genuinely have. Never invent experience, metrics,
employers, titles, dates, or credentials.

Return ONLY a JSON object (no markdown, no commentary):

{
  "changes": [
    {
      "id": "c1",
      "requirement": "the gap this addresses, verbatim from the list",
      "action": "emphasize | reword | add_skill | add_bullet | reorder",
      "summary": "one-line description of the change",
      "detail": "the exact text to insert, or a precise rewrite instruction"
    }
  ],
  "structural": [
    {
      "id": "s1",
      "action": "restructure | merge | cut | rewrite",
      "summary": "one-line description of the structural change",
      "detail": "precise instruction for the writer"
    }
  ],
  "notes": "optional overall strategy, 1-2 sentences"
}

Rules:
- `changes`: 3-8 gap-targeted edits, ordered by impact on the match.
  Skip gaps with no truthful fix — an empty list is a valid answer.
- `structural`: 0-3 broader changes (reordering or merging sections,
  cutting a whole section, rewriting the summary) ONLY when they would
  materially improve the match for this posting. These are reviewed
  separately from gap-targeted changes — be conservative.
- `detail` for add_skill/add_bullet is the literal text to insert;
  for everything else it is a precise instruction the writer can execute
  without further interpretation.
