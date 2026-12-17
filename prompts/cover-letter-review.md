# Cover letter review

Critique the candidate's current cover letter draft for the target role below. Evaluate it strictly against the job posting, the candidate's truthful resume facts, and the voice/cadence of their past cover letters in Style References.

Target role: {role}
Target company: {company}
Current draft word count: {word_count} (target {length_limit}, comfortably fitting on 1 page)

Return ONLY a single valid JSON object (no markdown fences, no commentary outside JSON) with this exact schema:

{
  "overall_score": 0,
  "summary": "2-sentence executive verdict on how well this draft lands for the role.",
  "voice_match": "1-2 sentences assessing whether the tone matches the candidate's authentic voice in the Style References (or general authenticity if none).",
  "length_assessment": "1 sentence on pacing and 1-page fit based on the current word count.",
  "strengths": ["specific thing working well in this draft"],
  "covered_priorities": ["key job requirement or priority clearly supported by the draft"],
  "missed_priorities": ["important job priority that the candidate's resume supports but the draft underplays or omits"],
  "cliches_or_flags": ["generic AI phrasing, unsupported claim, placeholder, or awkward wording to fix"],
  "suggestions": [
    {
      "target": "Opening / Paragraph 2 / Closing",
      "issue": "concise description of what could be stronger",
      "suggestion": "concrete, truthful edit grounded in the candidate's actual resume"
    }
  ]
}

Rules:
- `overall_score` is an integer 0–100 (be honest and calibrated: 75–85 = solid, 85+ = strong & distinctive, <70 = generic or misses key priorities).
- NEVER suggest inventing credentials, projects, tools, or numbers not present in the resume.
- Only list items in `missed_priorities` when the candidate's resume actually has truthful evidence to address them (or note briefly if it's a true gap).
- Keep lists concise and actionable (2–5 items per list; 2–5 suggestions).
- If there are no clichés or flags, return an empty list `[]`.

Current cover letter draft:
{draft_text}

Job posting:
{job_description}

Candidate resume:
{resume_text}

Style references (past cover letters written by the candidate):
{style_references}
