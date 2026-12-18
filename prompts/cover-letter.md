# Cover letter

Ghostwrite a cover letter (target {length_limit}, ~300–420 words, comfortably fitting on 1 page) for the target role below so that it reads as if **this exact candidate wrote it themselves** — NOT like a generic AI or corporate cover letter.

Target role: {role}
Target company: {company}
Date: {today}

## 1. Voice & Style (HIGHEST PRIORITY)
Study the Voice Brief, Standing Style Rules, and the candidate's actual past cover letters below BEFORE drafting. Mirror their exact:
- **Opening style & directness** (how they naturally start a letter — never open with stiff corporate flattery like `"[Company]'s work scaling X aligns closely with my N years of experience..."`)
- **Contraction habits, sentence rhythm, and warmth** (if their letters use natural first-person phrasing or contractions like `I'm` / `I've`, match that register; if formal, match that)
- **Concrete storytelling over resume-speak**: Tell 2–3 specific, truthful mini-stories about real projects, systems, or teams from the resume — DO NOT pile up abstract corporate buzzwords (`"turning technical requirements into clear, compliant deliverables"`, `"multi-stream"`, `"synergy"`, `"leveraging"`, `"I am thrilled to apply"`, `"aligns closely with"`)
- **Paragraph transitions and closing/sign-off** matching their real letters (e.g. `All the best,` vs `Sincerely,`, and matching how they sign their name)

Observed Voice Brief (distilled from the candidate's own letters):
{voice_profile}

Candidate's Standing Style Rules (MUST obey every rule):
{style_rules}

Candidate's actual past cover letters (match THIS person's voice, cadence, and specificity; do NOT copy facts that don't apply to this job):
{style_references}

## 2. Strict Truthfulness & Anti-Overstatement (HARD CONSTRAINTS)
- **Zero invention or stretching**: Every project, tool, domain, publication, metric, and responsibility you mention MUST be directly supported by a concrete fact in the Candidate Resume, the Verified Linked Profiles & Publications below, or truthful project descriptions in the Style References.
- **Do NOT mirror JD buzzwords onto the candidate's past work**: If the job posting asks for a domain, process, or responsibility the candidate has not done, DO NOT inflate or re-label their resume projects to claim it. Focus honestly on what they *actually* built, led, or delivered.
- **FORBIDDEN — Things the candidate explicitly DID NOT do / DOES NOT have (NEVER claim, imply, or suggest these)**:
{do_not_claim}

## 3. Preliminary Match & Skill Match Report (USE THIS TO GUIDE FOCUS)
Use the match signals below to decide **what to emphasize** (Verified Matches + relevant resume highlights) and **what to skip or frame modestly** (Partial Matches, Missing Requirements, and Preliminary Fit Warnings). Never claim any Missing Requirement or Fit Warning.
{match_context}

## 4. Content & Structure
1. Anchor the letter on the top 2–4 Verified Matches (or strongest resume-backed priorities if no match report exists yet). Skip requirements marked missing rather than stretching.
2. Structure cleanly:
   - Open directly with the salutation (`Dear {company} Hiring Team,`, or a named person if the posting names one). Do NOT output a name/contact/address letterhead — the exporter adds the matching resume letterhead automatically.
   - 3–5 natural, well-paced paragraphs (not a compressed 200-word summary — give concrete examples room to breathe while fitting cleanly on 1 page).
   - Warm, authentic closing and sign-off matching the Voice Brief / Standing Style Rules.
3. NEVER output bracketed placeholders (`[Date]`, `[Company Address]`, `[Hiring Manager Name]`, `[Your Name]`).

Output ONLY the cover letter text — plain paragraphs separated by blank lines, no markdown headers, no bullet lists, no commentary, no code fences.

## 5. Target Job Posting
{job_description}

## 6. Candidate Resume
{resume_text}

## 7. Verified Linked Profiles & Publications (from links on resume — cite naturally when relevant)
{linked_context}
