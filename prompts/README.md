# Prompt library

LLM prompt templates loaded by `backend/app/services/ai/prompts.py` (or kept as
reference templates for upcoming workflows). Override the directory at runtime
with `PROMPTS_DIR`.

## Conventions

- `{placeholder}` marks runtime-substituted input; `[bracketed]` marks optional
  input.
- Each file lists the template purpose and prompt body.
- Active templates are loaded by filename stem via `load_prompt("<stem>")`.

## Active templates (loaded by `services/ai/`)

| File | Used by | Covers |
| --- | --- | --- |
| `job-requirements.md` | `services/jobsources/requirements.py` | Extract structured requirements & skills from a job description |
| `location-filter.md` | `services/jobsources/location_llm.py` | Evaluate listing location against candidate location targets |
| `role-filter.md` | `services/jobsources/role_llm.py` | Evaluate listing role fit against candidate role preferences |
| `resume-match.md` | `services/ai/analysis.py` | Match report comparing master resume against a job listing |
| `tailored-plan.md` | `services/ai/tailor.py` | Plan targeted resume edits and structural adjustments for a listing |
| `tailored-resume.md` | `services/ai/tailor.py` | Generate tailored resume markdown from approved plan edits |

## Reference templates (staged for future features)

| File | Covers |
| --- | --- |
| `company-research.md` | Company brief, historic growth, SWOT, industry trends |
| `resume.md` | Bullet rewrites, gap analysis, headline alignment, skill keyword counts, summary |
| `cover-letter.md` | Tailored cover letter (≤275 words) |
| `linkedin.md` | About section, open-to-work post, skills alignment |
| `interview.md` | Common questions, answer drafting, mock interviewer, coach, STAR stories |
| `networking.md` | Discovery call prep, meeting-chat extraction, personal branding |
| `salary.md` | BLS salary/role lookup |
