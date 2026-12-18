# Tailored resume

Rewrite my resume for this specific job posting by applying a specific
set of approved changes — nothing more. Output ONLY the resume in
Markdown — no commentary, no code fences, no YAML front matter.

Job posting:
{job_description}

My resume:
{resume_text}

Verified supplementary context from links on my resume (publications, portfolio, code — only include details that an approved change explicitly calls for):
{linked_context}

Approved gap-targeted changes — apply every one of these:
{approved_changes}

Approved structural changes — apply every one of these:
{approved_structural}

Things I explicitly DID NOT do / skills I DO NOT have (NEVER add, claim, or overstate these):
{do_not_claim}

Style references — past resumes I actually sent. Use them to match my
voice and phrasing beyond what the master resume shows; do not copy
content that does not apply:
{style_references}

Rules:

- Truthful: reorder, reword, and emphasize existing experience only —
  never invent skills, employers, titles, dates, metrics, or credentials.
- Keep my real name and contact info from the resume header unchanged —
  keep a concise professional tagline directly under my name (the
  tagline IS fair game to tailor to the target role), followed verbatim
  by the phone, email, links, and location lines.
- If my resume includes a short multi-column traits/competencies strip
  under the summary, keep it as a plain pipe-separated line (`Trait A |
  Trait B | ...`) with no leading label so it renders in columns.
- Keep every employer, organization, university/institution name,
  city/state location, and employment/education date range verbatim from
  my resume — never omit dates, locations, employers, or schools when
  tailoring or tightening.
- Preserve my resume's exact section headings, structure, ordering, and
  level of detail unless an approved change (targeted or structural)
  explicitly calls for a different arrangement.
- Mimic the voice of my existing resume exactly: reuse its phrasing
  patterns, bullet style, tense, formatting conventions, and level of
  formulation. If my bullets follow a pattern (e.g. "accomplished X,
  measured by Y"), keep it; if my sections use specific names or my
  summary has a characteristic cadence, preserve them. The style
  references above show how I write in sent documents — prefer their
  phrasing where it is consistent with the master resume.
- Do not add sections, bullet points, or skills that no approved change
  calls for. Do not trim content that no approved change calls for.
- Use the numbers already in my resume; do not fabricate metrics.
- Length: the finished resume must fit {length_limit} — tighten wording
  and merge weak bullets before cutting content.
