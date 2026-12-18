# Cover letter review

Critique the candidate's current cover letter draft for the target role below. Evaluate it strictly against the job posting, the candidate's truthful resume facts, their Standing Style Rules, and the authentic voice in their past cover letters.

Target role: {role}
Target company: {company}
Current draft word count: {word_count} (target {length_limit}, comfortably fitting on 1 page)

Return ONLY a single valid JSON object (no markdown fences, no commentary outside JSON) with this exact schema:

{
  "overall_score": 0,
  "summary": "2-sentence executive verdict on how well this draft lands for the role and whether it sounds authentically like the candidate.",
  "voice_match": "1-2 sentences comparing the draft's tone, rhythm, and phrasing directly against the candidate's past cover letters and Standing Style Rules (quote specific stiff/AI-sounding phrases if present).",
  "length_assessment": "1 sentence on pacing and 1-page fit based on the current word count (note if too thin/summary-like or too long).",
  "strengths": ["specific thing working well in this draft"],
  "covered_priorities": ["key job requirement or priority clearly supported by the draft"],
  "missed_priorities": ["important job priority that the candidate's resume supports but the draft underplays or omits"],
  "cliches_or_flags": ["generic AI/corporate phrasing, violation of Standing Style Rules, unsupported claim, or placeholder to fix"],
  "suggestions": [
    {
      "target": "Opening / Paragraph 2 / Closing",
      "issue": "concise description of what could be stronger or more authentic",
      "suggestion": "concrete, truthful edit grounded in the candidate's actual resume and voice"
    }
  ]
}

Rules:
- `overall_score` is an integer 0–100 (be honest and calibrated: heavily penalize ANY overstated, stretched, or invented claim not backed by the resume, or stiff corporate AI-speak that doesn't match the candidate's real voice!).
- **Fact-check every concrete claim**: Compare each claim in the draft against the Candidate Resume, the Verified Linked Profiles & Publications, and the Do Not Claim list below. Flag ANY unsupported, exaggerated, or forbidden claim in `cliches_or_flags` (prefix with `Overstatement: ...` or `Unsupported claim: ...`) and propose a strictly truthful replacement in `suggestions`.
- NEVER suggest claiming anything listed under Do Not Claim / Skills Candidate Does Not Have, or inventing credentials, projects, tools, or numbers not present in the resume.
- Only list items in `missed_priorities` when the candidate's resume actually has truthful evidence to address them (skip requirements listed under Do Not Claim).
- Keep lists concise and actionable (2–5 items per list; 2–5 suggestions).
- If there are no clichés or flags, return an empty list `[]`.

Do Not Claim / Skills Candidate Explicitly Does Not Have (NEVER suggest claiming these; flag immediately if the draft claims or implies any):
{do_not_claim}

Candidate's Standing Style Rules:
{style_rules}

Preliminary Match & Skill Match Report (use Verified Matches to check coverage, and flag if the draft claims any Missing Requirement):
{match_context}

Current cover letter draft:
{draft_text}

Job posting:
{job_description}

Candidate resume:
{resume_text}

Verified linked profiles & publications (from links on resume):
{linked_context}

Style references (past cover letters written by the candidate):
{style_references}
